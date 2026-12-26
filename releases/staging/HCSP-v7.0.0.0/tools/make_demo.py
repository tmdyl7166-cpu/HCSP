"""生成示例项目：把 Cache/demo 下的演示素材导入项目结构并做真实人脸分析。

用法：.venv\\Scripts\\python.exe -m tools.make_demo
仅用于本地演示与验收，可重复执行（同名项目已存在时会新建带后缀的目录）。
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from app.core.faces import FaceDetector, analyze_source, analyze_target
from app.core.media import imread_unicode, imwrite_unicode, make_thumbnail, probe
from app.core.paths import APP_ROOT, ASSETS_DIR, PROJECTS_DIR, ensure_dirs
from app.core.project import create_project, new_id
from app.core.settings import settings

DEMO = APP_ROOT / "Cache" / "demo"
# 示例素材是只读资源，随包放在 BUNDLE_ROOT；HCSP_HOME 只影响可写数据目录。
ASSET_DEMO = ASSETS_DIR / "demo"


def make_zoom_video(img_path: Path, out_path: Path, frames: int = 150,
                    fps: int = 25, size: tuple[int, int] = (1280, 720)) -> None:
    """用合影图生成一段缓慢推进的演示视频（本机可复现，无需外部素材）。"""
    import cv2
    img = imread_unicode(img_path)
    if img is None:
        raise SystemExit(f"无法读取：{img_path}")
    h, w = img.shape[:2]
    tw, th = size
    scale = max(tw / w, th / h)
    cw, ch = int(tw / scale), int(th / scale)
    writer = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    for i in range(frames):
        zoom = 1.0 + 0.14 * (i / max(1, frames - 1))
        cw2, ch2 = max(2, int(cw / zoom)), max(2, int(ch / zoom))
        x, y = (w - cw2) // 2, (h - ch2) // 2
        frame = cv2.resize(img[y:y + ch2, x:x + cw2], size, interpolation=cv2.INTER_AREA)
        writer.write(frame)
    writer.release()


def ensure_demo_assets() -> None:
    DEMO.mkdir(parents=True, exist_ok=True)
    for name in ("source_face.jpg", "target_group.jpg"):
        if not (DEMO / name).exists():
            src = ASSET_DEMO / name
            if not src.exists():
                raise SystemExit(f"缺少演示素材：{src}")
            shutil.copy2(src, DEMO / name)
    video = DEMO / "target_video.mp4"
    if not video.exists():
        print("生成演示视频 target_video.mp4 …")
        make_zoom_video(DEMO / "target_group.jpg", video)


def import_source(prj, path: Path, detector: FaceDetector) -> dict:
    info = probe(path)
    sid = new_id("src")
    d = prj.sources_dir / sid
    d.mkdir(parents=True, exist_ok=True)
    dst = d / path.name
    shutil.copy2(path, dst)
    thumb = make_thumbnail(dst, prj.thumbs_dir / f"{sid}.jpg")
    faces = analyze_source(dst, d, detector, 0.5)
    item = {"id": sid, "name": path.name, "path": str(dst), "thumb": thumb or "",
            "faces": faces, "width": info.width, "height": info.height,
            "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    prj.sources.append(item)
    return item


def import_target(prj, path: Path, detector: FaceDetector) -> dict:
    info = probe(path)
    tid = new_id("tgt")
    d = prj.targets_dir / tid
    d.mkdir(parents=True, exist_ok=True)
    dst = d / path.name
    shutil.copy2(path, dst)
    thumb = make_thumbnail(dst, prj.thumbs_dir / f"{tid}.jpg")
    item = {"id": tid, "name": path.name, "path": str(dst), "thumb": thumb or "",
            "kind": info.kind, "width": info.width, "height": info.height,
            "fps": round(info.fps, 3), "frames": info.frames,
            "duration": round(info.duration, 2), "persons": [],
            "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    prj.targets.append(item)
    res = analyze_target(dst, d, detector, 0.5, 12)
    item["persons"] = res["persons"]
    item["analysis"] = {"backend": res["backend"], "samples": res["samples"],
                        "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    return item


def add_preview(prj, scene, target: dict, note: str) -> None:
    path = Path(target["path"])
    frame = None
    if target["kind"] == "image":
        frame = imread_unicode(path)
    else:
        import cv2
        cap = cv2.VideoCapture(str(path))
        ok, frame = cap.read()
        cap.release()
        frame = frame if ok else None
    if frame is None:
        return
    out = prj.previews_dir / f"preview_demo_{len(scene.outputs) + 1:02d}.jpg"
    imwrite_unicode(out, frame, 88)
    scene.outputs.append({
        "version": f"v{len(scene.outputs) + 1:03d}", "type": "preview",
        "kind": target["kind"], "name": out.name, "path": str(out),
        "resolution": f"{target['width']}×{target['height']}",
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": note, "folder": "",
    })


def main() -> None:
    ensure_dirs()
    ensure_demo_assets()
    detector = FaceDetector()
    prj = create_project("示例项目 · 夜景人像", PROJECTS_DIR)

    src = import_source(prj, DEMO / "source_face.jpg", detector)
    t_img = import_target(prj, DEMO / "target_group.jpg", detector)
    t_vid = import_target(prj, DEMO / "target_video.mp4", detector)

    sc1 = prj.scenes[0]
    sc1.name = "场景 01 · 合影照片"
    sc1.mode = "image"
    sc1.source_id = src["id"]
    sc1.target_id = t_img["id"]
    sc1.selected = [3]
    sc1.mapping = {"3": src["id"]}
    sc1.params["blend"]["preview_quality"] = "高"
    sc1.params["image"]["format"] = "jpg"
    add_preview(prj, sc1, t_img, "直通预览：未接入换脸推理，画面为原素材")

    sc2 = prj.add_scene("场景 02 · 多人视频", "video")
    sc2.source_id = src["id"]
    sc2.target_id = t_vid["id"]
    sc2.selected = [1, 5]
    sc2.mapping = {"1": src["id"], "5": src["id"]}
    sc2.params["video"]["resolution"] = "720p"
    sc2.params["video"]["keep_audio"] = True
    add_preview(prj, sc2, t_vid, "直通预览：视频首帧")

    prj.active_scene = sc1.id
    prj.save()
    settings.push_recent(str(prj.root / "project.json"))
    print(json.dumps({"project": str(prj.root), "scenes": len(prj.scenes),
                      "sources": len(prj.sources), "targets": len(prj.targets),
                      "persons_image": len(t_img["persons"]),
                      "persons_video": len(t_vid["persons"])}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
