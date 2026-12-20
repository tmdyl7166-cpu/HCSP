"""引擎插件与 AI 调度自检：打印插件清单、跑一次真实换脸并输出报告。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.ai import assistant, llama_cpp_client, planner  # noqa: E402
from app.engines import registry  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "Cache", "ai_run")


def main() -> int:
    print("=== 引擎插件清单 ===")
    for d in registry.describe_all():
        flag = "就绪" if d["available"] else f"不可用：{d['reason']}"
        print(f"{d['id']:16s} {d['name']:6s} {flag:20s} {d['desc']}")

    ok, msg = llama_cpp_client.available()
    print(f"\n基础分析 AI（llama.cpp）：{msg}")
    if ok:
        t0 = time.time()
        print("预热模型……", end="", flush=True)
        sec = llama_cpp_client.warmup()
        print(f" {sec}s（总 {time.time() - t0:.1f}s）")

    src = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
    tgt = os.path.join(ROOT, "assets", "demo", "target_group.jpg")
    print("\n=== 图片全链路（AI 规划）===")
    t0 = time.time()
    res = assistant.run_image(src, tgt, "自然真实地换到所有人脸上，别太假",
                              OUT, progress=lambda p, m: print(f"  {p:3d}% {m}"))
    print(f"\n输出：{res['output']}")
    print(f"报告：{res['report']}")
    print(f"质量：{res['quality']}")
    print(f"次数：{res['attempts']}，耗时：{res['seconds']}s（总 {time.time() - t0:.1f}s）")
    print("\n--- 计划 ---")
    print(res["plan"])
    # 汇总行
    q = res.get("quality", {}) or {}
    verdict = q.get("verdict", "未知")
    sim = q.get("identity_best", q.get("identity", "—"))
    print(f"\n=== selftest_ai 汇总：1 项任务，质量结论={verdict}，身份相似度={sim} ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
