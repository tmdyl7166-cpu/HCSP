"""硬件画像与 AI 推荐自测：纯函数分档 + 当前电脑实机探测。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)

from app.core import gpu, hardware  # noqa: E402

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def fake(tier: str, ram: float = 10.0, cores: int = 6) -> hardware.HardwareProfile:
    return hardware.HardwareProfile(
        ram_gb=ram, cpu_cores=cores, cpu_name="test-cpu", gpu_name="test-gpu",
        vram_gb=0.0, cuda=False, os_name="test", tier=tier)


def main() -> int:
    print("硬件画像与 AI 推荐自测")
    print("-" * 56)

    cases = [
        ("4 GB / 2 核", 4, 2, 0, False, "low"),
        ("8 GB / 4 核", 8, 4, 0, False, "low"),
        ("10 GB / 6 核 无独显", 10, 6, 0, False, "low"),
        ("16 GB / 8 核", 16, 8, 0, False, "high"),
        ("16 GB / 6 核 + 6 GB 独显", 16, 6, 6, True, "high"),
        ("12 GB / 6 核 + 8 GB 独显", 12, 6, 8, True, "high"),
        ("12 GB / 6 核 + 4 GB 独显", 12, 6, 4, True, "low"),
        ("无法读取", 0, 0, 0, False, "unknown"),
    ]
    for name, ram, cores, vram, cuda, want in cases:
        got = hardware.classify(ram, cores, vram, cuda)
        check(f"分档：{name}", got == want, got)

    real = hardware.detect()
    check("实机能读到内存", real.ram_gb > 0, real.ram_gb)
    check("实机能读到 CPU 核数", real.cpu_cores > 0, real.cpu_cores)
    check("实机档位有效", real.tier in ("high", "low", "unknown"), real.tier)
    check("实机摘要可读", "内存" in real.summary and "CPU" in real.summary, real.summary)
    ort = gpu.probe()
    check("ONNX Runtime 在干净进程可用（已预加载 Qt 运行库）",
          bool(ort.get("ort_ok")), ort.get("ort_error") or ort.get("device"))

    old_detect = hardware.detect
    try:
        hardware.detect = lambda: fake("low")
        no_key = hardware.recommendation(False)
        check("轻量配置无密钥时回退本机",
              no_key.provider == "local" and no_key.preferred == "cloud"
              and no_key.needs_cloud_key, f"{no_key.provider}/{no_key.needs_cloud_key}")
        with_key = hardware.recommendation(True)
        check("轻量配置有密钥时走云端",
              with_key.provider == "cloud" and not with_key.needs_cloud_key,
              with_key.provider)

        hardware.detect = lambda: fake("high", ram=32, cores=12)
        high = hardware.recommendation(True)
        check("高配即使有密钥也保持本机",
              high.provider == "local" and high.preferred == "local",
              high.provider)
        check("高配推荐文案说明素材不出电脑", "不出电脑" in high.detail, high.detail[:60])

        hardware.detect = lambda: fake("low")
        low = hardware.recommendation(True)
        check("推荐文案说明换脸仍在本机", "换脸" in low.detail and "本机" in low.detail,
              low.detail[:80])
    finally:
        hardware.detect = old_detect

    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
