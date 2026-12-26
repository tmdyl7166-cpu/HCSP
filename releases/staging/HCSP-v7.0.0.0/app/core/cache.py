"""缓存清理：只动 Cache 下的临时产物，不碰模型、示例素材和用户项目。"""
from __future__ import annotations

import json
import os
import shutil
import time

from .paths import APP_ROOT, CACHE_DIR, PROJECTS_DIR, TASK_STATE_FILE
from .error_log import note_swallowed

KEEP = {"demo", "obs_vcam", "models", "shots"}


def _walk_strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _walk_strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk_strings(v)


def referenced_paths() -> set[str]:
    """收集任务状态与项目 JSON 中仍被引用的 Cache 文件，清理时跳过。

    只读、失败即忽略；路径比较统一用 normcase，兼容 Windows 大小写。
    """
    refs: set[str] = set()
    files = [TASK_STATE_FILE]
    if PROJECTS_DIR.exists():
        files.extend(PROJECTS_DIR.rglob("*.json"))
    cache_norm = os.path.normcase(os.path.abspath(CACHE_DIR))
    try:
        file_iter = iter(files)
        for f in file_iter:
            if not f.exists():
                # 尚未落盘的任务状态视为“没有持久化引用”，不是无法核验；
                # 新装机/刚清理时 task_state.json 可能还没生成。
                continue
            try:
                data = json.loads(f.read_text("utf-8"))
            except Exception as exc:
                raise RuntimeError(f"无法确认缓存引用文件：{f}: {exc}") from exc
            for s in _walk_strings(data):
                s = str(s).strip()
                if not s or len(s) > 1000:
                    continue
                try:
                    p = os.path.normcase(os.path.abspath(s))
                except Exception:
                    continue
                if p.startswith(cache_norm + os.sep):
                    refs.add(p)
    except OSError as exc:
        raise RuntimeError(f"无法枚举项目缓存引用：{exc}") from exc
    return refs



_scan_cache: dict = {"t": 0.0, "data": None}
_SCAN_TTL = 10.0  # 秒；页面切换/健康巡检共用缓存，避免每次都全盘遍历


def scan(force: bool = False) -> dict:
    """统计缓存大小。默认 10 秒 TTL 缓存；清理后请传 force=True 立即重扫。

    此前每次页面刷新都 os.walk 整个 Cache（可能数千文件），
    是窗口切换卡顿的主要来源之一。
    """
    now = time.time()
    if (not force and _scan_cache["data"] is not None
            and now - _scan_cache["t"] < _SCAN_TTL):
        return dict(_scan_cache["data"])
    files = 0
    total = 0
    for root, _dirs, names in os.walk(CACHE_DIR):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(root, n))
                files += 1
            except OSError as exc:
                note_swallowed('app/core/cache.py:75 scan', exc)
    result = {"files": files, "bytes": total,
              "mb": round(total / 1048576, 1)}
    _scan_cache["t"] = now
    _scan_cache["data"] = dict(result)
    return result


def _real_inside(root, path) -> bool:
    """``path`` 的真实路径是否仍在 ``root`` 内（防符号链接/目录联接越界删除）。"""
    try:
        root_real = os.path.normcase(os.path.realpath(str(root)))
        target = os.path.normcase(os.path.realpath(str(path)))
    except OSError:
        return False
    return target == root_real or target.startswith(root_real + os.sep)


def clean(days: int = 14, dry_run: bool = False, protect: set[str] | None = None) -> dict:
    """删除 Cache 下超过 days 天未修改且未被任务/项目引用的文件。"""
    if int(days) < 0:
        raise ValueError("缓存保留天数不能小于 0")
    cutoff = time.time() - days * 86400
    try:
        protected = {os.path.normcase(os.path.abspath(p)) for p in (protect or set())}
        protected |= referenced_paths()
    except Exception as exc:
        # 无法读取任务/项目引用时不能证明缓存文件未被使用：本轮完全不删除。
        return {"removed_files": 0, "removed_mb": 0.0, "kept_mb": 0.0,
                "days": days, "protected_files": 0, "dry_run": dry_run,
                "skipped_reason": f"无法确认缓存引用，已跳过清理：{exc}"}
    removed_files = 0
    removed_bytes = 0
    kept_bytes = 0
    skipped_refs = 0
    for root, dirs, names in os.walk(CACHE_DIR):
        if not _real_inside(CACHE_DIR, root):
            dirs[:] = []
            continue
        # 不跟随目录联接/符号链接，避免清理越界（P3-13）
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        rel = os.path.relpath(root, CACHE_DIR)
        top = rel.split(os.sep)[0]
        if top in KEEP:
            dirs[:] = []
            continue
        for n in names:
            p = os.path.join(root, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st.st_mtime >= cutoff or os.path.normcase(os.path.abspath(p)) in protected:
                kept_bytes += st.st_size
                if os.path.normcase(os.path.abspath(p)) in protected:
                    skipped_refs += 1
                continue
            if not dry_run:
                try:
                    os.remove(p)
                except OSError:
                    kept_bytes += st.st_size
                    continue
            removed_files += 1
            removed_bytes += st.st_size
    if not dry_run:
        # 清掉空目录（自下而上，避免刚删完又被遍历）
        for root, dirs, names in os.walk(CACHE_DIR, topdown=False):
            rel = os.path.relpath(root, CACHE_DIR)
            if rel == "." or rel.split(os.sep)[0] in KEEP:
                continue
            if not os.listdir(root):
                try:
                    os.rmdir(root)
                except OSError as exc:
                    note_swallowed('app/core/cache.py:139 clean', exc)
        # 清理后缓存统计已过期，立即失效，下次 scan 重新遍历
        _scan_cache["data"] = None
        _scan_cache["t"] = 0.0
    return {"removed_files": removed_files,
            "removed_mb": round(removed_bytes / 1048576, 1),
            "kept_mb": round(kept_bytes / 1048576, 1), "days": days,
            "protected_files": skipped_refs,
            "dry_run": dry_run}


def auto_clean(days: int = 30) -> dict:
    """启动时静默清理；失败不影响主流程。"""
    try:
        return clean(days=days)
    except Exception:
        return {"removed_files": 0, "removed_mb": 0.0}


def clean_artifacts(days: int = 7, dry_run: bool = False,
                    protect_after: float | None = None,
                    min_free_gb: float = 0.0) -> dict:
    """清理已完成任务的中间产物：artifacts_*/segments/seg_*.mp4、
    artifacts_*/sample_*.jpg 等。

    - ``days <= 0``：不按时间过滤，立即清理（手动「立即清理」与退出清理使用）；
    - ``days > 0``：只删除超过 days 天未修改的 artifacts；
    - ``protect_after``：绝对时间戳。mtime ≥ 该值的文件一律保留，用于
      “任务完成后自动清理”时避免误删刚启动的下一任务产物。
    - ``min_free_gb``：磁盘剩余空间低于该值时忽略 ``days`` 立即清理全部
      artifacts（可续跑任务与最终结果仍受保护），防止长期运行占满系统盘。
    - 与时间无关的保护：仍可续跑（resume）任务的 artifacts、最终结果
      （result_*.mp4、report_*.*）永远保留。

    dry_run=True 时只统计将删除的文件数与体积，不真正删除，供设置页预览/自检。

    保留：OUTPUTS_DIR 下的最终结果（result_*.mp4、report_*.*）、
    未完成任务的 resume_*.json（供“继续上次任务”使用）。
    已完成（status=done）的 resume_*.json 位于 OUTPUTS_DIR（任务输出目录），
    兼容清理 SETTINGS_DIR 中的历史遗留文件。
    """
    from ..ai.assistant import find_resumable
    from .paths import OUTPUTS_DIR, SETTINGS_DIR

    removed_files = 0
    removed_bytes = 0
    cutoff = time.time() - days * 86400 if days > 0 else None
    forced_clean = False
    if min_free_gb and min_free_gb > 0:
        try:
            probe_dir = OUTPUTS_DIR if OUTPUTS_DIR.exists() else OUTPUTS_DIR.parent
            free_gb = shutil.disk_usage(str(probe_dir)).free / (1024 ** 3)
            if free_gb < float(min_free_gb):
                # 磁盘告急：不按天数等待，立即清掉全部 artifacts_*。
                cutoff = None
                forced_clean = True
        except OSError as exc:
            note_swallowed('app/core/cache.py:196 clean_artifacts', exc)

    # 收集可续跑任务的 stamp，避免误删其 artifacts
    resumable_stamps = set()
    try:
        if OUTPUTS_DIR.exists():
            for state_path in OUTPUTS_DIR.glob("resume_*.json"):
                try:
                    raw_state = json.loads(state_path.read_text("utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                    raise RuntimeError(f"续跑状态不可读取：{state_path.name}: {exc}") from exc
                if not isinstance(raw_state, dict):
                    raise RuntimeError(f"续跑状态格式无效：{state_path.name}")
        for item in find_resumable(str(OUTPUTS_DIR)):
            if item.get("stamp"):
                resumable_stamps.add(item["stamp"])
    except Exception as exc:
        note_swallowed('app/core/cache.py:205 clean_artifacts', exc, level="warning")
        return {"removed_files": 0, "removed_mb": 0.0, "days": days,
                "dry_run": dry_run, "forced_clean": forced_clean,
                "skipped_reason": f"无法确认可续跑任务，已跳过中间产物清理：{exc}"}

    # 1) 清理 artifacts_* 目录下的旧分片/样本帧
    if OUTPUTS_DIR.exists():
        for name in os.listdir(OUTPUTS_DIR):
            if not name.startswith("artifacts_"):
                continue
            art_dir = OUTPUTS_DIR / name
            if not art_dir.is_dir():
                continue
            # 目录联接/符号链接可能指向项目外；真实路径不在 Outputs 内一律跳过，
            # 避免“清理缓存”变成删除用户别的文件夹（P3-13）。
            if art_dir.is_symlink() or not _real_inside(OUTPUTS_DIR, art_dir):
                continue
            # 提取 stamp：artifacts_<stamp>
            stamp = name[len("artifacts_"):]
            # 如果该 stamp 对应的任务仍可续跑，保留
            if stamp in resumable_stamps:
                continue
            try:
                mtime = art_dir.stat().st_mtime
            except OSError:
                continue
            if cutoff is not None and mtime >= cutoff:
                continue
            if protect_after is not None and mtime >= protect_after:
                continue
            try:
                for root, _dirs, files in os.walk(art_dir, topdown=True):
                    _dirs[:] = [d for d in _dirs
                                if not os.path.islink(os.path.join(root, d))]
                    for f in files:
                        fp = os.path.join(root, f)
                        if not _real_inside(art_dir, fp) and not os.path.islink(fp):
                            continue
                        try:
                            size = os.path.getsize(fp)
                        except OSError:
                            continue
                        if not dry_run:
                            try:
                                os.remove(fp)
                            except OSError:
                                continue
                        removed_bytes += size
                        removed_files += 1
                if not dry_run:
                    # 自下而上删空目录；联接/符号链接只删链接本身（rmdir），
                    # 不用 rmtree 递归跟进目标目录（P3-13）。
                    for root_dir, subdirs, _files in os.walk(art_dir, topdown=False):
                        for d in subdirs:
                            try:
                                os.rmdir(os.path.join(root_dir, d))
                            except OSError as exc:
                                note_swallowed('app/core/cache.py:259 clean_artifacts', exc)
                    try:
                        os.rmdir(art_dir)
                    except OSError as exc:
                        note_swallowed('app/core/cache.py:263 clean_artifacts', exc)
            except OSError as exc:
                note_swallowed('app/core/cache.py:265 clean_artifacts', exc)

    # 2) 清理已标记 done 的 resume_*.json
    # 真实续跑台账由 assistant._state_path() 写在任务输出目录（OUTPUTS_DIR），
    # 旧版本曾在 SETTINGS_DIR 出现过同名文件；两处都扫，避免只清一处导致漏删。
    for state_dir in (OUTPUTS_DIR, SETTINGS_DIR):
        if not state_dir.exists():
            continue
        for name in os.listdir(state_dir):
            if not (name.startswith("resume_") and name.endswith(".json")):
                continue
            p = state_dir / name
            try:
                data = json.loads(p.read_text("utf-8"))
                if data.get("status") == "done":
                    removed_bytes += p.stat().st_size
                    if not dry_run:
                        p.unlink()
                    removed_files += 1
            except Exception:
                continue

    return {
        "removed_files": removed_files,
        "removed_mb": round(removed_bytes / 1048576, 1),
        "days": days,
        "dry_run": dry_run,
        "forced_clean": forced_clean,
    }
