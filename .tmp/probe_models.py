"""HCSP 第二阶段：基础模型逐项实测探针（只读 + .tmp 临时副本，不改动原始模型）。

覆盖：文件完整性 → 本地哈希（仅 TOFU 基线）→ 许可状态 → 会话创建 →
输入输出匹配 → 实际推理 → 会话复用/释放/损坏/缺失/版本不兼容。
输出 JSON：validation/evidence/stage2_model_acceptance_2026-12-24/model_probe.json
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

EVID = ROOT / "validation" / "evidence" / "stage2_model_acceptance_2026-12-24"
TMP = ROOT / ".tmp"
EVID.mkdir(parents=True, exist_ok=True)
TMP.mkdir(parents=True, exist_ok=True)


def finite(x) -> bool:
    import numpy as np
    try:
        return bool(np.isfinite(x).all())
    except Exception:
        return False


def main() -> int:
    report: dict = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "env": {},
                     "models": [], "inference": {}, "edge_cases": {}, "notes": []}

    # ---- 运行时环境 ----
    try:
        import onnxruntime as ort
        report["env"]["onnxruntime_version"] = ort.__version__
        report["env"]["available_providers"] = list(ort.get_available_providers())
    except Exception as exc:
        report["env"]["onnxruntime_error"] = f"{type(exc).__name__}: {exc}"
    report["env"]["platform"] = platform.platform()
    report["env"]["python"] = sys.version.split()[0]
    report["env"]["cpu_count"] = os.cpu_count()

    from app.core import models, model_manager
    from app.core.swap import SwapEngine
    from app.core.media import imread_unicode
    import numpy as np
    import cv2

    manager = model_manager.manager

    # ---- 静态清单 / 完整性 / 许可 ----
    for item in models.MODEL_ITEMS:
        path = models._active_path(item)
        exists = path.exists()
        size_actual = path.stat().st_size if exists else 0
        lic = models.license_status(item.key)
        row = {
            "key": item.key, "name": item.name, "required": item.required,
            "version": manager.current(item.key), "path": str(path),
            "exists": exists, "size_actual": size_actual, "size_expected": item.expect,
            "size_ok": bool(exists and size_actual >= int(item.expect * 0.92)),
            "installed": models.is_installed(item),
            "manifest_sha256": "", "local_sha256": "",
            "hash_source": "trusted_catalog 未填充；本地重算仅为 TOFU 基线，不能证明与官方发布一致",
            "license": lic["license"], "license_status": lic["status"],
            "license_detail": lic["detail"],
            "commercial_allowed": lic["commercial_allowed"],
            "block_reason": models.model_block_reason(item.key),
        }
        # 清单哈希（versions.json 当前版本）
        try:
            entry = manager.entry(item.key)
            row["manifest_sha256"] = str(entry.get("sha256") or "")
        except Exception as exc:
            row["manifest_sha256"] = f"<读取失败 {type(exc).__name__}>"
        if exists:
            try:
                row["local_sha256"] = models.sha256_file(path)
            except Exception as exc:
                row["local_sha256"] = f"<读取失败 {type(exc).__name__}: {exc}>"
        report["models"].append(row)

    # ---- 引擎实例化 + 状态 ----
    engine = SwapEngine()
    st0 = engine.status
    report["engine_initial"] = {
        "backend": st0.backend, "swap_ready": st0.swap_ready, "device": st0.device,
        "provider": st0.provider, "reason": st0.reason, "detail": st0.detail}

    src_img = imread_unicode(str(ROOT / "assets" / "demo" / "source_face.jpg"))
    tgt_img = imread_unicode(str(ROOT / "assets" / "demo" / "target_group.jpg"))
    report["env"]["source_image_shape"] = list(src_img.shape) if src_img is not None else None
    report["env"]["target_image_shape"] = list(tgt_img.shape) if tgt_img is not None else None

    # ---- 1. YuNet 检测 ----
    try:
        ok = engine.ensure_loaded()
        report["engine_initial"]["ensure_loaded"] = ok
        report["engine_initial"]["detail_after_load"] = engine.status.detail
        faces = engine.detect(src_img)
        f0 = faces[0] if faces else None
        report["inference"]["yunet"] = {
            "loaded": True, "face_count": len(faces),
            "first_box": list(map(float, f0.box)) if f0 else None,
            "first_score": round(float(f0.score), 4) if f0 else None,
            "landmark_shape": list(map(int, f0.landmark.shape)) if f0 else None,
            "landmark_finite": bool(finite(f0.landmark)) if f0 else False,
            "detector_type": type(engine.detector).__name__,
        }
    except Exception as exc:
        report["inference"]["yunet"] = {"loaded": False, "error": f"{type(exc).__name__}: {exc}"}

    # ---- 2. ArcFace 特征 ----
    try:
        face = engine.prepare_source(src_img)
        if face is None:
            report["inference"]["arcface"] = {"error": "prepare_source 返回 None"}
        else:
            emb = face.normed
            sess1 = id(manager._sessions.get(("arcface", manager.current("arcface"))))
            # 第二次调用：命中来源缓存，会话应复用
            face2 = engine.prepare_source(src_img)
            sess2 = id(manager._sessions.get(("arcface", manager.current("arcface"))))
            report["inference"]["arcface"] = {
                "loaded": True, "embedding_dim": int(emb.size),
                "finite": bool(finite(emb)), "l2_norm": round(float(np.linalg.norm(emb)), 6),
                "min": round(float(emb.min()), 5), "max": round(float(emb.max()), 5),
                "session_reused": sess1 == sess2,
                "session_count_after": manager.session_count(),
            }
    except Exception as exc:
        report["inference"]["arcface"] = {"loaded": False, "error": f"{type(exc).__name__}: {exc}"}

    # ---- 3. EMAP 结构 ----
    try:
        emap = engine._load_emap()
        report["inference"]["emap"] = {
            "loaded": True, "shape": list(map(int, emap.shape)), "dtype": str(emap.dtype),
            "finite": bool(finite(emap)), "min": round(float(emap.min()), 5),
            "max": round(float(emap.max()), 5),
            "is_512x512": tuple(emap.shape) == (512, 512),
        }
    except Exception as exc:
        report["inference"]["emap"] = {"loaded": False, "error": f"{type(exc).__name__}: {exc}"}

    # ---- 4. InSwapper 换脸出图 ----
    try:
        face = engine.prepare_source(src_img)
        t0 = time.perf_counter()
        out, n = engine.swap(tgt_img, face, restore=False, color=True, feather=0.22)
        sec = round(time.perf_counter() - t0, 3)
        diff = float(np.mean(np.abs(out.astype("int16") - tgt_img.astype("int16"))))
        report["inference"]["inswapper"] = {
            "loaded": True, "output_shape": list(map(int, out.shape)),
            "output_dtype": str(out.dtype), "output_finite": bool(finite(out)),
            "faces_swapped": int(n), "seconds": sec,
            "mean_abs_diff_vs_target": round(diff, 4),
            "session_count": manager.session_count(),
        }
        # 保存一张实拍出图留证
        out_path = EVID / "inswapper_probe_output.jpg"
        from app.core.media import imwrite_unicode
        imwrite_unicode(str(out_path), out)
        report["inference"]["inswapper"]["saved_output"] = str(out_path)
    except Exception as exc:
        report["inference"]["inswapper"] = {"loaded": False, "error": f"{type(exc).__name__}: {exc}"}

    # ---- 5. GFPGAN 修复前后对比 ----
    try:
        faces = engine.detect(tgt_img)
        if not faces:
            report["inference"]["gfpgan"] = {"error": "目标图未检测到人脸"}
        else:
            f0 = faces[0]
            x, y, w, h = [int(round(v)) for v in f0.box[:4]]
            before = tgt_img[y:y + h, x:x + w].astype(np.float32)
            t0 = time.perf_counter()
            fixed = engine._restore_one(tgt_img, f0.landmark, strength=1.0)
            sec = round(time.perf_counter() - t0, 3)
            after = fixed[y:y + h, x:x + w].astype(np.float32)
            roi_diff = float(np.mean(np.abs(after - before)))
            gfpgan_loaded = ("gfpgan", manager.current("gfpgan")) in manager._sessions
            report["inference"]["gfpgan"] = {
                "loaded": gfpgan_loaded, "output_shape": list(map(int, fixed.shape)),
                "output_finite": bool(finite(fixed)), "faces": len(faces),
                "roi_mean_abs_diff": round(roi_diff, 4), "seconds": sec,
                "last_restore_error": engine._last_restore_error or "",
                "note": "roi_diff>0 且会话已加载视为真实修复；diff≈0 需检查降级路径",
            }
            from app.core.media import imwrite_unicode
            imwrite_unicode(str(EVID / "gfpgan_probe_output.jpg"), fixed)
    except Exception as exc:
        report["inference"]["gfpgan"] = {"loaded": False, "error": f"{type(exc).__name__}: {exc}"}

    # ---- 6. OpenCV DNN 兼容检测模型 ----
    try:
        dnn_dir = ROOT / "Models" / "opencv_faces"
        proto = dnn_dir / "deploy.prototxt"
        caffe = dnn_dir / "res10_300x300_ssd_iter_140000.caffemodel"
        net = cv2.dnn.readNet(str(proto), str(caffe))
        blob = cv2.dnn.blobFromImage(cv2.resize(tgt_img, (300, 300)), 1.0,
                                     (300, 300), (104, 117, 123))
        net.setInput(blob)
        det = net.forward()
        report["inference"]["opencv_dnn"] = {
            "loaded": True, "detection_shape": list(map(int, det.shape)),
            "finite": bool(finite(det)),
            "detections_over_05": int((det[0, 0, :, 2] > 0.5).sum()),
        }
    except Exception as exc:
        report["inference"]["opencv_dnn"] = {"loaded": False, "error": f"{type(exc).__name__}: {exc}"}

    # ---- 边界用例 ----
    # 6a. 文件缺失
    try:
        manager.verify_file("yunet", "__version_missing__")
        report["edge_cases"]["missing_file"] = {"ok": False, "note": "未按预期报错"}
    except Exception as exc:
        report["edge_cases"]["missing_file"] = {
            "ok": True, "exception": type(exc).__name__, "message": str(exc)[:160]}

    # 6b. 文件损坏（截断副本，不碰原始文件）
    try:
        src = models.item_by_key("yunet").path
        bad = TMP / "corrupt_yunet.onnx"
        with open(src, "rb") as f:
            head = f.read(4096)
        bad.write_bytes(head)
        try:
            manager._build("yunet", bad)
            report["edge_cases"]["corrupt_file"] = {"ok": False, "note": "截断文件仍被加载"}
        except Exception as exc:
            report["edge_cases"]["corrupt_file"] = {
                "ok": True, "exception": type(exc).__name__, "message": str(exc)[:160]}
    except Exception as exc:
        report["edge_cases"]["corrupt_file"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # 6c. 版本不兼容 / 不存在版本热更换
    try:
        res = manager.swap_model("arcface", "v999_not_exist")
        report["edge_cases"]["version_incompatible"] = {
            "ok": bool(not res.get("ok")), "result": res}
    except Exception as exc:
        report["edge_cases"]["version_incompatible"] = {
            "ok": False, "exception": type(exc).__name__, "message": str(exc)[:160]}

    # 6d. Session 释放后重新加载
    try:
        released = engine.release_sessions()
        after_release = manager.session_count()
        reloaded = engine.ensure_loaded()
        report["edge_cases"]["session_release_reload"] = {
            "released_count": released, "session_count_after_release": after_release,
            "reloaded_ok": bool(reloaded), "session_count_after_reload": manager.session_count()}
    except Exception as exc:
        report["edge_cases"]["session_release_reload"] = {"ok": False,
                                                          "error": f"{type(exc).__name__}: {exc}"}

    # 6e. Provider 回退事件记录
    report["edge_cases"]["provider_fallback_events"] = list(manager.provider_events)[-5:]
    report["edge_cases"]["provider_active"] = report["env"].get("available_providers")

    # 6f. 本机无法执行的用例（如实标注，不冒充通过）
    report["edge_cases"]["not_run"] = [
        {"case": "CUDA Provider 加载失败", "reason": "本机构建/运行环境无 CUDAExecutionProvider（虚拟机虚拟 GPU），未实测 GPU 路径；代码降级链路见 ModelManager._provider_candidates"},
        {"case": "显存不足", "reason": "无独立显存设备，未实测 OOM 分支；运行期兜底见 SwapEngine._swap_impl 的 restore 异常保护与模型会话回滚"},
        {"case": "运行中切换模型", "reason": "仅用不存在版本验证了 swap_model 失败回滚；同一模型族真实双版本切换需准备第二份权重，当前 Models 目录每模型仅一份"},
    ]

    out_json = EVID / "model_probe.json"
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n[证据] {out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
