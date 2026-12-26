"""v6.1 质量增强模块自检：关键点/解析/光照匹配/质量报告/智能调度/超分/分割/台账/实时跟踪。

全部使用本机真实模型（缺失的 AI 模型走降级路径并显式标注），
输出 Cache/v61_test/ 下的测试产物。
"""
from __future__ import annotations

import json
import os
os.environ.pop("HCSP_HOME", None)

import sys
import tempfile
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.core import (face_parsing, illumination_match, landmarker,  # noqa: E402
                      quality_assessment, sam2_segmenter, scheduler, upscaler)
from app.core.faces import TrackedDetector, TrackedFace  # noqa: E402
from app.core.settings import settings  # noqa: E402
from app.engines import registry  # noqa: E402
from app.pipeline.ledger import Ledger  # noqa: E402

SRC = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
TGT = os.path.join(ROOT, "assets", "demo", "target_group.jpg")
OUT = os.path.join(ROOT, "Cache", "v61_test")


class Check:
    def __init__(self):
        self.pass_n = self.fail_n = 0

    def run(self, name: str, fn):
        try:
            detail = fn()
            self.pass_n += 1
            print(f"PASS  {name}" + (f"  -> {detail}" if detail is not None else ""))
        except Exception as exc:
            self.fail_n += 1
            print(f"FAIL  {name}  -> {type(exc).__name__}: {exc}")

    def ok(self):
        print(f"\n{self.pass_n}/{self.pass_n + self.fail_n} 项通过")
        return self.fail_n == 0


def imread(path: str) -> np.ndarray:
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    if not os.path.exists(SRC) or not os.path.exists(TGT):
        print("缺少演示素材 assets/demo")
        return 2
    src = imread(SRC)
    tgt = imread(TGT)
    small_tgt = cv2.resize(tgt, (800, 450), interpolation=cv2.INTER_AREA)
    c = Check()

    # ---------------- 关键点 ----------------
    def lm_status():
        st = landmarker.status()
        assert {"backend", "available", "reason"} <= set(st), st
        return f"{st['backend']}：{st['reason']}"
    c.run("关键点后端状态可读", lm_status)

    def lm_analyze():
        faces = registry.get("detect_faces").run(image=src)["faces"]
        assert faces, "来源照片没检测到人脸"
        f = max(faces, key=lambda x: x["box"][2] * x["box"][3])
        res = landmarker.analyze(src, f["box"], np.array(f["landmark"], np.float32))
        assert res["valid"], res
        assert len(res["blendshapes"]) == 52, len(res["blendshapes"])
        assert res["landmark_count"] in (5, 478), res["landmark_count"]
        assert "pose_score" in res["pose"] and res["pose"]["label"], res["pose"]
        return (f"{res['backend']} · 点数 {res['landmark_count']} · "
                f"{res['pose']['label']}（yaw {res['pose']['yaw']}°）")
    c.run("姿态/表情分析可用（MediaPipe 或五点几何）", lm_analyze)

    def lm_side():
        lm = np.array([[40, 50], [80, 50], [92, 70], [45, 90], [80, 90]], np.float32)
        pose = landmarker.pose_from_five([20, 20, 90, 90], lm)
        assert abs(pose["yaw"]) > 15, pose
        assert pose["label"] != "正面", pose["label"]
        return f"yaw={pose['yaw']}° · {pose['label']}"
    c.run("偏转五点识别为侧脸", lm_side)

    # ---------------- 人脸解析 ----------------
    def parse_face():
        faces = registry.get("detect_faces").run(image=src)["faces"]
        f = max(faces, key=lambda x: x["box"][2] * x["box"][3])
        x, y, w, h = [int(v) for v in f["box"]]
        pad = int(max(w, h) * 0.15)
        crop = src[max(0, y - pad):min(src.shape[0], y + h + pad),
                   max(0, x - pad):min(src.shape[1], x + w + pad)]
        lm = np.array(f["landmark"], np.float32).copy()
        lm[:, 0] -= max(0, x - pad)
        lm[:, 1] -= max(0, y - pad)
        res = face_parsing.parse(crop, lm)
        assert res["labels"].shape == crop.shape[:2], res["labels"].shape
        for key in ("skin", "eye", "brow", "lips", "nose", "hair"):
            assert key in res["masks"], key
        assert res["backend"] in ("heuristic", "bisenet"), res["backend"]
        prot, info = face_parsing.protected_mask(crop, lm)
        assert prot.shape == crop.shape[:2], prot.shape
        assert "skipped" in info
        assert res["glasses_ratio"] == 0.0, f"无眼镜人脸不应误判为眼镜：{res['glasses_ratio']}"
        return (f"{res['backend']} · 眼镜 {res['glasses_ratio']:.3f} · "
                f"头发 {res['hair_ratio']:.3f} · 保护 {info.get('protected_ratio')}")
    c.run("人脸解析分区与保护掩膜", parse_face)

    def parse_glasses():
        crop = cv2.resize(src, (512, 512))
        h, w = crop.shape[:2]
        # 在眼周画深色墨镜（左右镜片 + 鼻梁横梁），模拟明显眼镜/墨镜
        cv2.rectangle(crop, (int(w * 0.20), int(h * 0.34)),
                      (int(w * 0.47), int(h * 0.50)), (20, 20, 20), -1)
        cv2.rectangle(crop, (int(w * 0.53), int(h * 0.34)),
                      (int(w * 0.80), int(h * 0.50)), (20, 20, 20), -1)
        cv2.rectangle(crop, (int(w * 0.45), int(h * 0.38)),
                      (int(w * 0.55), int(h * 0.44)), (20, 20, 20), -1)
        lm = np.array([[0.36 * w, 0.42 * h], [0.64 * w, 0.42 * h],
                       [0.50 * w, 0.56 * h], [0.39 * w, 0.70 * h],
                       [0.61 * w, 0.70 * h]], np.float32)
        res = face_parsing.parse(crop, lm, use_model=False)
        assert res["glasses_ratio"] > 0.08, f"合成墨镜未被检出：{res['glasses_ratio']}"
        return f"眼镜占比 {res['glasses_ratio']:.3f}（合成墨镜样本）"
    c.run("启发式眼镜检测（合成墨镜样本）", parse_glasses)

    # ---------------- 光照匹配 ----------------
    def illum_match():
        rng = np.random.default_rng(7)
        base = rng.integers(70, 160, (160, 160, 3), dtype=np.uint8)
        target = np.clip(base.astype(np.float32) * 1.25
                         + np.array([10, 20, 30]), 0, 255).astype(np.uint8)
        mask = np.zeros((160, 160), np.float32)
        cv2.ellipse(mask, (80, 80), (55, 65), 0, 0, 360, 1.0, -1)
        before = illumination_match.analyze(base, target, mask)
        out, stats = illumination_match.match_local(base, target, mask)
        after = illumination_match.analyze(out, target, mask)
        assert stats.get("applied"), stats
        assert after["delta_e"] < before["delta_e"], (before, after)
        assert "shadow_gain" in stats, stats
        return (f"ΔE {before['delta_e']} → {after['delta_e']}；"
                f"亮度增益 {stats.get('luminance_gain')} 阴影 {stats.get('shadow_gain')}")
    c.run("LAB 光照匹配降低色差并协调阴影", illum_match)

    # ---------------- 质量评估 ----------------
    def qa_assess():
        good = quality_assessment.assess_final({
            "faces": 1, "identity": 0.72, "threshold": 0.45, "pose_score": 0.05,
            "occlusion_ratio": 0.02, "expression_valid": True, "face_size": 180,
            "sharpness": 160, "color_step": 0.05, "edge_stop": 0.20,
            "blended_ratio": 0.60, "color_delta_e": 4.0})
        bad = quality_assessment.assess_final({
            "faces": 1, "identity": 0.20, "threshold": 0.45, "pose_score": 0.05,
            "occlusion_ratio": 0.45, "expression_valid": True, "face_size": 180,
            "sharpness": 10, "color_step": 0.22, "edge_stop": 0.8,
            "blended_ratio": 0.98, "color_delta_e": 30.0})
        assert good["verdict"] == "pass" and good["grade"] in ("A", "B"), good
        assert bad["verdict"] in ("retry", "fail"), bad
        assert {"identity", "occlusion", "sharpness"} <= set(bad["defects"]), bad["defects"]
        assert bad["suggestions"], bad["suggestions"]
        return (f"好样本 {good['overall_100']} 分/{good['grade']}；"
                f"差样本 {bad['overall_100']} 分/{bad['grade']}，缺陷 {bad['defects']}")
    c.run("多维度评分/等级/建议", qa_assess)

    def qa_stages():
        det = registry.get("detect_faces").run(image=small_tgt)
        inp = quality_assessment.analyze_input(small_tgt, det["faces"])
        assert inp["faces"] >= 1 and inp["score"] > 0, inp
        f = max(det["faces"], key=lambda x: x["box"][2] * x["box"][3])
        reg = quality_assessment.analyze_regions(small_tgt, f["box"], f["landmark"])
        assert reg["available"] and "occlusion" in reg, reg
        assert "face_sharpness" in reg, reg
        rep = quality_assessment.build_report(
            inp, reg, {"stage": "synthesis", "available": True},
            {"stage": "fusion", "available": True},
            quality_assessment.assess_final({"faces": 1, "identity": 0.6,
                                             "sharpness": 80, "occlusion_ratio": 0.0}))
        assert rep["stages"]["input"]["available"] and rep["text"], rep
        return (f"输入 {inp['faces']} 张脸/评分 {inp['score']}；"
                f"区域 {reg['backend']} 人脸清晰度 {reg['face_sharpness']}")
    c.run("五阶段报告组装（输入/区域/合成/融合/最终）", qa_stages)

    # ---------------- 智能调度 ----------------
    def sched_cases():
        ctx = {"width": 400, "height": 300, "faces": 1, "min_face": 50,
               "sharpness": 22, "face_sharpness": 18, "color_delta_e": 18,
               "glasses_ratio": 0.05, "occlusion_ratio": 0.0, "pose_score": 0.3,
               "yaw": 25, "restore_available": True, "gfpgan_available": True,
               "codeformer_available": False, "device": "CPU"}
        p = scheduler.decide(ctx, mode="offline")
        assert p.enabled("landmarker") and p.enabled("face_parsing"), p.summary()
        assert p.enabled("illumination_match") and p.enabled("restore"), p.summary()
        assert p.get("restore").strength > 0, p.get("restore")
        assert p.enabled("upscaler"), p.summary()
        rt = scheduler.decide(ctx, mode="realtime")
        assert not rt.enabled("restore") and not rt.enabled("upscaler"), rt.summary()
        assert not rt.enabled("codeformer_compare"), rt.summary()
        clear = scheduler.decide({"width": 1600, "height": 900, "faces": 1,
                                  "sharpness": 220, "face_sharpness": 200,
                                  "color_delta_e": 1.0, "occlusion_ratio": 0.0},
                                 mode="offline")
        assert not clear.enabled("restore"), clear.summary()
        assert not clear.enabled("illumination_match"), clear.summary()
        assert not clear.enabled("upscaler"), clear.summary()
        return ("离线模糊+眼镜+色差：解析/光照/修复/超分全部触发；"
                "实时跳过修复/超分；清晰素材全部跳过")
    c.run("条件触发与实时资源策略", sched_cases)

    # ---------------- 超分 / 分割降级 ----------------
    def upscale_case():
        img = np.random.default_rng(1).integers(0, 256, (120, 160, 3), dtype=np.uint8)
        res = upscaler.upscale(img, 2)
        assert res["image"].shape[:2] == (240, 320), res["image"].shape
        assert res["backend"] == "lanczos" and res["ai"] is False, res
        assert res["fallback"] is True, res
        return f"{res['backend']} ×{res['scale']}：{res['note']}"
    c.run("Real-ESRGAN 缺失时回退 Lanczos（标注非 AI）", upscale_case)

    def sam_case():
        res = sam2_segmenter.segment_person(small_tgt)
        assert res["mask"] is not None and res["mask"].shape == small_tgt.shape[:2], res
        assert res["backend"] in ("sam2", "grabcut", "ellipse"), res
        return f"{res['backend']}（ai={res['ai']}，fallback={res['fallback']}）：{res['note']}"
    c.run("SAM 2 缺失时回退 GrabCut 人像分割", sam_case)

    # ---------------- 台账 ----------------
    def ledger_case():
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pipeline.json")
            led = Ledger(path, "selftest")
            rec = led.module("face_parsing", "face_parsing", fallback="回退椭圆遮罩",
                             mode="offline")
            led.ok_with_quality(rec, before=0.50, after={"overall": 0.72}, note="ok")
            rec2 = led.module("upscale", "upscaler", fallback="Lanczos")
            led.fallback(rec2, "模型缺失", "保持原分辨率")
            led.set_meta("quality_report", {"overall": 0.72, "grade": "B"})
            data = json.loads(open(path, encoding="utf-8").read())
            st = data["stages"]
            assert st[0]["module"] == "face_parsing" and st[0]["quality_delta"] == 0.22, st[0]
            assert st[1]["status"] == "ok" and st[1].get("degraded") is True, st[1]
            assert "模型缺失" in st[1]["fallback"], st[1]
            assert st[1]["note"] == "保持原分辨率", st[1]
            assert data["meta"]["quality_report"]["grade"] == "B", data["meta"]
            return f"模块/回退/质量变化记录正常（delta={st[0]['quality_delta']}）"
    c.run("任务台账记录模块、回退与质量变化", ledger_case)

    # ---------------- 引擎集成 ----------------
    eng = registry.engine()
    if eng.ensure_loaded():
        source = eng.prepare_source(SRC)

        def swap_integration():
            t0 = time.time()
            out, n = eng.swap(small_tgt, source, restore=False, color=True,
                              face_parsing=True, illumination_strength=1.0)
            info = dict(eng.last_swap_info)
            assert n >= 1, n
            assert out.shape == small_tgt.shape
            assert info.get("parsing"), info
            assert "backend" in info["parsing"], info["parsing"]
            assert "pose" in info and info["pose"], info.get("pose")
            assert "landmarker" in info, info
            cv2.imencode(".jpg", out)[1].tofile(os.path.join(OUT, "swap_v61.jpg"))
            return (f"{n} 张脸 {time.time() - t0:.1f}s；解析 {info['parsing'].get('backend')}；"
                    f"姿态 {info['pose'].get('label')}；光照 "
                    f"{(info.get('illumination') or {}).get('delta_e_after', '未执行')}")
        c.run("换脸链路接入解析遮罩/姿态/光照匹配", swap_integration)

        def restore_strength_fix():
            seen = {"strength": None}
            orig = eng._restore_one

            def fake_restore(frame, lm, strength=1.0):
                seen["strength"] = float(strength)
                return frame
            eng._restore_one = fake_restore
            old_cfg = settings.get("swap_restore_strength", 0.0)
            try:
                settings.set("swap_restore_strength", 0.0)
                eng.swap(small_tgt, source, restore=True, restore_strength=0.0,
                         face_parsing=False, illumination_strength=0.0)
            finally:
                eng._restore_one = orig
                settings.set("swap_restore_strength", old_cfg)
            assert seen["strength"] is not None and seen["strength"] > 0.5, seen
            return f"restore=True 且强度=0 时自动采用 {seen['strength']:.2f}"
        c.run("修复强度默认值不再静默失效", restore_strength_fix)

        def registry_quality():
            q = registry.get("evaluate_quality").run(
                image=small_tgt, source_path=SRC, threshold=0.45)
            rep = q.get("quality_report") or {}
            assert rep and rep.get("scores"), q
            assert q.get("quality_grade") in ("A", "B", "C", "D"), q.get("quality_grade")
            assert "suggestions" in q, q
            return (f"{q.get('quality_grade')} 级 {rep.get('overall_100')} 分；"
                    f"分项 {list(rep.get('scores', {}))}")
        c.run("evaluate_quality 输出多维度质量报告", registry_quality)
    else:
        print("SKIP  引擎未就绪，跳过换脸链路集成测试")

    # ---------------- 实时跟踪状态机 ----------------
    def tracking_case():
        box = (100.0, 100.0, 80.0, 80.0)
        lm = np.array([[130, 130], [150, 130], [140, 145], [132, 160], [150, 160]],
                      np.float32)
        state = {"has": True}

        def fake_detect(frame):
            if not state["has"]:
                return []
            return [TrackedFace(box, lm.copy(), 0.9, 7)]

        td = TrackedDetector(fake_detect, key_every=0, hold_frames=2, redetect_every=3)
        td._track = lambda gray: []           # 强制走全图分支，专注状态机
        frame = np.full((240, 320, 3), 60, np.uint8)
        r0 = td.detect(frame)
        assert r0 and not r0[0].held and td.state in ("tracking", "init"), (r0, td.state)
        state["has"] = False
        r1 = td.detect(frame)
        r2 = td.detect(frame)
        assert r1 and r1[0].held, r1
        assert r2 and r2[0].held, r2
        r3 = td.detect(frame)
        broad = [r3, td.detect(frame)]
        assert any(x == [] for x in broad) and td.state == "lost", (broad, td.state)
        state["has"] = True
        r5 = None
        for _ in range(6):
            r5 = td.detect(frame)
            if r5 and not r5[0].held:
                break
        assert r5 and not r5[0].held and td.state == "recovered", (r5, td.state)
        st = td.stats
        assert st["held_frames"] >= 2 and st["hold_events"] >= 1, st
        assert st["recover_events"] >= 1 and st["lost_events"] >= 1, st
        return (f"状态：tracking → holding(held={st['held_frames']}) → lost → "
                f"{td.state}（周期重检恢复）")
    c.run("实时跟踪状态机：短暂保持/丢失/周期重检恢复", tracking_case)

    def preview_case():
        from app.core.realtime import LiveSwapper
        live = LiveSwapper(eng if eng.status.swap_ready else None)
        live._frame_idx = 10
        live._fps.tick()
        live._tracker._state = "tracking"
        live._update_preview([TrackedFace((0, 0, 10, 10), np.zeros((5, 2), np.float32),
                                          0.9, 1, False)], 1, 0.03)
        p = live.preview()
        assert "tracking_state" in p and "quality" in p, p
        text = live.preview_text()
        for token in ("检测", "跟踪", "质量", "模型", "fps", "ms"):
            assert token in text, text
        return text
    c.run("实时质量预览（检测/跟踪/质量/模型/FPS/延迟）", preview_case)

    ok = c.ok()
    print("v6.1 自检" + ("通过" if ok else "存在失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
