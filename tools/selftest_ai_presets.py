"""基础分析 AI 预设自测（v6.0.0）：llama.cpp + Qwen3-VL-2B，不触发真实下载。"""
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
    print("基础分析 AI 预设自测（v6.0.0）")
    print("-" * 56)

    names = [p.name for p in ai_presets.PRESETS]
    tags = [p.tag for p in ai_presets.PRESETS]
    check("预设只有一个（Qwen3-VL-2B）", len(ai_presets.PRESETS) == 1 and names == ["Qwen3-VL-2B"],
          names)
    check("模型 tag 为 qwen3-vl-2b", tags == ["qwen3-vl-2b"], tags)
    check("启动器 name 不暴露底层文件名",
          ai_presets.PRESETS[0].config_label.endswith("基础分析 AI（Qwen3-VL-2B · llama.cpp）")
          or "基础分析 AI" in ai_presets.PRESETS[0].config_label,
          ai_presets.PRESETS[0].config_label)
    check("体积区间与磁盘余量",
          ai_presets.PRESETS[0].size_text == "1.1–1.2 GB"
          and ai_presets.PRESETS[0].required_free_gb == round(1.2 * 1.25, 1),
          f"{ai_presets.PRESETS[0].size_text} / {ai_presets.PRESETS[0].required_free_gb}")

    check("已安装：同名命中", ai_presets.installed("qwen3-vl-2b", ["qwen3-vl-2b"]))
    check("已安装：量化后缀命中", ai_presets.installed("qwen3-vl-2b", ["qwen3-vl-2b-q4_K_M"]))
    check("已安装：不同模型不误判",
          not ai_presets.installed("qwen3-vl-2b", ["qwen3.5:2b", "qwen2.5:3b"]))

    p = ai_presets.PRESETS[0]
    low = profile(10, 6, "low")
    a = ai_presets.assess(p, low, free_gb=72)
    check("低配 10GB 可安装（提示偏慢）", a.installable and a.usable and a.level == "warn",
          f"{a.title}/{a.level}")
    a = ai_presets.assess(p, profile(16, 8, "high"), free_gb=72)
    check("16GB 高配适配", a.installable and a.level == "ok", a.title)
    a = ai_presets.assess(p, low, free_gb=1)
    check("磁盘不足时拒绝安装", not a.installable and a.title == "磁盘空间不足", a.title)
    a = ai_presets.assess(p, profile(4, 4, "low"), free_gb=72)
    check("内存不足时拒绝安装", not a.installable and a.title == "内存不足", a.title)
    a = ai_presets.assess(p, low, free_gb=72, is_installed=True)
    check("已安装时低配仍可使用", a.usable, a.title)
    check("推荐返回 Qwen3-VL-2B", ai_presets.recommend(low).name == "Qwen3-VL-2B")
    check("模型盘剩余空间可读", ai_presets.free_disk_gb() > 0,
          f"{ai_presets.free_disk_gb()} GB")
    check("模型目录在 Models/llama",
          ai_presets.models_dir().name == "llama"
          and ai_presets.model_file().name.endswith(".gguf"), str(ai_presets.models_dir()))

    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
