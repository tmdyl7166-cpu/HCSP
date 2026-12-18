"""身份多因子证据单测：低余弦不再单独判失败，只有高质量低分才允许返工。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.identity import _ARCFACE_112, assess_identity, face_pose  # noqa: E402

OUT = ROOT / "Cache" / "m1_regression" / "identity_multifactor.json"
RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))


def main() -> int:
    box = [0.0, 0.0, 112.0, 112.0]
    lm = _ARCFACE_112.copy()
    yaw, pitch, roll, pose = face_pose(box, lm)
    check("正脸姿态质量损失 <0.05", pose < 0.05, f"yaw={yaw:.3f} pose={pose:.3f} roll={roll:.1f}")

    ok = assess_identity(0.80, box, lm, threshold=0.45, occlusion=0.0, face_size=112)
    check("高余弦 -> ok", ok.verdict == "ok" and not ok.strong, ok.as_dict())

    strong = assess_identity(0.20, box, lm, threshold=0.45, occlusion=0.0, face_size=112)
    check("高质量 + 低余弦 -> 强证据返工", strong.verdict == "suspect_loss" and strong.strong, strong.as_dict())

    occluded = assess_identity(0.20, box, lm, threshold=0.45, occlusion=0.65, face_size=112)
    check("低余弦 + 高遮挡 -> 只疑似不返工", occluded.verdict == "suspect_loss" and not occluded.strong, occluded.as_dict())

    side_lm = lm.copy()
    side_lm[2][0] += 16.0  # 鼻尖大幅偏移，模拟侧脸
    side = assess_identity(0.20, box, side_lm, threshold=0.45, occlusion=0.0, face_size=112)
    check("低余弦 + 侧脸 -> 只疑似不返工", side.verdict == "suspect_loss" and not side.strong, side.as_dict())

    small = assess_identity(0.20, [0.0, 0.0, 32.0, 32.0], lm * (32.0 / 112.0), threshold=0.45, face_size=32)
    check("低余弦 + 小脸 -> 只疑似不返工", small.verdict == "suspect_loss" and not small.strong, small.as_dict())

    close = assess_identity(0.44, box, lm, threshold=0.45, occlusion=0.0, face_size=112)
    check("略低于阈值 0.01 -> 不触发返工", close.verdict == "suspect_loss" and not close.strong, close.as_dict())

    payload = {"status": "PASS" if all(x["ok"] for x in RESULTS) else "FAIL", "checks": RESULTS}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
    print(f"\n结果：{sum(1 for x in RESULTS if x['ok'])}/{len(RESULTS)} 通过；输出 {OUT}")
    return 0 if payload["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
