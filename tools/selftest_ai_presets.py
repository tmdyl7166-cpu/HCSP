"""本机模型预设自测：官方 tag、档位、硬件/磁盘判定与推荐，不触发真实下载。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.core import ai_presets, hardware  # noqa: E402

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def profile(ram: float, cores: int = 8, tier: str = "") -> hardware.HardwareProfile:
    return hardware.HardwareProfile(
        ram_gb=ram, cpu_cores=cores, cpu_name="test", gpu_name="test",
        vram_gb=0.0, cuda=False, os_name="Windows-10", tier=tier or
        hardware.classify(ram, cores, 0.0, False))


def main() -> int:
    print("本机模型预设自测")
    print("-" * 56)

    names = [p.name for p in ai_presets.PRESETS]
    check("预设正好 7 个", len(ai_presets.PRESETS) == 7, len(ai_presets.PRESETS))
    check("预设顺序与需求一致", names == [
        "Qwen3.5 2B", "Qwen3.5 4B", "Qwen3-VL 8B", "Molmo3 8B",
        "Qwen3.5 9B", "Qwen3.5 27B", "Gemma 4 31B"], names)
    tags = [p.tag for p in ai_presets.PRESETS]
    check("模型 tag 与官方库一致", tags == [
        "qwen3.5:2b", "qwen3.5:4b", "qwen3-vl:8b", "molmo3:8b",
        "qwen3.5:9b", "qwen3.5:27b", "gemma4:31b"], tags)
    check("档位标签完整", [p.tier for p in ai_presets.PRESETS] == [
        "低配", "中低配", "基础款", "基础款", "基础款", "高配", "高配"],
        [p.tier for p in ai_presets.PRESETS])
    check("体积区间取自官方页面",
          ai_presets.get("qwen35_2b").size_text == "2.7–3.1 GB"
          and ai_presets.get("qwen35_27b").size_text == "17.0–20.0 GB"
          and ai_presets.get("gemma4_31b").size_text == "19.0–20.0 GB",
          f"{ai_presets.get('qwen35_2b').size_text} / "
          f"{ai_presets.get('qwen35_27b').size_text}")
    check("磁盘预检含 25% 余量",
          ai_presets.get("qwen35_2b").required_free_gb == 3.9
          and ai_presets.get("qwen35_27b").required_free_gb == 25.0,
          ai_presets.get("qwen35_2b").required_free_gb)

    check("已安装：同名命中", ai_presets.installed("qwen3.5:2b", ["qwen3.5:2b"]))
    check("已安装：量化后缀命中",
          ai_presets.installed("qwen3.5:2b", ["qwen3.5:2b-q4_K_M"]))
    check("已安装：不同模型不误判",
          not ai_presets.installed("qwen3.5:2b", ["qwen3.5:9b", "qwen2.5:3b"]))

    low = profile(10, 6, "low")
    p2 = ai_presets.get("qwen35_2b")
    p4 = ai_presets.get("qwen35_4b")
    p9 = ai_presets.get("qwen35_9b")
    p27 = ai_presets.get("qwen35_27b")
    pmolmo = ai_presets.get("molmo3_8b")

    a = ai_presets.assess(p2, low, free_gb=72)
    check("低配 10GB 可安装 2B", a.installable and a.usable and a.level == "warn",
          f"{a.title}/{a.level}")
    a = ai_presets.assess(p4, low, free_gb=72)
    check("低配 10GB 不推荐安装 4B", not a.installable and not a.usable,
          a.title)
    a = ai_presets.assess(p9, low, free_gb=72, is_installed=True)
    check("已安装的 9B 在低内存下仍可选用",
          not a.installable and a.usable and a.level == "warn", a.title)
    a = ai_presets.assess(p2, low, free_gb=1)
    check("磁盘不足时拒绝安装", not a.installable and a.title == "磁盘空间不足",
          a.detail[:60])
    a = ai_presets.assess(p27, profile(32, 12, "high"), free_gb=100)
    check("32GB 高配可安装 27B", a.installable and a.level == "warn", a.title)
    a = ai_presets.assess(p27, profile(32, 12, "high"), free_gb=20)
    check("27B 磁盘不足时拒绝安装", not a.installable, a.title)
    a = ai_presets.assess(pmolmo, profile(16, 8, "high"), free_gb=100)
    check("Molmo3 在 Windows 上不可安装", not a.installable and a.title == "当前系统不支持",
          a.detail[:50])
    a = ai_presets.assess(pmolmo, profile(16, 8, "high"), free_gb=100, os_name="macos")
    check("Molmo3 在 Mac 上允许安装", a.installable, a.title)

    check("推荐：10GB → 2B", ai_presets.recommend(low).name == "Qwen3.5 2B",
          ai_presets.recommend(low).name)
    check("推荐：12GB → 4B",
          ai_presets.recommend(profile(12, 6, "low")).name == "Qwen3.5 4B",
          ai_presets.recommend(profile(12, 6, "low")).name)
    check("推荐：16GB → 9B",
          ai_presets.recommend(profile(16, 8, "high")).name == "Qwen3.5 9B",
          ai_presets.recommend(profile(16, 8, "high")).name)
    check("推荐：32GB → 27B",
          ai_presets.recommend(profile(32, 12, "high")).name == "Qwen3.5 27B",
          ai_presets.recommend(profile(32, 12, "high")).name)
    check("模型盘剩余空间可读", ai_presets.free_disk_gb() > 0,
          f"{ai_presets.free_disk_gb()} GB")

    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
