"""问题 8 自测：nvidia-smi 兼容、显存预检、探针与严格单任务队列。

产品规则固定为“同一时刻最多 1 个任务”；旧版 2 并发/背包放置测试已废弃。
没有 NVIDIA GPU 时，真机 CUDA 校准会标记 SKIP，不会伪造显存峰值。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QCoreApplication, QThread, Signal  # noqa: E402

from app.core import resources  # noqa: E402
from app.core.job_scheduler import JobScheduler  # noqa: E402
from app.core.jobs import JobOptions  # noqa: E402

_results: list[tuple[str, bool, str]] = []
_skipped: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def skip(name: str, detail: str) -> None:
    _skipped.append(name)
    print(f"SKIP {name} · {detail}")


def _fake_gpu(free: float = 12000, total: float = 24576) -> dict:
    return {"available": True, "name": "Fake NVIDIA RTX", "free_mb": free,
            "total_mb": total, "driver": "550.54.14", "count": 1,
            "gpus": [{"free_mb": free, "total_mb": total}], "source": "fake"}


class _FakeWorker(QThread):
    tick = Signal(str, int, str)
    done = Signal(str, dict)
    fail = Signal(str, str)

    def __init__(self, job, opts, seconds: float = 0.55) -> None:
        super().__init__()
        self.job = job
        self.opts = opts
        self.seconds = seconds
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        steps = 3
        for i in range(steps):
            if self._cancel:
                self.fail.emit(self.job.id, "任务已取消")
                return
            self.tick.emit(self.job.id, int((i + 1) * 90 / steps), "模拟处理")
            time.sleep(self.seconds / steps)
        self.done.emit(self.job.id, {"output": str(self.job.payload.get("out", "")),
                                     "resolution": "fake", "note": "fake"})


def _wait(app: QCoreApplication, predicate, timeout: float = 10.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


def test_parser() -> None:
    print("\n[1] nvidia-smi 多格式解析")
    cases = [
        ("0, NVIDIA GeForce RTX 4090, 20480 MiB, 24564 MiB, 550.54.14",
         0, 20480, 24564, "550.54.14"),
        ("GPU-abc, 8192, 24576, 550.54.14", 0, 8192, 24576, "550.54.14"),
        ("NVIDIA RTX 3060, 6144 MiB, 12288 MiB", 0, 6144, 12288, ""),
        ("0, NVIDIA A100, N/A, 40960 MiB, 535.104.05", 0, 0, 40960, "535.104.05"),
    ]
    for text, idx, free, total, driver in cases:
        g = resources.parse_nvidia_smi(text)
        ok = (g and (idx == 0 or g[0]["index"] == idx)
              and g[0]["free_mb"] == free and g[0]["total_mb"] == total
              and (not driver or g[0]["driver"] == driver))
        check(f"解析 {text.split(',')[1].strip()[:24]}", ok, g)
    multi = resources.parse_nvidia_smi(
        "0, RTX 4090, 20000 MiB, 24564 MiB, 550\n1, RTX 4090, 18000 MiB, 24564 MiB, 550")
    check("多卡返回两条", len(multi) == 2 and multi[1]["index"] == 1, multi)
    check("单位 GiB 换算", resources._mb("8 GiB") == 8192.0, resources._mb("8 GiB"))


def test_check_vram() -> None:
    print("\n[2] 显存准入")
    check("CPU 模式跳过检查", resources.check_vram(2600, False)[0])
    check("显存不足拒绝", not resources.check_vram(3000, True, _fake_gpu(2800))[0])
    check("显存充足放行", resources.check_vram(2600, True, _fake_gpu(5000))[0])
    check("阈值可按机型覆盖（非真机）",
          resources.check_vram(2800, True, _fake_gpu(3000))[0]
          and not resources.check_vram(2800, True, _fake_gpu(2700))[0])
    check("图像/视频/修复需求递增",
          resources.vram_need_mb("image") < resources.vram_need_mb("video")
          < resources.vram_need_mb("video", restore=True),
          (resources.vram_need_mb("image"), resources.vram_need_mb("video"),
           resources.vram_need_mb("video", restore=True)))


def test_monitor(tmp: Path) -> None:
    print("\n[3] 显存探针")
    old = resources.gpu_info
    try:
        resources.gpu_info = lambda: _fake_gpu(900)
        log = tmp / "vram.log"
        mon = resources.VramMonitor(reserve_mb=1000, log_path=log)
        st = mon.sample_once()
        check("低显存触发压力", st["pressure"] and st["free_mb"] == 900, st)
        check("探针写入 JSONL", log.exists() and '"free_mb"' in log.read_text("utf-8"), log)
        resources.gpu_info = lambda: _fake_gpu(5000)
        st2 = mon.sample_once()
        check("显存恢复解除压力", not st2["pressure"], st2)
        check("峰值/采样统计", mon.status()["samples"] == 2, mon.status())
        check("同步 monitor_vram 采样", resources.monitor_vram(0)["free_mb"] == 5000)
        check("健康卡文本", "空闲" in resources.vram_health(), resources.vram_health())
    finally:
        resources.gpu_info = old


def test_scheduler(app: QCoreApplication) -> None:
    print("\n[4] 严格单任务调度")
    probe = lambda: {"available_mb": 16000, "cuda": True,
                     "vram": _fake_gpu(12000, 24576)}
    s = JobScheduler(max_concurrent=2, vram_reserve_mb=512, probe=probe,
                     worker_factory=lambda job, opts: _FakeWorker(job, opts))
    peak = {"active": 0}
    s.changed.connect(lambda: peak.__setitem__("active", max(peak["active"], len(s._active))))
    job1 = s.submit("串行 A", "image", {"out": str(Path("a.jpg"))}, JobOptions())
    job2 = s.submit("串行 B", "image", {"out": str(Path("b.jpg"))}, JobOptions())
    job3 = s.submit("串行 C", "image", {"out": str(Path("c.jpg"))}, JobOptions())
    check("任何时刻只启动一个",
          _wait(app, lambda: len(s._active) == 1, 2.0), len(s._active))
    check("后面的任务排队并给等待提示",
          "排队第" in job3.message and ("预计等待" in job3.message), job3.message)
    check("活跃峰值=1", peak["active"] == 1, peak)
    check("三个任务依次完成", _wait(app, lambda: all(j.status == "已完成" for j in s.jobs), 8.0),
          [j.status for j in s.jobs])
    h = s.health()
    check("健康卡报告严格串行", h.get("serial") and h.get("max_concurrent") == 1, h)
    s.shutdown()


def test_resource_block(app: QCoreApplication, tmp: Path) -> None:
    print("\n[5] 显存/内存不足排队")
    low = lambda: {"available_mb": 900, "cuda": False, "vram": {"available": False}}
    s = JobScheduler(probe=low,
                     worker_factory=lambda job, opts: _FakeWorker(job, opts))
    job = s.submit("大图", "image", {"out": "z"}, JobOptions())
    check("内存不足不启动", job.status == "排队中", job.status)
    check("排队原因显示等待内存", "等待可用内存" in job.message, job.message)
    s.cancel(job.id)
    check("排队任务可取消", job.status == "已取消", job.status)
    s.shutdown()


def test_real_image_jobs(app: QCoreApplication, tmp: Path) -> None:
    print("\n[6] 真实轻量图片任务串行")
    import cv2
    import numpy as np
    target = tmp / "target.jpg"
    img = np.zeros((900, 1200, 3), dtype=np.uint8)
    img[:, :, 1] = 180
    cv2.imwrite(str(target), img)
    probe = lambda: {"available_mb": 16000, "cuda": False, "vram": {"available": False}}
    s = JobScheduler(probe=probe)
    for i in range(2):
        s.submit(f"轻量图片 {i + 1}", "image",
                 {"target": str(target), "out": str(tmp / f"out_{i}.jpg")}, JobOptions())
    check("两个真实图片任务依次完成",
          _wait(app, lambda: all(j.status == "已完成" for j in s.jobs), 8.0),
          [j.status for j in s.jobs])
    check("真实输出存在", all((tmp / f"out_{i}.jpg").exists() for i in range(2)))
    s.shutdown()


def test_gpu_real() -> None:
    print("\n[7] 真机 CUDA 校准")
    info = resources.gpu_info()
    if not info.get("available"):
        skip("GPU 实际峰值校准", "本机无 NVIDIA GPU；脚本保留真机 CUDA 校准分支，可在 GPU 机器复跑")
        return
    try:
        from app.core import gpu
        providers = gpu.probe().get("ort_providers") or []
    except Exception as exc:
        skip("GPU 实际峰值校准", f"ONNX Runtime 探测失败：{exc}")
        return
    if "CUDAExecutionProvider" not in providers:
        skip("GPU 实际峰值校准", "有 NVIDIA 显卡但 onnxruntime 未提供 CUDAExecutionProvider")
        return
    target = Path(ROOT) / "Cache" / "demo" / "target_group.jpg"
    source = Path(ROOT) / "Cache" / "demo" / "source_face.jpg"
    if not target.exists() or not source.exists():
        skip("GPU 实际峰值校准", "缺少 Cache/demo 校准素材")
        return
    from app.core.media import imread_unicode
    from app.core.swap import SwapEngine
    mon = resources.VramMonitor(interval=0.5, reserve_mb=512).start()
    try:
        base = mon.sample_once()
        baseline = float(base.get("used_mb") or 0)
        e = SwapEngine()
        if not e.ensure_loaded():
            check("CUDA 引擎加载", False, e.status.detail or e.status.reason)
            return
        face = e.prepare_source(str(source))
        img = imread_unicode(str(target))
        if face is None or img is None:
            check("CUDA 校准素材可读", False, "来源或目标图不可读")
            return
        e.swap_image(img, face, restore=True)
        time.sleep(2.0)
        st = mon.status()
        peak = float(st.get("peak_used_mb") or 0)
        delta = max(0.0, peak - baseline)
        default = resources.vram_need_mb("image", restore=True)
        err = abs(delta - default) / max(delta, 1.0)
        check("CUDA 会话实际显存峰值可读", delta > 0, f"baseline={baseline:.0f} peak={peak:.0f} delta={delta:.0f} MB")
        check(f"默认阈值 {default:.0f}MB 与实测误差<15%", err < 0.15,
              f"实测 {delta:.0f}MB，误差 {err:.1%}，建议阈值 {delta:.0f}MB")
        cal = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "gpu": info.get("name"),
               "baseline_mb": baseline, "peak_mb": peak, "delta_mb": delta,
               "default_mb": default, "recommended_mb": delta,
               "error": round(err, 4)}
        path = Path(ROOT) / "Cache" / "vram_test" / "calibration.json"
        path.write_text(__import__("json").dumps(cal, ensure_ascii=False, indent=2), "utf-8")
        check("真机校准结果已落盘", path.exists(), str(path))
    finally:
        mon.stop()


def main() -> int:
    print("问题 8：显存准入 + 严格单任务调度自测")
    print("-" * 64)
    app = QCoreApplication.instance() or QCoreApplication([])
    tmp = Path(ROOT) / "Cache" / "vram_test"
    tmp.mkdir(parents=True, exist_ok=True)
    test_parser()
    test_check_vram()
    test_monitor(tmp)
    test_scheduler(app)
    test_resource_block(app, tmp)
    test_real_image_jobs(app, tmp)
    test_gpu_real()
    bad = [r for r in _results if not r[1]]
    print("-" * 64)
    print(f"结果：{len(_results) - len(bad)}/{len(_results)} 通过，"
          f"{len(_skipped)} 项跳过")
    for name, ok, detail in bad:
        print(f"  FAIL {name} · {detail}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
