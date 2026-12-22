"""v6.2.1 优化自检：默认值/迁移、调度阈值、修复模型选择、实时条件触发、UI 与资源释放。

用法：python -m tools.selftest_v621
素材：assets/testset/（由 python -m tools.make_test_assets 生成）
"""
from __future__ import annotations

import os
import sys
from contextlib import contextmanager

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ai import assistant  # noqa: E402
from app.ai.planner import MaterialFacts  # noqa: E402
from app.core import (face_parsing, hardware, illumination_match,  # noqa: E402
                      model_manager, occlusion, quality_assessment, scheduler)
from app.core import job_scheduler as js  # noqa: E402
from app.core.paths import APP_VERSION  # noqa: E402
from app.core.realtime import LiveSwapper  # noqa: E402
from app.core.settings import (DEFAULTS, SETTINGS_SCHEMA,  # noqa: E402
                               migrate_v621_defaults, settings)
from app.core.swap import SwapEngine  # noqa: E402
from app.engines import registry  # noqa: E402

TEST = os.path.join(ROOT, "assets", "testset")
OUT = os.path.join(ROOT, "Cache", "v621_test")


class Check:
    def __init__(self):
        self.pass_n = self.fail_n = 0

    def run(self, name, fn):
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


def imread(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)


@contextmanager
def _with_settings(pairs):
    olds = {k: settings.get(k) for k in pairs}
    try:
        for k, v in pairs.items():
            settings.set(k, v)
        yield
    finally:
        for k, v in olds.items():
            settings.set(k, v)


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    if not os.path.exists(os.path.join(TEST, "frontal.jpg")):
        print("缺少 assets/testset，请先运行 python -m tools.make_test_assets")
        return 2
    c = Check()

    def version_case():
        # v6.3.2.1 起版本号为四段；兼容旧三段（补 0）。校验 APP_VERSION 与三个打包版本资源一致。
        parts = [int(x) for x in APP_VERSION.split(".")]
        assert len(parts) in (3, 4) and all(p >= 0 for p in parts), APP_VERSION
        if len(parts) == 3:
            parts.append(0)
        expect_tuple = f"({parts[0]}, {parts[1]}, {parts[2]}, {parts[3]})"
        expect_text = ".".join(str(p) for p in parts)
        for name in ("version_app.txt", "version_installer.txt", "version_uninstaller.txt"):
            text = open(os.path.join(ROOT, "packaging", name), encoding="utf-8").read()
            assert expect_text in text and expect_tuple in text, (name, text[:120])
        return f"APP_VERSION={APP_VERSION} · 文件版本 {expect_text}"
    c.run("版本号与打包版本资源一致", version_case)

    def defaults_case():
        cores = int(hardware.physical_cores() or 0)
        expect_threads = max(1, min(6, cores))
        assert DEFAULTS.get("restore_auto_select") is True, DEFAULTS.get("restore_auto_select")
        assert DEFAULTS.get("identity_fallback_enabled") is True
        assert int(DEFAULTS.get("ort_intra_op_threads") or 0) == expect_threads, (
            DEFAULTS.get("ort_intra_op_threads"), expect_threads)
        assert int(DEFAULTS.get("settings_schema") or 0) == SETTINGS_SCHEMA
        return f"物理核 {cores} · 线程 {expect_threads} · schema {SETTINGS_SCHEMA}"
    c.run("v6.2.1 默认值落地", defaults_case)

    def migration_case():
        old = {"restore_auto_select": False, "identity_fallback_enabled": False,
               "ort_intra_op_threads": 0}
        changed = migrate_v621_defaults(old, had_schema=False)
        assert changed and old["restore_auto_select"] is True
        assert old["identity_fallback_enabled"] is True
        assert int(old["ort_intra_op_threads"]) >= 1
        assert old["settings_schema"] == 621
        keep = {"restore_auto_select": False, "identity_fallback_enabled": False,
                "ort_intra_op_threads": 2, "settings_schema": 621}
        assert migrate_v621_defaults(keep, had_schema=True) is False
        assert keep["restore_auto_select"] is False and keep["ort_intra_op_threads"] == 2
        return "旧配置一次性迁移；迁移后尊重用户手动关闭"
    c.run("配置迁移一次性且不覆盖后续选择", migration_case)

    def cores_case():
        cores = int(hardware.physical_cores() or 0)
        logical = int(os.cpu_count() or 0)
        assert 1 <= cores <= max(1, logical), (cores, logical)
        return f"物理核 {cores} / 逻辑核 {logical}"
    c.run("物理核心数检测", cores_case)

    def ort_case():
        cfg = model_manager.RuntimeConfig(intra_op_threads=0)
        so = model_manager.build_session_options(cfg)
        expect = max(1, min(6, int(hardware.physical_cores() or os.cpu_count() or 4)))
        assert int(so.intra_op_num_threads) == expect, (so.intra_op_num_threads, expect)
        so2 = model_manager.build_session_options(
            model_manager.RuntimeConfig(intra_op_threads=2))
        assert int(so2.intra_op_num_threads) == 2
        return f"自动 {so.intra_op_num_threads} 线程（上限 6）；显式 2 生效"
    c.run("ORT 线程按物理核数自动且不超过 6", ort_case)

    def illum_case():
        de = scheduler.illumination_decision
        assert de(1.0)[0] is False, de(1.0)
        run, s3, _ = de(3.0)
        assert run and s3 == 0.75, (run, s3)
        run, s8, _ = de(8.0)
        assert run and s8 == 0.85, (run, s8)
        run, s25, _ = de(25.0)
        assert run and s25 == 1.0, (run, s25)
        run, sf, _ = de(0.0, face_diff=16.0)
        assert run and sf == 0.85, (run, sf)
        run, sc, _ = de(0.0, color_step=0.10)
        assert run and sc == 0.75, (run, sc)
        return "ΔE 1→跳过 / 3→0.75 / 8→0.85 / 25→1.0；局部亮度差兼容"
    c.run("光照强度按 ΔE 分段映射", illum_case)

    def illum_cap_case():
        with _with_settings({"illumination_match_strength": 0.8}):
            run, s, why = scheduler.illumination_decision(25.0)
            assert run and abs(s - 0.8) < 1e-6, (run, s, why)
            assert abs(illumination_match._strength(1.0) - 0.8) < 1e-6
        with _with_settings({"illumination_match_strength": 0.0}):
            assert scheduler.illumination_decision(25.0)[0] is False
        return "设置强度 0.8 作为全局上限；强度 0 跳过"
    c.run("光照匹配强度设置作为上限", illum_cap_case)

    def parse_case():
        pn = scheduler.parsing_needed
        assert pn(realtime=True, glasses_ratio=0.01)[0] is True
        assert pn(realtime=True, occlusion_score=0.30)[0] is True
        assert pn(realtime=True, hair_ratio=0.04)[0] is True
        assert pn(realtime=True, faces=1)[0] is False
        assert pn(realtime=False, faces=1)[0] is True
        assert pn(realtime=False, faces=0)[0] is False
        assert pn(realtime=False, faces=1, parsing_available=False)[0] is False
        return "实时眼镜/遮挡/发际线触发；无问题跳过；离线默认启用"
    c.run("人脸解析条件触发（含实时发际线）", parse_case)

    def restore_model_case():
        def pick(sharp, codeformer=True, gfpgan=True, auto=True):
            with _with_settings({"restore_auto_select": auto}):
                ctx = {"width": 1600, "height": 900, "faces": 1, "min_face": 200,
                       "sharpness": sharp, "face_sharpness": sharp,
                       "color_delta_e": 1.0, "restore_requested": True,
                       "restore_available": True,
                       "gfpgan_available": gfpgan,
                       "codeformer_available": codeformer, "device": "CPU"}
                p = scheduler.decide(ctx, mode="offline")
                d = p.get("restore_model")
                return (d.params or {}).get("model") if d else None
        assert pick(20, auto=True) == "codeformer", pick(20, auto=True)
        assert pick(60, auto=True) == "gfpgan_1.4", pick(60, auto=True)
        assert pick(20, auto=False) == "gfpgan_1.4", pick(20, auto=False)
        assert pick(60, codeformer=True, gfpgan=False, auto=True) == "codeformer"
        assert pick(20, codeformer=False, gfpgan=False, auto=True) == "usm"
        return "自动 True：<35 CodeFormer / ≥35 GFPGAN；关闭后固定 GFPGAN；缺失回退 USM"
    c.run("修复模型按清晰度自动切换语义修正", restore_model_case)

    def engine_override_case():
        eng = SwapEngine()
        orig_entry = model_manager.manager.entry

        def fake_entry(key, version=None):
            if key == "gfpgan" and version == "codeformer":
                return {"path": "codeformer.onnx", "family": "codeformer"}
            return orig_entry(key, version)
        try:
            model_manager.manager.entry = fake_entry
            eng.set_restore_version("codeformer")
            spec = eng.restore_spec()
            assert spec is not None and spec.family == "codeformer", spec
            assert eng._restore_version == "codeformer"
        finally:
            model_manager.manager.entry = orig_entry
            eng.set_restore_version(None)
        assert eng._restore_version is None
        # 本机只装了 GFPGAN，CodeFormer 未安装时返回 None 且不抛异常
        assert assistant._restore_version_for("gfpgan_1.4") is None
        got = assistant._restore_version_for("codeformer")
        assert got is None or isinstance(got, str)
        return "按任务临时覆盖修复模型版本，不改全局 active；未安装时安全跳过"
    c.run("修复模型版本按任务覆盖", engine_override_case)

    def preview_text_case():
        eng = SwapEngine()
        live = LiveSwapper(eng)
        live._preview = {
            "faces": 1, "swapped": 1, "held": 0, "tracking_label": "跟踪中",
            "quality_label": "88 分", "identity_sim": 0.83, "occlusion_skipped": 2,
            "pose_label": "正面", "model": "InSwapper 128", "fps": 24.5,
            "latency_ms": 41.2,
        }
        live.last_preview = dict(live._preview)
        text = live.preview_text()
        assert "身份 0.83" in text and "遮挡跳过 2" in text, text
        assert "质量 88 分" in text and "24.5 fps" in text, text
        live._preview["occlusion_skipped"] = 0
        live.last_preview = dict(live._preview)
        assert "遮挡跳过" not in live.preview_text()
        return text
    c.run("实时预览文本包含身份相似度与遮挡跳过", preview_text_case)

    def realtime_adaptive_case():
        eng = SwapEngine()
        live = LiveSwapper(eng)
        frame = imread(os.path.join(TEST, "frontal.jpg"))
        assert live._adaptive_modules(frame, [])[0] is False
        g = imread(os.path.join(TEST, "glasses.jpg"))
        faces = eng.detect(g)
        assert faces, "眼镜素材未检测到人脸"
        live._probe_frame = 0
        parse_on, illum = live._adaptive_modules(g, faces, scene_changed=True)
        assert parse_on is True, live._adaptive_info
        assert 0.0 <= float(illum) <= 1.0, illum
        o = imread(os.path.join(TEST, "occlusion.jpg"))
        ofaces = eng.detect(o)
        assert ofaces, "遮挡素材未检测到人脸"
        live._probe_frame = 0
        parse_on2, _ = live._adaptive_modules(o, ofaces, scene_changed=True)
        assert parse_on2 is True, live._adaptive_info
        with _with_settings({"swap_face_parsing_realtime": True}):
            live._probe_frame = 0
            assert live._adaptive_modules(frame, eng.detect(frame),
                                          scene_changed=True)[0] is True
        with _with_settings({"smart_scheduler_enabled": False}):
            live._probe_frame = 0
            assert live._adaptive_modules(frame, eng.detect(frame),
                                          scene_changed=True) == (None, None)
        return f"眼镜解析={parse_on} 遮挡解析={parse_on2} 光照强度={illum}"
    c.run("实时模式按条件触发解析与光照", realtime_adaptive_case)

    def assets_case():
        names = ("frontal.jpg", "side_face.jpg", "low_light.jpg", "glasses.jpg",
                 "occlusion.jpg", "blur.jpg", "small_face.jpg")
        for name in names:
            assert os.path.exists(os.path.join(TEST, name)), name
        frontal = imread(os.path.join(TEST, "frontal.jpg"))
        blur = imread(os.path.join(TEST, "blur.jpg"))
        sf = quality_assessment.laplacian_var(frontal)
        sb = quality_assessment.laplacian_var(blur)
        assert sb < sf * 0.7, (sf, sb)
        low = imread(os.path.join(TEST, "low_light.jpg"))
        assert low.mean() < frontal.mean() * 0.8, (low.mean(), frontal.mean())
        g = imread(os.path.join(TEST, "glasses.jpg"))
        faces = registry.get("detect_faces").run(image=g)["faces"]
        gpar = face_parsing.analyze_face(g, faces[0]["box"], faces[0]["landmark"],
                                         use_model=False)
        assert float(gpar.get("glasses_ratio") or 0.0) >= 0.01, gpar
        o = imread(os.path.join(TEST, "occlusion.jpg"))
        ofaces = registry.get("detect_faces").run(image=o)["faces"]
        occ = occlusion.analyze_face(o, list(ofaces[0]["box"]), ofaces[0]["landmark"])
        assert float(occ.get("score") or 0.0) >= 0.30, occ
        from app.core import landmarker
        side = imread(os.path.join(TEST, "side_face.jpg"))
        sfaces = registry.get("detect_faces").run(image=side)["faces"]
        assert sfaces, "侧脸素材未检测到人脸"
        pose = landmarker.analyze(side, sfaces[0]["box"],
                                  np.asarray(sfaces[0]["landmark"], np.float32))["pose"]
        assert abs(float(pose.get("yaw") or 0.0)) > 12.0, pose
        small = imread(os.path.join(TEST, "small_face.jpg"))
        assert small.shape[0] < frontal.shape[0]
        return (f"正脸/侧脸(yaw {pose.get('yaw')}°)/低光照/眼镜({gpar.get('glasses_ratio')})/"
                f"遮挡({occ.get('score')})/模糊({sf:.0f}→{sb:.0f})/小脸 全部就绪")
    c.run("多条件回归素材库触发条件", assets_case)

    def video_schedule_case():
        frame = imread(os.path.join(TEST, "frontal.jpg"))
        h, w = frame.shape[:2]
        vid = os.path.join(OUT, "tiny.mp4")
        writer = cv2.VideoWriter(vid, cv2.VideoWriter_fourcc(*"mp4v"), 10, (w, h))
        assert writer.isOpened(), "无法创建测试视频"
        for _ in range(5):
            writer.write(frame)
        writer.release()
        sharp = float(quality_assessment.laplacian_var(frame))
        stats = {"faces": 1, "sharpness": sharp, "min_face": float(min(w, h)) * 0.5,
                 "occlusion_ratio": 0.0}
        facts = MaterialFacts(kind="video", width=w, height=h, duration=0.5, fps=10.0,
                              faces=1, people=1, source_suitable=True,
                              sharpness=sharp, min_face=stats["min_face"],
                              size_mb=0.1, motion=0.0, face_ratio=1.0, face_frames=5,
                              side_ratio=0.0, blur_ratio=0.0, occlusion_ratio=0.0,
                              motion_blur_type="", expression_consistency=0.0)
        _inp, _reg, sched = assistant._prepare_video_schedule(
            vid, stats, facts, {"sharpness": sharp, "tips": []}, False)
        assert sched is not None and sched.decisions, "视频调度未生成决策"
        args = assistant._sched_args_from(sched, True)
        assert "face_parsing" in args and "illumination_strength" in args, args
        return f"视频调度决策 {len(sched.decisions)} 项；sched_args={args}"
    c.run("视频流水线接入智能调度", video_schedule_case)

    def release_case():
        assert js.should_release_sessions(100.0) is True
        assert js.should_release_sessions(999999.0) is False
        assert js.should_release_sessions(0.0) is False
        from app.core import resources
        orig_avail = resources.available_mb
        orig_engine = registry.engine
        calls = {"n": 0}

        class Fake:
            def release_sessions(self):
                calls["n"] += 1
                return 3
        try:
            resources.available_mb = lambda: 100.0
            registry.engine = lambda: Fake()
            released, freed = js.maybe_release_engine()
            assert released and freed == 3 and calls["n"] == 1, (released, freed, calls)
        finally:
            resources.available_mb = orig_avail
            registry.engine = orig_engine
        return f"低内存阈值 {js.release_threshold_mb():.0f} MB；释放调用正常"
    c.run("任务间低内存自动释放引擎会话", release_case)

    def ui_case():
        from app.ui.main_window import MainWindow
        from app.ui.theme import apply_theme

        apply_theme(app)
        win = MainWindow()
        try:
            page = win.page_settings
            for attr in ("chk_restore_auto", "chk_face_parsing_realtime",
                         "chk_upscale_auto", "chk_upscale_model", "chk_parallel_tiles",
                         "chk_boost_auto", "spin_illum_strength", "combo_segmentation",
                         "combo_pixel_boost_realtime", "combo_realtime_max_side",
                         "combo_upscale_scale", "combo_tracking_key_every"):
                assert hasattr(page, attr), attr
            assert page.chk_restore_auto.isChecked() is True
            assert page.chk_identity_fallback.isChecked() is True
            assert page.chk_upscale_auto.isChecked() is True
            assert page.chk_parallel_tiles.isChecked() is True
            tip = page.combo_pixel_boost.toolTip()
            assert "不是 AI 超分" in tip and "Real-ESRGAN" in tip, tip
            assert "Real-ESRGAN" in page.upscale_note.text()
            assert "最多 6" in page.ort_threads.itemText(0), page.ort_threads.itemText(0)
            assert hasattr(win, "live_preview_label")
            assert win.live_preview_label.maximumWidth() <= 420
        finally:
            win.hide()
            win.deleteLater()
            app.processEvents()
        return "设置页新增开关/下拉齐全；Pixel Boost ≠ Real-ESRGAN 提示；状态栏预览标签就绪"
    c.run("设置页与状态栏新增控件", ui_case)

    ok = c.ok()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())


