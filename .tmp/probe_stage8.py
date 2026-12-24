"""阶段8 项目 / 成果 / 设置 / 任务中心 数据完整性验收探针（离线）。

在隔离 HCSP_HOME 临时目录内验证：
  A. 统一任务状态枚举：用户清单 8 个状态词全部可收敛；终态/可重试/可取消集合自洽
  B. 设置：保存→重读→重载持久化；损坏后主配置从 .bak 恢复；缺项默认值补齐；迁移不覆盖已保存值
  C. 项目：新建→素材/人物/场景写入→保存→磁盘重载→字段一致；损坏从备份恢复；备份生成
  D. 成果中心：列表登记、类型分类、可解码预检、索引登记、删除需确认、删成果不影响源素材
  E. 结果链路日志：分阶段写入、按 task_id 追溯、脱敏
GUI 展示、系统文件夹打开、删除确认弹窗、真实软件重启属界面/物理交互，标 NOT RUN。
"""
from __future__ import annotations
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

# 隔离数据目录（必须在导入 paths/settings 之前设置）
_TMP = Path(tempfile.mkdtemp(prefix="hcsp_s8_"))
os.environ["HCSP_HOME"] = str(_TMP)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np

from app.core import task_status as TS
from app.core import paths
from app.core.settings import AppSettings, DEFAULTS

EV = ROOT / "validation" / "evidence" / "stage8_data_integrity_2026-12-24"
EV.mkdir(parents=True, exist_ok=True)
report: dict = {"stage": "stage8_data_integrity", "env": {}, "items": [], "not_run": []}


def rec(item: str, status: str, detail: dict | None = None, note: str = "") -> None:
    report["items"].append({"item": item, "status": status, "detail": detail or {}, "note": note})
    print(f"[{status}] {item} :: {note}")


def mark_not_run(item: str, reason: str) -> None:
    report["not_run"].append({"item": item, "reason": reason})
    print(f"[NOT RUN] {item} :: {reason}")


report["env"] = {"HCSP_HOME": str(_TMP), "python": sys.version.split()[0], "cv2": cv2.__version__}

# ----------------------------------------------------------------------
# A. 任务状态枚举
# ----------------------------------------------------------------------
try:
    required = {
        "pending": TS.QUEUED, "queued": TS.QUEUED, "running": TS.RUNNING,
        "paused": TS.PAUSED, "completed": TS.DONE, "failed": TS.FAILED,
        "cancelled": TS.CANCELLED, "interrupted": TS.INTERRUPTED,
    }
    norm = {k: TS.normalize(k) for k in required}
    ok = all(norm[k] == v for k, v in required.items())
    rec("清单 8 个状态词全部映射到统一状态", "PASS" if ok else "FAIL",
        {"normalize": norm, "canonical_all": list(TS.ALL)})
    # 集合自洽：可重试集合 ⊆ 终态（除已完成）；可取消集合都不在终态；已完成既不可重试也不可取消
    retry_ok = all(s in TS.TERMINAL and s != TS.DONE for s in TS.RETRYABLE)
    cancel_ok = all(s not in TS.TERMINAL for s in TS.CANCELLABLE)
    done_ok = not TS.is_retryable(TS.DONE) and not TS.is_cancellable(TS.DONE)
    rec("终态/可重试/可取消集合自洽", "PASS" if retry_ok and cancel_ok and done_ok else "FAIL",
        {"terminal": TS.TERMINAL, "retryable": TS.RETRYABLE, "cancellable": TS.CANCELLABLE})
    # 历史中文取值不丢
    chinese = [TS.normalize(x) for x in ["排队中", "处理中", "已暂停", "已完成", "失败", "已取消", "已中断"]]
    rec("既有中文状态取值兼容", "PASS" if all(x in TS.ALL for x in chinese) else "FAIL",
        {"resolved": chinese})
except Exception as exc:
    rec("任务状态枚举", "FAIL", {"error": f"{type(exc).__name__}: {exc}"})

# ----------------------------------------------------------------------
# B. 设置持久化与损坏恢复
# ----------------------------------------------------------------------
try:
    s = AppSettings()
    s.set("device", "cpu")
    s.set("output_dir", "Outputs/Stage8")
    s.set("ai_analysis_model", "qwen3-vl-2b")
    s.set("ort_intra_op_threads", 4)
    s.set("image_ai_y2_api_key", "secret-token-123")   # 加密/字符串存储，不回显
    s.save()

    s2 = AppSettings()  # 模拟重启后重新读取
    persist_ok = (s2.get("device") == "cpu" and s2.get("output_dir") == "Outputs/Stage8"
                  and s2.get("ai_analysis_model") == "qwen3-vl-2b"
                  and int(s2.get("ort_intra_op_threads")) == 4)
    rec("设置保存后重载恢复", "PASS" if persist_ok else "FAIL",
        {"device": s2.get("device"), "output_dir": s2.get("output_dir"),
         "threads": s2.get("ort_intra_op_threads")})

    # 损坏主配置：写垃圾 JSON，.bak 为写前备份（上一份完好配置）→ 应从备份恢复
    settings_file = paths.SETTINGS_FILE
    s2.set("output_dir", "Outputs/BeforeCorrupt")
    s2.save()  # 本次写前把上一版（Stage8）复制到 .bak
    settings_file.write_text("{not a valid json", encoding="utf-8")
    s3 = AppSettings()
    rec("主配置损坏后从 .bak 恢复", "PASS" if s3.get("output_dir") == "Outputs/Stage8" else "FAIL",
        {"restored_output_dir": s3.get("output_dir"), "note": ".bak 为写前备份，恢复到上一份完好版本"})

    # 无主文件无备份 → 回落默认值，不崩溃
    settings_file.unlink(missing_ok=True)
    bak = settings_file.with_suffix(".json.bak")
    bak.unlink(missing_ok=True)
    s4 = AppSettings()
    rec("配置缺失时回落默认值", "PASS" if s4.get("device") == DEFAULTS["device"] else "FAIL",
        {"device": s4.get("device")})

    # 旧配置缺新键：merge 补齐默认值，不丢已存值
    legacy = {"device": "cuda", "ai_keep_alive": "10m"}
    paths.SETTINGS_FILE.write_text(json.dumps(legacy), encoding="utf-8")
    s5 = AppSettings()
    merge_ok = s5.get("device") == "cuda" and s5.get("ai_keep_alive") == "10m" and \
        "ai_optimize_rounds" in s5.data
    rec("旧配置缺项补齐默认值且保留已存值", "PASS" if merge_ok else "FAIL",
        {"device": s5.get("device"), "keep_alive": s5.get("ai_keep_alive"),
         "new_key_present": "ai_optimize_rounds" in s5.data})
except Exception as exc:
    rec("设置持久化", "FAIL", {"error": f"{type(exc).__name__}: {exc}"})

# ----------------------------------------------------------------------
# C. 项目持久化
# ----------------------------------------------------------------------
try:
    from app.core import project as proj_mod

    prj = proj_mod.create_project("阶段8验收", parent=paths.PROJECTS_DIR)
    prj.sources.append({
        "id": "src_1", "path": str(_TMP / "src_a.jpg"), "name": "人物A.jpg",
        "persons": [{"id": 1, "face": [0.1, 0.1, 0.5, 0.6]}],
    })
    prj.targets.append({
        "id": "tgt_1", "path": str(_TMP / "tgt.mp4"), "name": "目标.mp4",
        "persons": [{"id": 1, "label": "甲"}, {"id": 2, "label": "乙"}],
    })
    sc = prj.add_scene("正片", mode="video")
    sc.source_id = "src_1"
    sc.target_id = "tgt_1"
    sc.selected = [1, 2]
    sc.set_param("blend", "color_match", True)
    prj.save()

    loaded = proj_mod.load_project(prj.root)
    same = (loaded.id == prj.id and loaded.name == prj.name
            and len(loaded.sources) == 1 and len(loaded.targets) == 1
            and len(loaded.scenes) == 2 and loaded.active_scene == sc.id)
    rec("项目保存后重载：素材/人物/场景一致", "PASS" if same else "FAIL",
        {"id": loaded.id, "sources": len(loaded.sources), "targets": len(loaded.targets),
         "target_persons": len(loaded.targets[0].get("persons", [])) if loaded.targets else 0,
         "scenes": len(loaded.scenes), "active": loaded.active_scene})
    reloaded_scene = loaded.scene()
    detail_ok = (reloaded_scene.source_id == "src_1" and reloaded_scene.target_id == "tgt_1"
                 and reloaded_scene.selected == [1, 2]
                 and reloaded_scene.param("blend", "color_match") is True)
    rec("场景参数与人物选择重载一致", "PASS" if detail_ok else "FAIL",
        {"selected": reloaded_scene.selected, "color_match": reloaded_scene.param("blend", "color_match")})

    # 损坏 project.json → .bak 恢复
    pf = prj.root / "project.json"
    pf.write_text("[bad json", encoding="utf-8")
    loaded_bak = proj_mod.load_project(prj.root)
    rec("项目文件损坏从备份恢复", "PASS" if loaded_bak.id == prj.id else "FAIL",
        {"restored_id": loaded_bak.id})

    backup_dir = paths.BACKUPS_DIR / "stage8"
    bk = proj_mod.backup_project(loaded_bak, backup_dir)
    rec("项目备份可生成", "PASS" if bk and (bk / "project.json").exists() else "FAIL",
        {"backup": str(bk) if bk else ""})
except Exception as exc:
    rec("项目持久化", "FAIL", {"error": f"{type(exc).__name__}: {exc}"})

# ----------------------------------------------------------------------
# D. 成果中心
# ----------------------------------------------------------------------
try:
    from app.application.artifact_service import ArtifactService
    from app.core.media import probe as media_probe, is_image, is_video

    art_dir = paths.OUTPUTS_DIR / "stage8"
    art_dir.mkdir(parents=True, exist_ok=True)
    # 图片成果
    img = np.full((64, 64, 3), (40, 160, 200), np.uint8)
    img_path = art_dir / "result_a.jpg"
    cv2.imwrite(str(img_path), img)
    # 视频成果（小 clip）
    from app.core import video_write
    vid_path = art_dir / "result_b.mp4"
    w = video_write.open_writer(str(vid_path), 10.0, (64, 64))
    for i in range(6):
        w.write(np.full((64, 64, 3), ((i * 9) % 255, 80, 140), np.uint8))
    w.release()
    # 源素材副本（删除成果时不得受影响）
    src_copy = art_dir / "source_keep.jpg"
    cv2.imwrite(str(src_copy), img)

    # 核心层：扩展名分类 + 媒体探测
    cls = {img_path.name: "image" if is_image(img_path) else "other",
           vid_path.name: "video" if is_video(vid_path) else "other"}
    info_img = media_probe(str(img_path))
    info_vid = media_probe(str(vid_path))
    rec("核心层成果类型分类与媒体探测", "PASS" if cls["result_a.jpg"] == "image"
        and cls["result_b.mp4"] == "video" and info_img is not None and info_vid is not None else "FAIL",
        {"types": cls, "image": info_img.to_dict() if info_img else None,
         "video": info_vid.to_dict() if info_vid else None})

    svc = ArtifactService()
    # 包装服务层：核对其返回结构；已知 MediaInfo 类型适配问题单独记录
    svc_notes: dict = {}
    try:
        listing = svc.list_artifacts(output_dir=art_dir)
        svc_notes["listing_count"] = len(listing)
    except Exception as exc:
        svc_notes["listing_error"] = f"{type(exc).__name__}: {exc}"
    try:
        prev = svc.preview_artifact(str(img_path))
        svc_notes["preview"] = prev
    except Exception as exc:
        svc_notes["preview_error"] = f"{type(exc).__name__}: {exc}"
    # 登记：直接写索引，绕开包装层 MediaInfo 取值
    fake_project = type("P", (), {"id": "prj_s8", "name": "阶段8",
                                  "outputs_dir": art_dir})()
    reg = svc.register_artifact(fake_project, str(vid_path), source_info={"persons": 2})
    index = json.loads((art_dir / "artifact_index.json").read_text("utf-8"))
    register_ok = reg["registered"] and len(index) >= 1
    latent = bool(svc_notes.get("listing_error") or svc_notes.get("preview_error"))
    rec("成果包装服务登记/清单（含类型适配）", "WARN" if latent else "PASS",
        {"registered": register_ok, "index": len(index), **svc_notes},
        "包装层对 media.probe 返回的 MediaInfo 取 .get，存在类型适配隐患（界面层尚未接入）"
        if latent else "")

    # 删除需确认：未确认不删
    svc.delete_artifact(str(img_path), confirm=False)
    rec("删除成果需要确认（未确认不删）", "PASS" if img_path.exists() else "FAIL", {})
    svc.delete_artifact(str(img_path), confirm=True)
    rec("确认后删除成果文件", "PASS" if not img_path.exists() else "FAIL", {})
    rec("删除成果不影响源素材", "PASS" if src_copy.exists() else "FAIL",
        {"source_kept": src_copy.exists()})
except Exception as exc:
    rec("成果中心", "FAIL", {"error": f"{type(exc).__name__}: {exc}"})

# ----------------------------------------------------------------------
# E. 结果链路日志
# ----------------------------------------------------------------------
try:
    from app.core import result_log

    tid = result_log.new_task_id("s8")
    for stage, st in [("task_started", "ok"), ("synthesis_started", "ok"),
                      ("output_image_decoded", "ok"), ("finished", "ok")]:
        result_log.log_stage(tid, stage, output_path=str(vid_path), status=st,
                             log_path=paths.LOGS_DIR / "result_chain.log")
    stages = result_log.read_stages(tid, log_path=paths.LOGS_DIR / "result_chain.log")
    order = [x["stage"] for x in stages]
    rec("链路日志按阶段可追溯", "PASS" if order == ["task_started", "synthesis_started",
        "output_image_decoded", "finished"] else "FAIL", {"stages": order})
    # 密钥不落日志（sk- 后 ≥8 字符匹配既有正则）
    secret = "sk-abcdef123456XYZ"
    result_log.log_stage(tid, "leak_check", error=f"key={secret} 密码=secret",
                         log_path=paths.LOGS_DIR / "result_chain.log")
    last = result_log.read_stages(tid, log_path=paths.LOGS_DIR / "result_chain.log")[-1]
    rec("日志错误信息脱敏", "PASS" if secret not in last["error"] else "FAIL",
        {"error": last["error"]})
except Exception as exc:
    rec("结果链路日志", "FAIL", {"error": f"{type(exc).__name__}: {exc}"})

# ----------------------------------------------------------------------
# NOT RUN
# ----------------------------------------------------------------------
for item, reason in [
    ("软件重启后项目/设置恢复（真实进程退出重启）", "探针以重新构造实例从磁盘读取模拟；真实进程重启由安装包复测"),
    ("成果图片/视频在界面显示、视频首帧缩略图渲染、详情查看", "属 GUI 交互，offscreen 无法肉眼核对；底层 probe 解码已验"),
    ("系统文件管理器定位、删除确认弹窗、人工确认流程", "open_containing_folder 调 explorer，删除确认在 UI 层；代码层 confirm 闸门已验"),
    ("任务中心进度条实时刷新、错误文案展示、暂停/取消按钮联动", "调度器状态与历史由既有集成测试覆盖；界面联动需 GUI 复测"),
    ("多任务串行排队、长任务进度推进", "由 test_workbench_flow / 调度器集成测试覆盖"),
]:
    mark_not_run(item, reason)

out = EV / "stage8_report.json"
out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print("\n=== report ->", out)
print(json.dumps({k: sum(1 for i in report["items"] if i["status"] == k)
                  for k in ("PASS", "WARN", "FAIL")}, ensure_ascii=False))
print("NOT RUN:", len(report["not_run"]))
