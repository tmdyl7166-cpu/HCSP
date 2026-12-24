"""阶段4 · 探针1：图片导入链路矩阵（只读，不触发合成）。

覆盖：JPG/JPEG/PNG/WEBP/BMP、中文文件名、空格目录、透明 PNG、超大图、
损坏图、空文件、缺失路径；逐项记录 verify_image_file / imread_unicode / probe 的真实返回。
"""
from __future__ import annotations

import json
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import cv2
import numpy as np

from app.core import media

ROOT = Path(".").resolve()
WORK = ROOT / ".tmp" / "stage4_work"
WORK.mkdir(parents=True, exist_ok=True)
SRC = ROOT / ".tmp" / "stage4_src" / "source1.jpg"

report: dict = {"cases": [], "summary": {}}


def _record(name: str, path: Path, expect: str, note: str = "") -> None:
    rec: dict = {"name": name, "path": str(path.relative_to(ROOT)), "expect": expect}
    # 1) 业务层校验
    ok, reason, kind = media.verify_image_file(path)
    rec["verify"] = {"ok": ok, "reason": reason, "kind": kind}
    # 2) 解码（默认通道 + 保留通道两种）
    img = media.imread_unicode(path)
    if img is None:
        rec["decode"] = {"ok": False}
    else:
        rec["decode"] = {"ok": True, "shape": list(img.shape),
                         "channels": int(img.shape[2]) if img.ndim == 3 else 1}
    raw = media.imread_unicode(path, cv2.IMREAD_UNCHANGED)
    rec["decode_unchanged"] = None if raw is None else {
        "shape": list(raw.shape), "channels": int(raw.shape[2]) if raw.ndim == 3 else 1}
    # 3) 探测
    info = media.probe(path)
    rec["probe"] = None if info is None else info.to_dict()
    rec["note"] = note
    report["cases"].append(rec)


def _write(path: Path, img, params=None) -> None:
    """统一走项目中文路径写盘（cv2.imwrite 在 Windows 不支持非 ASCII）。"""
    ext = path.suffix
    ok, buf = cv2.imencode(ext, img, params or [])
    if ok:
        path.parent.mkdir(parents=True, exist_ok=True)
        buf.tofile(str(path))


base = media.imread_unicode(SRC)
assert base is not None, "源图解码失败"

# 1) JPG
p = WORK / "case_a.jpg"
_write(p, base, [cv2.IMWRITE_JPEG_QUALITY, 92])
_record("JPG", p, "可解码识别")

# 2) JPEG 扩展名
p = WORK / "case_b.jpeg"
_write(p, base, [cv2.IMWRITE_JPEG_QUALITY, 92])
_record("JPEG(.jpeg)", p, "可解码识别")

# 3) PNG RGB
p = WORK / "case_c.png"
_write(p, base)
_record("PNG RGB", p, "可解码识别")

# 4) WEBP
p = WORK / "case_d.webp"
_write(p, base, [cv2.IMWRITE_WEBP_QUALITY, 92])
_record("WEBP", p, "可解码识别" if p.exists() else "编码器可用性待核")

# 5) BMP
p = WORK / "case_e.bmp"
_write(p, base)
_record("BMP", p, "可解码识别")

# 6) 中文文件名（含空格）
p = WORK / "来源 照片 中文.jpg"
_write(p, base, [cv2.IMWRITE_JPEG_QUALITY, 92])
_record("中文文件名+空格", p, "中文/空格路径可解码")

# 7) 空格目录 + 中文
sub = WORK / "out 目录"
p = sub / "图片 空格.png"
_write(p, base)
_record("空格目录+中文文件", p, "目录/文件名含空格可解码")

# 8) 透明 PNG（RGBA，右半半透明）
h, w = base.shape[:2]
rgba = np.dstack([base, np.full((h, w), 255, np.uint8)])
rgba[:, w // 2:, 3] = 128
p = WORK / "case_transparent.png"
_write(p, rgba)
_record("透明 PNG(RGBA)", p, "保留 4 通道并解码")

# 9) 超大图
big = cv2.resize(base, (4000, 3000), interpolation=cv2.INTER_CUBIC)
p = WORK / "case_oversized.jpg"
_write(p, big, [cv2.IMWRITE_JPEG_QUALITY, 88])
_record("超大图 4000x3000", p, "可解码，记录尺寸")

# 10) 损坏图（随机字节）
p = WORK / "case_corrupt.jpg"
p.write_bytes(os.urandom(2048))
_record("损坏图(随机字节)", p, "拒绝并提示格式错误")

# 11) 空文件
p = WORK / "case_empty.jpg"
p.write_bytes(b"")
_record("空文件 0 字节", p, "拒绝并提示为空")

# 12) 缺失路径
p = WORK / "case_missing.jpg"
_record("缺失路径", p, "拒绝并提示不存在")

# 13) EXIF 方向=6（顺时针 90°）：手工在 JPEG 头部注入 APP1 EXIF 段
#     OpenCV imdecode 不应用 EXIF 方向，验证解码后是否仍为原始横/竖方向。
def _exif_orientation_jpeg(src_img: np.ndarray, dst: Path, orientation: int = 6) -> bool:
    """给 JPEG 注入 EXIF Orientation(0x0112)，orientation=6 表示顺时针 90°。"""
    ok, jpg = cv2.imencode(".jpg", src_img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if not ok:
        return False
    tiff_header = b"II" + struct.pack("<H", 42) + struct.pack("<I", 8)
    # IFD0：1 个条目
    ifd = struct.pack("<H", 1)
    entry = struct.pack("<HHI", 0x0112, 3, 1) + struct.pack("<I", orientation)
    ifd += entry + struct.pack("<I", 0)  # next IFD = 0
    exif = tiff_header + ifd
    app1 = b"Exif\x00\x00" + exif
    length = struct.pack(">H", len(app1) + 2)
    segment = b"\xff\xe1" + length + app1
    # 插到 SOI(FF D8) 之后
    raw = jpg.tobytes()
    if raw[:2] != b"\xff\xd8":
        return False
    dst.write_bytes(raw[:2] + segment + raw[2:])
    return True


p = WORK / "case_exif_rot6.jpg"
exif_src = media.imread_unicode(ROOT / ".tmp" / "stage4_src" / "source2.jpg")
ok_exif = exif_src is not None and _exif_orientation_jpeg(exif_src, p, 6)
if ok_exif:
    _record("EXIF 方向=6 注入(1000x667)", p, "应被识别方向（核验是否被转正）",
            note="手工注入 APP1；OpenCV imdecode 默认忽略 EXIF 方向；方向6 转正后应为 667x1000")
else:
    report["cases"].append({"name": "EXIF 方向=6", "path": str(p),
                            "verify": None, "decode": {"ok": False},
                            "probe": None, "note": "EXIF 段注入失败"})

# 汇总
n_ok = sum(1 for c in report["cases"] if c["decode"] and c["decode"].get("ok"))
report["summary"] = {"total": len(report["cases"]), "decoded_ok": n_ok}

out = ROOT / "validation" / "evidence" / "stage4_image_synthesis_2026-12-24"
out.mkdir(parents=True, exist_ok=True)
(out / "import_matrix.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report["summary"], ensure_ascii=False))
for c in report["cases"]:
    d = c["decode"]
    v = c["verify"]
    print(f"- {c['name']}: verify={v['kind'] if v else 'NA'} decode={d.get('ok')} {d.get('shape') if d.get('ok') else ''}")
