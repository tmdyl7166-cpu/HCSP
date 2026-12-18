"""备用修复路径与插件健康卡自测。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.engines import registry  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(ROOT, "assets", "demo", "target_group.jpg")

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def main() -> int:
    print("备用引擎 / 健康卡自测")
    print("-" * 56)

    cards = registry.health_report()
    expected = {"detect_faces", "embed_identity", "swap_faces", "restore_faces",
                "blend_fusion", "replace_background", "track_faces", "evaluate_quality"}
    ids = {c["id"] for c in cards}
    check("健康卡覆盖全部内置插件", expected <= ids and len(cards) == len(registry.all_engines()),
          f"{len(cards)} 个：{sorted(ids)}")
    check("每个插件都有版本或来源", all(c["version"] or c["license"] for c in cards),
          [c["id"] for c in cards if not (c["version"] or c["license"])])
    restore_card = next(c for c in cards if c["id"] == "restore_faces")
    check("修复插件声明了降级路径", bool(restore_card["fallback"]), restore_card["fallback"])
    check("健康卡带许可信息", all(bool(c["license"]) for c in cards))

    img = cv2.imdecode(np.fromfile(TARGET, dtype=np.uint8), cv2.IMREAD_COLOR)
    eng = registry.engine()
    if not eng.ensure_loaded():
        check("引擎加载", False, eng.status.detail)
        return 1

    # 人为让 GFPGAN 单脸修复崩溃，验证会降级而不是整条任务失败
    original = eng._restore_one

    def boom(*_a, **_k):
        raise RuntimeError("模拟 GFPGAN 推理崩溃")

    eng._restore_one = boom
    try:
        res = registry.get("restore_faces").run(image=img, strength=1.0)
    finally:
        eng._restore_one = original

    check("降级后仍返回画面", res.get("image") is not None and res["image"].shape == img.shape,
          res["image"].shape if res.get("image") is not None else None)
    check("降级数量与检测人脸一致", res.get("fallback") == res.get("faces") and res.get("faces", 0) > 0,
          f"fallback={res.get('fallback')} faces={res.get('faces')}")
    check("结果里明确标注降级", "USM" in (res.get("note") or ""), res.get("note"))
    check("降级画面确实被锐化", float(np.abs(res["image"].astype(np.int16)
                                       - img.astype(np.int16)).mean()) > 0.0,
          "ok")

    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
