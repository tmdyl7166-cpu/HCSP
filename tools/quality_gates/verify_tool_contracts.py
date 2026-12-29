"""工具契约门禁：十项增强工具的注册/路径/状态机/授权/落位是否仍然成立。

dev 模式（默认）：未锁定哈希只告警，不阻塞日常开发；
release 模式（--release）：任何未锁定资产、缺失 Sidecar、缺失内嵌 BiSeNet 均为错误。

用法：
    .\\.venv\\Scripts\\python.exe -m tools.quality_gates.verify_tool_contracts
    .\\.venv\\Scripts\\python.exe -m tools.quality_gates.verify_tool_contracts --release --json
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

results: list[dict] = []
warnings: list[dict] = []


def check(ok: bool, name: str, detail: str) -> None:
    results.append({"ok": bool(ok), "name": name, "detail": str(detail)})
    print(("  PASS  " if ok else "  FAIL  ") + f"{name}：{detail}")


def warn(name: str, detail: str) -> None:
    warnings.append({"name": name, "detail": str(detail)})
    print("  WARN  " + f"{name}：{detail}")


def check_manifest(release: bool) -> None:
    from app.core.tools import tool_manifest as tm
    from app.core.tools.tool_manifest import ASSET_LOCKED, LICENSE_OK

    specs = tm.TOOL_SPECS
    check(len(specs) == 10, "注册十项工具", f"{len(specs)} 项")
    check(len({s.tool_id for s in specs}) == len(specs), "工具 ID 唯一",
          "、".join(s.tool_id for s in specs))
    problems = tm.structural_problems()
    check(not problems, "结构自检（字段/批次/HTTPS）",
          "通过" if not problems else "；".join(problems))

    for spec in specs:
        if spec.needs_download:
            for item in spec.files:
                if not item.sha256 or not item.size:
                    msg = f"{spec.tool_id}/{Path(item.rel).name} 未锁定哈希或体积"
                    if release:
                        check(False, "资产锁定（release）", msg)
                    else:
                        warn("资产未锁定（dev 允许）", msg)
        if spec.license_commercial != LICENSE_OK and not spec.unlock_setting and not spec.bundled:
            check(False, f"{spec.tool_id} 受限授权必须提供解锁开关", "unlock_setting 为空")

    locked = [s.tool_id for s in specs if s.asset_state == ASSET_LOCKED]
    check(True, "资产锁定数量", f"{len(locked)}/{len([s for s in specs if s.needs_download])}"
          f" 已锁定：{'、'.join(locked) or '无'}")


def check_states() -> None:
    from app.core.tools import tool_registry as tr

    check(len(tr.STATE_LABELS) == 11, "状态机 11 态", "、".join(tr.STATE_LABELS))
    check(tr.USABLE_STATES == (tr.READY, tr.DEGRADED), "可用态含 READY/DEGRADED", "ok")
    with tempfile.TemporaryDirectory() as tmp:
        reg = tr.ToolRegistry(path=Path(tmp) / "tools_state.json",
                              log_dir=Path(tmp) / "logs")
        reg.set_state("bisenet", tr.READY, "探活通过", probe_seconds=0.1)
        reg.save()
        again = tr.ToolRegistry(path=Path(tmp) / "tools_state.json",
                                log_dir=Path(tmp) / "logs")
        again.load()
        check(again.state("bisenet") == tr.READY, "状态落盘可复读",
              again.state("bisenet"))
        try:
            again.set_state("bisenet", "NOT_A_STATE", "x")
            rejected = False
        except ValueError:
            rejected = True
        check(rejected and again.state("bisenet") == tr.READY, "非法状态被拒绝",
              again.state("bisenet"))


def check_paths() -> None:
    from app.core.paths import MODELS_DIR, USER_DATA_ROOT
    from app.core.tools import tool_paths, tool_manifest as tm

    for spec in tm.TOOL_SPECS:
        if not spec.files:
            continue
        root = tool_paths.root_for(spec)
        if spec.bundled:
            check(str(root).startswith(str(MODELS_DIR)), f"{spec.tool_id} 内嵌在 Models",
                  str(root))
        else:
            check(str(root).startswith(str(USER_DATA_ROOT)), f"{spec.tool_id} 落用户数据目录",
                  str(root))
        for item in spec.files:
            target = tool_paths.runtime_target(spec, item)
            check("Tools" in str(target) or spec.bundled, f"{spec.tool_id} 运行期不写 Models",
                  str(target))
    modnet = tm.get("modnet")
    check("downloads" in str(tool_paths.raw_dir(modnet)), "下载临时目录在 Cache/downloads",
          str(tool_paths.raw_dir(modnet)))


def check_license() -> None:
    from app.core import settings
    from app.core.tools import tool_installer, tool_manifest as tm
    from app.core.tools.tool_manifest import LICENSE_OK

    gate, msg = tool_installer.license_gate(tm.get("codeformer"))
    check(gate is False, "CodeFormer 默认不解锁", msg[:60])
    for spec in tm.TOOL_SPECS:
        if spec.license_commercial == LICENSE_OK:
            ok, _ = tool_installer.license_gate(spec)
            check(ok, f"{spec.tool_id} 许可可直接下载", spec.license_id or "OK")
    check(settings.DEFAULTS.get("tools_codeformer_enabled") is False,
          "设置默认关闭 CodeFormer", "tools_codeformer_enabled=False")


def check_adapters(release: bool) -> None:
    for name in ("modnet", "realesrgan", "nafnet", "three_ddfa", "bytetrack",
                 "dis_flow", "pyramid_blender"):
        mod = importlib.import_module(f"app.core.tools.adapters.{name}")
        check(hasattr(mod, "selftest") or hasattr(mod, "available"),
              f"适配器可导入 {name}", "ok")
    from app.core.tools.adapters import bytetrack, pyramid_blender
    ok, msg = pyramid_blender.selftest()
    check(ok, "Laplacian 金字塔自检", msg)
    ok, msg = bytetrack.selftest()
    check(ok, "ByteTrack 关联自检", msg)
    from app.core import mediapipe_sidecar
    try:
        mediapipe_sidecar.available()
        check(True, "MediaPipe Sidecar 客户端可导入", "ok")
    except Exception as exc:  # pragma: no cover - 导入失败必须暴露
        check(False, "MediaPipe Sidecar 客户端可导入", f"{type(exc).__name__}: {exc}")

    worker = ROOT / "tools" / "mediapipe_worker" / "worker.py"
    check(worker.is_file(), "Sidecar worker 源码存在", str(worker))
    if release:
        from app.core import mediapipe_sidecar as ms
        from app.core.tools.tool_manifest import get as get_spec
        check(ms.worker_dir() is not None, "发布包含 MediaPipeWorker 组件",
              str(ms.worker_dir()))
        spec = get_spec("mediapipe")
        check(all(not f.url or (f.size and f.sha256) for f in spec.files),
              "MediaPipe .task 资产已锁定（运行时下载，不进安装包）",
              "、".join(f.rel for f in spec.files))


def check_bundled_bisenet(release: bool) -> None:
    from app.core.tools import tool_manifest as tm, tool_paths
    from app.core.paths import MODELS_DIR

    spec = tm.get("bisenet")
    missing = [item.rel for item in spec.files
               if not tool_paths.runtime_target(spec, item).is_file()]
    if missing:
        msg = f"Models/{spec.files_root} 缺：{'、'.join(missing)}"
        if release:
            check(False, "BiSeNet 内嵌资产（release）", msg)
        else:
            warn("BiSeNet 内嵌资产缺失（dev 允许，安装包必须带）", msg)
    else:
        check(True, "BiSeNet 内嵌资产", str(MODELS_DIR / spec.files_root))


def check_payload_no_weights() -> None:
    """构建目录里不得出现工具权重（防止误把下载资产塞进安装包）。"""
    dist = ROOT / "dist"
    if not dist.exists():
        warn("构建目录不存在，跳过权重混入检查", str(dist))
        return
    bad = []
    for p in dist.rglob("*"):
        if p.is_file() and p.parent.name in ("Tools", "MediaPipeWorker"):
            bad.append(str(p.relative_to(ROOT)))
    check(not bad, "构建目录无工具权重",
          "干净" if not bad else "发现：" + "、".join(bad[:5]))


def main() -> int:
    ap = argparse.ArgumentParser(description="校验可选增强工具契约")
    ap.add_argument("--release", action="store_true", help="发布严格模式")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    print(f"工具契约自检：{ROOT}（{'release' if args.release else 'dev'}）")
    check_manifest(args.release)
    check_states()
    check_paths()
    check_license()
    check_adapters(args.release)
    check_bundled_bisenet(args.release)
    check_payload_no_weights()

    failed = [r for r in results if not r["ok"]]
    if args.json:
        print(json.dumps({"ok": not failed, "total": len(results), "failed": failed,
                          "warnings": warnings, "results": results},
                         ensure_ascii=False, indent=2))
    print(f"\n结果：{len(results) - len(failed)}/{len(results)} 通过 · 警告 {len(warnings)}")
    if failed:
        for row in failed:
            print(f"  - {row['name']}：{row['detail']}")
        return 1
    print("结论：工具注册/路径/状态机/授权与落位契约成立。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
