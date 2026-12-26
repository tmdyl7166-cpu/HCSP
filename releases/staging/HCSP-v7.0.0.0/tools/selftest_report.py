"""报告自动诊断 / 对比图 / 缓存清理自测。"""
from __future__ import annotations

import glob
import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.ai import assistant  # noqa: E402
from app.core import cache  # noqa: E402
from app.core.paths import CACHE_DIR  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
TARGET = os.path.join(ROOT, "assets", "demo", "target_group.jpg")
OUT = os.path.join(ROOT, "Cache", "report_test")

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def main() -> int:
    print("报告与缓存自测")
    print("-" * 56)

    os.makedirs(OUT, exist_ok=True)
    res = assistant.run_image(SOURCE, TARGET, "把所有人换成来源脸，要求自然、清晰",
                              OUT, use_ai=False)
    report = res["report"]
    with open(report, "r", encoding="utf-8") as f:
        md = f.read()
    check("报告含自动诊断", "## 自动诊断" in md)
    check("报告含诊断建议", "下一步：" in md)
    check("报告含前后对比", "## 前后对比" in md and "![来源 / 处理前 / 处理后]" in md)
    compare = glob.glob(os.path.join(OUT, "compare_*.jpg"))
    check("对比图已生成", bool(compare) and os.path.getsize(compare[-1]) > 10000,
          compare[-1] if compare else "")
    with open(os.path.join(OUT, os.path.basename(report).replace(".md", ".json")),
              "r", encoding="utf-8") as f:
        data = json.load(f)
    check("JSON 记录诊断", bool(data.get("自动诊断", {}).get("causes")))
    check("JSON 记录对比图", bool(data.get("产出", {}).get("compare")))
    check("报告附指标说明", "## 指标怎么看" in md and "改动覆盖比例" in md)

    # 视频：样本记录帧号，对比图必须用同一帧，临时帧不落在输出根目录
    out_v = os.path.join(ROOT, "Cache", "report_test_video")
    video = os.path.join(ROOT, "Cache", "demo", "target_video.mp4")
    res_v = assistant.run_video(SOURCE, video, "把画面里的人换成来源脸", out_v,
                                use_ai=False, max_frames=6, segment_frames=3,
                                force_restore=False)
    stamp = os.path.basename(res_v["resume"])[7:-5]
    with open(res_v["resume"], "r", encoding="utf-8") as f:
        st = json.load(f)
    check("视频样本记录帧号", bool(st.get("samples")) and
          all(isinstance(s, dict) and "frame" in s for s in st["samples"]),
          st.get("samples"))
    check("视频对比图生成", os.path.exists(res_v["report"].replace(".md", ".json")) and
          bool(glob.glob(os.path.join(out_v, "compare_*.jpg"))))
    check("临时对比帧收进 artifacts",
          bool(glob.glob(os.path.join(out_v, f"artifacts_{stamp}", "compare_before.jpg"))),
          glob.glob(os.path.join(out_v, f"artifacts_{stamp}", "compare_*.jpg")))
    check("输出根目录没有临时 before/after",
          not glob.glob(os.path.join(out_v, "before_*.jpg")) and
          not glob.glob(os.path.join(out_v, "after_*.jpg")))

    # 缓存：造一个 40 天前的临时文件，应被清掉；demo 目录必须保留
    tmp_dir = os.path.join(str(CACHE_DIR), "tmp_cache_test")
    os.makedirs(tmp_dir, exist_ok=True)
    old = os.path.join(tmp_dir, "old.bin")
    with open(old, "wb") as f:
        f.write(b"x" * 1024)
    stamp = time.time() - 40 * 86400
    os.utime(old, (stamp, stamp))
    fresh = os.path.join(tmp_dir, "fresh.bin")
    with open(fresh, "wb") as f:
        f.write(b"y" * 1024)
    res2 = cache.clean(days=30)
    check("过期临时文件被清理", not os.path.exists(old), res2)
    check("新文件保留", os.path.exists(fresh))
    check("示例素材目录受保护", os.path.exists(os.path.join(str(CACHE_DIR), "demo")))
    check("清理统计可读", res2["removed_files"] >= 1, res2)

    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
