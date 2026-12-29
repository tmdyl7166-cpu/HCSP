"""P5 真实验收：bytetrack 关联给出稳定 ``track_id``（真实合影遮挡 → 重现 → 翻转）。

    python tools/verification/p4_bytetrack_check.py

判定口径（与 P4 审计 4.2 的实测序列一致）：
- 真实检测器 + 真实合影：同一张脸在“消失 2 帧 → 重现”后必须保持同一 ``track_id``；
- 关闭开关（``bytetrack_enabled=False``）必须复现审计里的 ID 重排（这是对照，不是缺陷）；
- 关联不可用 / 关联抛错必须回到 enumerate 下标，且检测结果（框/关键点）逐项一致；
- ``MultiFaceSmoother`` 的键不得因 ID 重排而膨胀（同一人应复用同一平滑器）；
- 视频链 / 实时链使用的是同一个 ``TrackedDetector``，本脚本在真实帧上直接驱动该对象。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.core.faces import TrackedDetector                          # noqa: E402
from app.core.media import imread_unicode                          # noqa: E402
from app.core.settings import DEFAULTS, settings                   # noqa: E402
from app.core.temporal_smoothing import MultiFaceSmoother          # noqa: E402
from app.core.tools.adapters import bytetrack as bt                # noqa: E402
from app.core.tools.tool_manifest import get as get_tool           # noqa: E402
from app.engines.registry import engine                            # noqa: E402

OUT = ROOT / "reports" / "p4_bytetrack"
ASSETS = ROOT / "assets" / "demo"
IMAGE = ASSETS / "target_group.jpg"
checks: list[dict] = []
MATCH_X = 60.0        # 同一张脸的横向容差（序列无运动，只做遮挡/翻转）
OCCLUDE_FROM = 2      # F3/F4（0 基）右半遮挡
OCCLUDE_TO = 4        # F5 起恢复
eng = engine()


def show(name: str, ok: bool, detail: str) -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + "：" + detail)


def label(img: np.ndarray, text: str) -> np.ndarray:
    out = img.copy()
    band = max(24, img.shape[0] // 22)
    cv2.rectangle(out, (0, 0), (img.shape[1], band), (20, 20, 20), -1)
    cv2.putText(out, text, (8, int(band * 0.72)), cv2.FONT_HERSHEY_SIMPLEX,
                max(0.5, band / 48.0), (255, 255, 255), 1, cv2.LINE_AA)
    return out


def draw_ids(img: np.ndarray, faces, title: str) -> np.ndarray:
    out = label(img.copy(), title)
    for f in faces:
        x, y, w, h = [int(round(v)) for v in f.box[:4]]
        cv2.rectangle(out, (x, y), (x + w, y + h), (0, 200, 255), 2)
        cv2.putText(out, f"id={f.track_id}", (x + 2, max(14, y - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2, cv2.LINE_AA)
    return out


def build_sequence(img: np.ndarray) -> list[tuple[str, np.ndarray]]:
    """F1/F2 原图 → F3/F4 右半遮挡 → F5/F6 恢复 → F7/F8 水平翻转。"""
    h, w = img.shape[:2]
    occluded = img.copy()
    half = w // 2
    occluded[:, half:] = cv2.GaussianBlur(occluded[:, half:], (0, 0), 28)
    occluded[:, half:] = (occluded[:, half:] * 0.55).astype(np.uint8)
    flipped = cv2.flip(img, 1)
    seq = [("F1 base", img), ("F2 base", img),
           ("F3 occluded", occluded), ("F4 occluded", occluded),
           ("F5 restored", img), ("F6 restored", img),
           ("F7 flipped", flipped), ("F8 flipped", flipped)]
    return seq


def run(enabled: bool, seq, key_every: int = 1) -> dict:
    settings.set("bytetrack_enabled", enabled)
    det = TrackedDetector(lambda f: eng.detect(f), key_every=key_every)
    rows = []
    for idx, (name, img) in enumerate(seq):
        t0 = time.perf_counter()
        faces = det.detect(img)
        ms = (time.perf_counter() - t0) * 1000
        rows.append({"frame": idx + 1, "name": name, "ms": round(ms, 1),
                     "ids": sorted(int(f.track_id) for f in faces),
                     "faces": [{"x": round(float(f.box[0] + f.box[2] / 2), 1),
                                "y": round(float(f.box[1] + f.box[3] / 2), 1),
                                "id": int(f.track_id),
                                "score": round(float(f.score), 3)} for f in faces]})
    return {"rows": rows, "stats": dict(det.stats), "detector": det}


def match_faces(rows: list[dict]) -> list[dict]:
    """按横向位置把各帧人脸串成“同一个位置的人”，记录其 id 序列。"""
    tracks: list[dict] = []
    for row in rows:
        for f in row["faces"]:
            hit = None
            for t in tracks:
                if abs(t["x_ref"] - f["x"]) <= MATCH_X and row["frame"] not in t["ids"]:
                    hit = t
                    break
            if hit is None:
                hit = {"x_ref": f["x"], "ids": {}, "frames": []}
                tracks.append(hit)
            hit["ids"][row["frame"]] = f["id"]
            hit["frames"].append(row["frame"])
    for t in tracks:
        seq_ids = [t["ids"][fr] for fr in sorted(t["ids"])]
        churn = sum(1 for a, b in zip(seq_ids, seq_ids[1:]) if a != b)
        t["seq"] = seq_ids
        t["churn"] = churn
    return tracks


def smoother_keys(rows: list[dict]) -> int:
    sm = MultiFaceSmoother()
    for row in rows:
        for f in row["faces"]:
            box = (f["x"] - 24, f["y"] - 30, 48.0, 60.0)
            lm = np.array([[f["x"], f["y"]], [f["x"] + 20, f["y"]],
                           [f["x"] + 10, f["y"] + 12], [f["x"], f["y"] + 24],
                           [f["x"] + 20, f["y"] + 24]], np.float32)
            sm.update(int(f["id"]), box, lm, float(f["score"]))
    return len(sm._smoothers)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    orig_setting = settings.get("bytetrack_enabled")

    spec = get_tool("bytetrack")
    show("spec 注册与资产",
         spec is not None and spec.files == () and not spec.unlock_setting,
         f"batch={getattr(spec, 'batch', '?')} files={len(getattr(spec, 'files', ()))} "
         f"auto_install={getattr(spec, 'auto_install', '?')} license={getattr(spec, 'license_id', '')}")
    show("设备可用性", bt.available(), f"available={bt.available()}")
    ok, msg = bt.selftest()
    show("适配器自检（含遮挡重现/超 buffer 换号）", ok, msg)
    show("出厂默认值存在", "bytetrack_enabled" in DEFAULTS,
         f"bytetrack_enabled={DEFAULTS['bytetrack_enabled']}")

    img = imread_unicode(str(IMAGE))
    if img is None:
        show("真实素材", False, f"无法读取 {IMAGE}")
        return 1
    show("真实素材", True, f"{IMAGE.name} {img.shape[1]}x{img.shape[0]}")

    seq = build_sequence(img)
    base_faces = eng.detect(img)
    show("真实检测器输出", len(base_faces) >= 4,
         f"{type(eng.detector).__name__} 检出 {len(base_faces)} 张脸")
    occ_faces = eng.detect(seq[2][1])
    show("遮挡帧仍保留左侧人脸", 1 <= len(occ_faces) < len(base_faces),
         f"遮挡后 {len(occ_faces)} 张（原 {len(base_faces)} 张）")

    off = run(False, seq)
    on = run(True, seq)

    t_off, t_on = match_faces(off["rows"]), match_faces(on["rows"])
    occ_off = [t for t in t_off if OCCLUDE_FROM + 1 not in t["ids"]]
    churn_off = sum(t["churn"] for t in t_off)
    churn_on = sum(t["churn"] for t in t_on)
    show("关闭开关复现 ID 重排（对照组）", churn_off >= 2,
         f"关闭时 ID 变化次数 {churn_off}（位置 {[round(t['x_ref']) for t in occ_off]} 消失后重现）")
    show("开启后遮挡→重现保持同 ID", churn_on == 0,
         f"开启时 F1–F8 全部 ID 变化次数 {churn_on}；各位置 id 序列 "
         f"{[(round(t['x_ref']), t['seq']) for t in t_on]}")
    mid = [t for t in t_on if OCCLUDE_FROM + 1 not in t["ids"]]
    show("遮挡期间消失的人脸重现后回到原号", bool(mid) and all(t["churn"] == 0 for t in mid),
         f"消失过的人脸 {len(mid)} 张，churn={[t['churn'] for t in mid]}")

    dup = [r["frame"] for r in on["rows"] if len(set(r["ids"])) != len(r["ids"])]
    show("开启后同一帧不出现重复 ID", not dup, f"重复帧：{dup or '无'}")

    keys_off, keys_on = smoother_keys(off["rows"]), smoother_keys(on["rows"])
    show("平滑器键不因 ID 重排膨胀", keys_on <= max(len(base_faces), keys_off) and keys_on <= 5,
         f"关闭 {keys_off} 键 / 开启 {keys_on} 键（每帧人脸数 ≤{len(base_faces)}）")

    # 关联不可用 → enumerate 下标
    settings.set("bytetrack_enabled", True)
    det_a = TrackedDetector(lambda f: eng.detect(f), key_every=1)
    with mock.patch.object(bt, "available", return_value=False):
        fa = det_a.detect(img)
    show("关联不可用时回退 enumerate",
         [int(f.track_id) for f in fa] == list(range(len(fa))) and len(fa) == len(base_faces),
         f"ids={[int(f.track_id) for f in fa]} 人脸 {len(fa)}")

    det_b = TrackedDetector(lambda f: eng.detect(f), key_every=1)
    with mock.patch.object(bt.ByteTracker, "update", side_effect=RuntimeError("injected")):
        fb = det_b.detect(img)
    same_boxes = (len(fb) == len(fa) and all(
        abs(float(x.box[0]) - float(y.box[0])) < 1e-6 and abs(float(x.box[1]) - float(y.box[1])) < 1e-6
        for x, y in zip(fa, fb)))
    show("关联抛错回退且检测结果不变", same_boxes and int(det_b.stats["bt_fallback"]) >= 1,
         f"人脸 {len(fb)}/{len(fa)}，框一致={same_boxes}，bt_fallback={int(det_b.stats['bt_fallback'])}")

    # 生产节流路径（key_every=0）：只验证接入不破坏既有检测/跟踪
    prod = run(True, seq, key_every=0)
    show("生产节流路径可用（key_every=0）",
         prod["stats"]["full_detections"] >= 2 and prod["stats"]["bt_frames"] >= 2,
         f"全图检测 {prod['stats']['full_detections']} 帧 / 关联 {prod['stats']['bt_frames']} 帧 / "
         f"bt 累计 {round(float(prod['stats']['bt_ms']), 1)} ms / 跟踪帧 {prod['stats']['tracked_frames']}")

    show("关联耗时开销", float(on["stats"]["bt_ms"]) / max(1, int(on["stats"]["bt_frames"])) < 5.0,
         f"平均 {round(float(on['stats']['bt_ms']) / max(1, int(on['stats']['bt_frames'])), 2)} ms/帧")

    # 接线事实：视频链用默认（稳定 ID）；实时链路由状态机编号，显式 stable_ids=False
    import inspect

    from app.ai import assistant as assistant_mod
    from app.core import realtime as realtime_mod

    video_src = inspect.getsource(assistant_mod._process_segments)
    show("视频链使用默认稳定 ID", "TrackedDetector(" in video_src and "stable_ids=False" not in video_src,
         "assistant._process_segments → TrackedDetector(默认 stable_ids=None)")
    show("实时链路跳过重复关联", "stable_ids=False" in inspect.getsource(realtime_mod),
         f"realtime.py 中 stable_ids=False 出现 {inspect.getsource(realtime_mod).count('stable_ids=False')} 处")

    # 视觉证据：F1/F3/F5 的 off vs on ID 标注（原帧 / 下标 ID / ByteTrack ID）
    def _draw(row) -> np.ndarray:
        img_c = seq[row["frame"] - 1][1].copy()
        for f in row["faces"]:
            x, y = int(f["x"] - 24), int(f["y"] - 30)
            cv2.rectangle(img_c, (x, y), (x + 48, y + 60), (0, 200, 255), 2)
            txt = f"id={f['id']}"
            (tw, th), _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2)
            ty = max(0, y - th - 8)
            cv2.rectangle(img_c, (x, ty), (x + tw + 8, y - 1), (20, 20, 20), -1)
            cv2.putText(img_c, txt, (x + 4, y - 5), cv2.FONT_HERSHEY_SIMPLEX,
                        0.7, (0, 255, 0), 2, cv2.LINE_AA)
        return img_c

    triple = []
    for idx in (0, 2, 4):
        triple.append(np.hstack([label(seq[idx][1], f"{seq[idx][0]}"),
                                 label(_draw(off["rows"][idx]), "off: index id"),
                                 label(_draw(on["rows"][idx]), "on: ByteTrack id")]))
    grid = np.vstack([triple[0], triple[1], triple[2]])
    cv2.imwrite(str(OUT / "compare_ids_off_on.jpg"), grid)
    cv2.imwrite(str(OUT / "frame3_occluded_off.jpg"), _draw(off["rows"][2]))
    cv2.imwrite(str(OUT / "frame3_occluded_on.jpg"), _draw(on["rows"][2]))

    settings.set("bytetrack_enabled", orig_setting)
    report = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "image": str(IMAGE),
        "detector": type(eng.detector).__name__,
        "faces_per_frame": [len(r["faces"]) for r in off["rows"]],
        "off": {"rows": off["rows"], "churn": churn_off,
                "smoother_keys": keys_off, "stats": off["stats"]},
        "on": {"rows": on["rows"], "churn": churn_on,
               "smoother_keys": keys_on, "stats": on["stats"]},
        "tracks_on": [{"x": round(t["x_ref"], 1), "seq": t["seq"], "churn": t["churn"]}
                      for t in t_on],
        "prod": {"rows": prod["rows"], "stats": prod["stats"]},
        "checks": checks,
        "passed": sum(1 for c in checks if c["ok"]), "total": len(checks),
    }
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    lines = ["# P5 bytetrack 真实验收（自动生成）", "",
             f"- 时间：{report['generated']}",
             f"- 素材：`{IMAGE.name}`（{img.shape[1]}x{img.shape[0]}），检测器 `{report['detector']}`",
             f"- 序列：F1/F2 原图 → F3/F4 右半遮挡 → F5/F6 恢复 → F7/F8 水平翻转（key_every=1 每帧全图）", "",
             "| 帧 | 关闭 ids | 开启 ids | 关闭 ms | 开启 ms |", "|---|---|---|---|---|"]
    for a, b in zip(off["rows"], on["rows"]):
        lines.append(f"| {a['name']} | {a['ids']} | {b['ids']} | {a['ms']} | {b['ms']} |")
    lines += ["", f"- 关闭时 ID 变化次数：{churn_off}；开启：{churn_on}",
              f"- 平滑器键：关闭 {keys_off} / 开启 {keys_on}",
              f"- 关联耗时：{round(float(on['stats']['bt_ms']) / max(1, int(on['stats']['bt_frames'])), 2)} ms/帧",
              f"- 断言：{report['passed']}/{report['total']} PASS", "",
              "图：`compare_ids_off_on.jpg`（原帧 / off / on 三联 × 3 帧）、"
              "`frame3_occluded_off.jpg`、`frame3_occluded_on.jpg`"]
    (OUT / "summary.md").write_text("\n".join(lines), encoding="utf-8")

    print(f"\n{report['passed']}/{report['total']} PASS → {OUT}")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    sys.exit(main())


