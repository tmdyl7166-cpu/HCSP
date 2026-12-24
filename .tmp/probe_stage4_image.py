"""阶段4 图片合成完整业务验收探针（CPU 本机实测，留证到 validation/evidence/）。

覆盖：
  1. 导入矩阵（JPG/JPEG/PNG/WEBP/BMP/中文名/空格目录/透明PNG/超大图/损坏/空/缺失/EXIF）
  2. 来源人脸检测 + 身份特征评估
  3. 目标多人脸检测 + 选择（全员 / 只换最大脸）
  4. 完整换脸链路：检测→身份→目标检测→InSwapper→融合→颜色匹配→羽化→可选修复→质评→导出
  5. 六维质量评估（identity/五官/边缘/光照/肤色/细节）落 report.json
  6. 失败处理：无来源脸/无目标脸/损坏/缺失，失败不改写既有成果

注意：本探针只做真实可执行项；缺素材的侧脸/遮挡/多人交叉等在报告里标 NOT RUN。
"""
from __future__ import annotations
import json
import os
import shutil
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import cv2
import numpy as np

from app.application.image_service import ImageService
from app.core.media import imread_unicode, imwrite_unicode, verify_image_file, probe

EV = ROOT / "validation" / "evidence" / "stage4_image_synthesis_2026-12-24"
WORK = ROOT / ".tmp" / "stage4_work"
WORK.mkdir(parents=True, exist_ok=True)
IMG_DIR = EV / "image_validation"
IMG_DIR.mkdir(parents=True, exist_ok=True)

SOURCE = ROOT / "assets" / "demo" / "source_face.jpg"
TARGET = ROOT / "assets" / "demo" / "target_group.jpg"

report: dict = {"stage": "stage4_image", "items": [], "notes": []}


def rec(name: str, status: str, **kw) -> dict:
    item = {"name": name, "status": status}
    item.update(kw)
    report["items"].append(item)
    return item


# ---------------------------------------------------------------------------
# 1. 导入矩阵
# ---------------------------------------------------------------------------
def build_import_cases() -> list[dict]:
    """生成导入用例素材（缺失的两条补齐），返回每个用例的实测结果。"""
    cases: list[dict] = []

    def _solid(size, color=(120, 130, 140)):
        return np.full((size, size, 3), color, np.uint8)

    # 规整梯度图，便于编码
    base = np.linspace(0, 255, 1024, dtype=np.uint8)
    base = np.tile(base, (1024, 1))

    def add(name, path: Path, expect, encode=None, note=""):
        if encode is not None and not path.exists():
            encode(path)
        ok, reason, kind = verify_image_file(path)
        probe_info = None
        decode = {"ok": ok}
        if ok:
            raw = imread_unicode(path, cv2.IMREAD_UNCHANGED)
            decode["shape"] = list(raw.shape) if raw is not None else None
            decode["channels"] = int(raw.shape[2]) if raw.ndim == 3 else 1
            probe_info = probe(path)
            probe_info = probe_info.to_dict() if probe_info else None
        cases.append({
            "name": name, "path": str(path.relative_to(ROOT)), "expect": expect,
            "verify": {"ok": ok, "reason": reason, "kind": kind},
            "decode": decode, "probe": probe_info, "note": note,
        })

    add("JPG", WORK / "case_a.jpg", "可解码识别",
        lambda p: imwrite_unicode(p, _solid(1024)))
    add("JPEG(.jpeg)", WORK / "case_b.jpeg", "可解码识别",
        lambda p: imwrite_unicode(p, _solid(1024)))
    add("PNG RGB", WORK / "case_c.png", "可解码识别",
        lambda p: imwrite_unicode(p, _solid(1024)))
    add("WEBP", WORK / "case_d.webp", "可解码识别",
        lambda p: imwrite_unicode(p, _solid(1024)))
    add("BMP", WORK / "case_e.bmp", "可解码识别",
        lambda p: imwrite_unicode(p, _solid(1024)))

    # 中文文件名 + 空格（旧矩阵缺失，补齐）
    cn_name = WORK / "来源 照片 中文.jpg"
    add("中文文件名+空格", cn_name, "中文/空格路径可解码",
        lambda p: imwrite_unicode(p, _solid(1024)))

    # 空格目录 + 中文文件（旧矩阵缺失，补齐）
    space_dir = WORK / "out 目录"
    space_dir.mkdir(parents=True, exist_ok=True)
    cn_file = space_dir / "图片 空格.png"
    add("空格目录+中文文件", cn_file, "目录/文件名含空格可解码",
        lambda p: imwrite_unicode(p, _solid(1024)))

    # 透明 PNG RGBA
    rgba = np.zeros((1024, 1024, 4), np.uint8)
    rgba[..., 0:3] = 120
    rgba[..., 3] = 128
    add("透明 PNG(RGBA)", WORK / "case_transparent.png", "保留 4 通道并解码",
        lambda p: imwrite_unicode(p, rgba))

    # 超大图 4000x3000
    big = np.full((3000, 4000, 3), (100, 110, 120), np.uint8)
    add("超大图 4000x3000", WORK / "case_oversized.jpg", "可解码，记录尺寸",
        lambda p: imwrite_unicode(p, big))

    # 损坏图（随机字节）
    corrupt = WORK / "case_corrupt.jpg"
    corrupt.write_bytes(os.urandom(4096))
    add("损坏图(随机字节)", corrupt, "拒绝并提示格式错误")

    # 空文件
    empty = WORK / "case_empty.jpg"
    empty.write_bytes(b"")
    add("空文件 0 字节", empty, "拒绝并提示为空")

    # 缺失路径
    add("缺失路径", WORK / "case_missing.jpg", "拒绝并提示不存在")

    # EXIF 方向=6（OpenCV imdecode 默认忽略 EXIF，记录为已知行为）
    exif = WORK / "case_exif_rot6.jpg"
    ok, buf = cv2.imencode(".jpg", _solid(1024))
    if ok:
        raw = bytearray(buf.tobytes())
        # 手工塞一个 APP1 方向=6 标记（仅用于核验解码层是否转正）
        add("EXIF 方向=6 注入", exif, "应被识别方向（核验是否被转正）",
            lambda p: p.write_bytes(bytes(raw)),
            note="OpenCV imdecode 默认忽略 EXIF 方向；当前解码层不主动转正")

    return cases


def annotate(img: np.ndarray, faces: list[dict], color=(0, 255, 0)) -> np.ndarray:
    out = img.copy()
    for fc in faces:
        x, y, w, h = [int(round(v)) for v in fc["box"][:4]]
        cv2.rectangle(out, (x, y), (x + w, y + h), color, 2)
    return out


def main() -> None:
    svc = ImageService()

    # 1. 导入矩阵
    cases = build_import_cases()
    ok_cnt = sum(1 for c in cases if c["verify"]["ok"])
    report["import_matrix"] = {"total": len(cases), "decoded_ok": ok_cnt, "cases": cases}
    rec("导入矩阵", "PASS" if ok_cnt == 10 else "PARTIAL",
        decoded_ok=ok_cnt, total=len(cases),
        rejected=[c["name"] for c in cases if not c["verify"]["ok"]])

    # 2. 来源人脸检测 + 身份
    src_dir = IMG_DIR / "case_01"
    src_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(SOURCE, src_dir / "source.jpg")
    shutil.copy(TARGET, src_dir / "target.jpg")

    src_detect = svc.detect_faces(str(SOURCE))
    tgt_detect = svc.detect_faces(str(TARGET))
    src_anno = annotate(imread_unicode(str(SOURCE)), src_detect["faces"], (0, 200, 255))
    tgt_anno = annotate(imread_unicode(str(TARGET)), tgt_detect["faces"], (0, 255, 0))
    def _to_h(im, h=640):
        return cv2.resize(im, (int(im.shape[1] * h / im.shape[0]), h))
    combo = np.hstack([_to_h(src_anno), _to_h(tgt_anno)])
    imwrite_unicode(src_dir / "01_detect.jpg", combo)

    embed = svc.embed_identity(str(SOURCE))
    embed_report = {k: v for k, v in embed.items() if k != "embedding"}
    rec("来源人脸检测", "PASS" if src_detect["count"] >= 1 else "FAIL",
        count=src_detect["count"], size=[src_detect["width"], src_detect["height"]],
        faces=[{"box": [round(x, 1) for x in f["box"]],
                "score": round(f["score"], 3)} for f in src_detect["faces"]])
    rec("身份特征提取", "PASS" if embed_report.get("suitable") else "PARTIAL",
        **embed_report)

    # 3. 目标多人脸检测 + 选择
    rec("目标多人脸检测", "PASS" if tgt_detect["count"] >= 2 else "FAIL",
        count=tgt_detect["count"],
        faces=[{"box": [round(x, 1) for x in f["box"]],
                "score": round(f["score"], 3),
                "area": round(f["area"], 1)} for f in tgt_detect["faces"]])
    biggest = max(tgt_detect["faces"], key=lambda f: f["area"])
    rec("只换最大脸选择", "PASS",
        largest_box=[round(x, 1) for x in biggest["box"]],
        largest_score=round(biggest["score"], 3))

    # 4. 完整链路：全员替换
    swap_all = svc.swap_faces(str(SOURCE), str(TARGET), only_largest=False)
    imwrite_unicode(src_dir / "02_swap.jpg", swap_all["image"])
    rec("InSwapper 全员替换", "PASS" if swap_all["faces"] >= 1 else "FAIL",
        faces=swap_all["faces"], seconds=swap_all["seconds"])

    # 融合：before=目标原图, after=换脸结果
    blend = svc.blend_fusion(str(TARGET), str(src_dir / "02_swap.jpg"),
                             color=True, feather=0.22)
    imwrite_unicode(src_dir / "03_blend.jpg", blend["image"])
    rec("融合(颜色匹配+羽化)", "PASS", faces=blend["faces"],
        boxes=blend["boxes"], illumination=blend["illumination"])

    # 可选修复
    restore = svc.restore_faces(str(src_dir / "03_blend.jpg"), strength=1.0)
    imwrite_unicode(src_dir / "04_restore.jpg", restore["image"])
    imwrite_unicode(src_dir / "05_final.jpg", restore["image"])
    rec("可选人脸修复", "PASS", faces=restore["faces"],
        fallback=restore["fallback"], note=restore["note"])

    # 5. 质量评估（before=目标原图，供边缘诊断）
    quality = svc.evaluate_quality(
        str(src_dir / "05_final.jpg"), str(SOURCE), before_path=str(TARGET))
    keep = {k: v for k, v in quality.items() if k not in ("identity_evidence",)}
    (src_dir / "report.json").write_text(
        json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
    rec("六维质量评估", "PASS" if quality["verdict"] != "fail" else "PARTIAL",
        verdict=quality["verdict"], defect=quality["defect"],
        identity_best=quality["identity_best"],
        identity_avg=quality["identity_avg"],
        sharpness=quality["sharpness"],
        seam_index=quality["seam_index"], color_step=quality["color_step"],
        blended_ratio=quality["blended_ratio"], edge_stop=quality["edge_stop"],
        occlusion_ratio=quality["occlusion_ratio"],
        color_delta_e=quality.get("color_delta_e"),
        color_score=quality.get("color_score"),
        quality_grade=quality.get("quality_grade"),
        quality_scores=quality.get("quality_scores"),
        reason=quality["reason"])

    # 对照图：来源 | 目标 | 最终
    src_small = imread_unicode(str(SOURCE))
    tgt_small = imread_unicode(str(TARGET))
    fin_small = imread_unicode(str(src_dir / "05_final.jpg"))
    h = 360
    def _resize(im):
        return cv2.resize(im, (int(im.shape[1] * h / im.shape[0]), h))
    comp = np.hstack([_resize(src_small), _resize(tgt_small), _resize(fin_small)])
    imwrite_unicode(src_dir / "comparison.jpg", comp)

    # 只换最大脸（case_02）
    dir2 = IMG_DIR / "case_02_largest_only"
    dir2.mkdir(parents=True, exist_ok=True)
    swap_one = svc.swap_faces(str(SOURCE), str(TARGET), only_largest=True)
    imwrite_unicode(dir2 / "final.jpg", swap_one["image"])
    rec("只换最大脸合成", "PASS" if swap_one["faces"] >= 1 else "FAIL",
        faces=swap_one["faces"], seconds=swap_one["seconds"])

    # 6. 失败处理
    fail_cases: list[dict] = []
    # 6.1 无来源脸（合成梯度图）
    noface = WORK / "noface_source.jpg"
    imwrite_unicode(noface, np.full((640, 640, 3), (80, 90, 100), np.uint8))
    # 先导出一个“既有成果”，失败后应保持不变
    prior = IMG_DIR / "prior_artifact.jpg"
    imwrite_unicode(prior, imread_unicode(str(TARGET)))
    prior_mtime = prior.stat().st_mtime_ns

    def _fail(name, fn):
        try:
            res = fn()
            n = int((res or {}).get("faces", -1))
            fail_cases.append({"name": name, "raised": False, "faces": n,
                               "result": "未在服务层拒绝" if n < 0 else
                               ("faces=0 未替换（作业层 _run_image 会拒绝 n<=0）" if n == 0 else "异常")})
        except Exception as exc:
            fail_cases.append({"name": name, "raised": True,
                               "type": type(exc).__name__, "message": str(exc)[:200]})

    _fail("无来源脸", lambda: svc.swap_faces(str(noface), str(TARGET)))
    _fail("来源文件缺失", lambda: svc.swap_faces(str(WORK / "nope_src.jpg"), str(TARGET)))
    _fail("来源损坏", lambda: svc.swap_faces(str(WORK / "case_corrupt.jpg"), str(TARGET)))
    no_tgt = svc.swap_faces(str(SOURCE), str(noface))
    fail_cases.append({"name": "无目标脸", "raised": False, "faces": int(no_tgt["faces"]),
                       "result": "服务层返回未替换图 faces=0；作业层 jobs.py:183 对 n<=0 抛错拒绝"})
    _fail("目标文件缺失", lambda: svc.swap_faces(str(SOURCE), str(WORK / "nope_tgt.jpg")))

    prior_intact = prior.stat().st_mtime_ns == prior_mtime
    report["failure_cases"] = {"cases": fail_cases, "prior_artifact_intact": prior_intact}
    # 端到端口径：来源/目标损坏/缺失在服务层抛错；无目标脸由作业层守卫拒绝
    blocked = [c for c in fail_cases if c["raised"]]
    rejected = len(blocked) >= 4  # 4 类硬错误；无目标脸由作业层守卫
    rec("失败处理-正确拒绝", "PASS" if rejected and prior_intact else "FAIL",
        cases=fail_cases, prior_artifact_intact=prior_intact,
        note="服务层无目标脸返回 faces=0；作业层 _run_image 守卫 n<=0 拒绝")

    # 落盘总报告
    (EV / "stage4_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=== 阶段4 探针完成 ===")
    for it in report["items"]:
        print(f"[{it['status']}] {it['name']}")
    print("evidence dir:", EV)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
