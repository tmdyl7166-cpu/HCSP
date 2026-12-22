"""项目 / 场景数据模型与磁盘持久化。

目录结构：
Projects/<name>/
    project.json
    scenes/scene_00X.json
    sources/source_00X/          (原图 + face_data)
    targets/video_00X/ , image_00X/
    previews/  outputs/version_00X/  thumbnails/  logs/
"""
from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .atomic import replace_with_retry
from .paths import PROJECTS_DIR
from .error_log import note_swallowed


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def new_id(prefix: str = "id") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    "face": {"match_mode": "auto", "detect_threshold": 0.85,
             "multi_map": True, "overlay": True},
    "blend": {"strength": 0.9, "edge_feather": True, "color_match": True,
              "light_match": True, "mask": "auto", "preview_quality": "中",
              "restore": False},
    "video": {"start": 0.0, "end": 0.0, "fps_mode": "source", "fps": 0,
              "resolution": "source", "codec": "mp4v", "keep_audio": True,
              "resume": False},
    "image": {"max_size": 0, "format": "jpg", "quality": 95,
              "keep_ratio": True, "keep_exif": True},
    "gpu": {"device": "auto", "vram_limit": 3.0, "proc_res": 512,
            "batch": 4, "low_vram": True, "priority": "balanced"},
    "output": {"dir": "", "name": "{scene}_{time}", "codec": "mp4v",
               "resolution": "source", "fps": "source",
               "audio_codec": "aac", "image_format": "jpg", "autosave": True},
}


def default_params() -> dict[str, dict[str, Any]]:
    return json.loads(json.dumps(DEFAULT_PARAMS))


def merge_params(stored: dict | None) -> dict[str, dict[str, Any]]:
    """旧项目参数缺项时用默认值补齐，避免升级后 KeyError。"""
    base = default_params()
    for group, values in (stored or {}).items():
        if isinstance(values, dict):
            base.setdefault(group, {})
            base[group].update(values)
    return base


@dataclass
class Scene:
    id: str
    name: str
    mode: str = "video"            # image | video | camera
    source_id: str = ""
    target_id: str = ""
    selected: list[int] = field(default_factory=list)     # 已选择的人物编号
    mapping: dict[str, str] = field(default_factory=dict)  # 人物编号 -> source_id
    params: dict[str, Any] = field(default_factory=default_params)
    outputs: list[dict[str, Any]] = field(default_factory=list)
    note: str = ""
    created: str = field(default_factory=now_str)
    updated: str = field(default_factory=now_str)

    def touch(self) -> None:
        self.updated = now_str()

    def param(self, group: str, key: str, default: Any = None) -> Any:
        return (self.params.get(group) or {}).get(key, default)

    def set_param(self, group: str, key: str, value: Any) -> None:
        self.params.setdefault(group, {})[key] = value
        self.touch()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Scene":
        return cls(
            id=data.get("id") or new_id("scene"),
            name=data.get("name") or "场景",
            mode=data.get("mode") or "video",
            source_id=data.get("source_id") or "",
            target_id=data.get("target_id") or "",
            selected=list(data.get("selected") or []),
            mapping=dict(data.get("mapping") or {}),
            params=merge_params(data.get("params")),
            outputs=list(data.get("outputs") or []),
            note=data.get("note") or "",
            created=data.get("created") or now_str(),
            updated=data.get("updated") or now_str(),
        )


@dataclass
class Project:
    id: str
    name: str
    root: Path
    created: str = field(default_factory=now_str)
    updated: str = field(default_factory=now_str)
    scenes: list[Scene] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    targets: list[dict] = field(default_factory=list)
    active_scene: str = ""
    version: int = 1
    meta: dict[str, Any] = field(default_factory=dict)
    dirty: bool = False

    # ---------- 目录 ----------
    @property
    def scenes_dir(self) -> Path: return self.root / "scenes"
    @property
    def sources_dir(self) -> Path: return self.root / "sources"
    @property
    def targets_dir(self) -> Path: return self.root / "targets"
    @property
    def face_dir(self) -> Path: return self.root / "face_data"
    @property
    def previews_dir(self) -> Path: return self.root / "previews"
    @property
    def outputs_dir(self) -> Path: return self.root / "outputs"
    @property
    def thumbs_dir(self) -> Path: return self.root / "thumbnails"
    @property
    def logs_dir(self) -> Path: return self.root / "logs"

    def ensure_dirs(self) -> None:
        for d in (self.scenes_dir, self.sources_dir, self.targets_dir, self.face_dir,
                  self.previews_dir, self.outputs_dir, self.thumbs_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)

    # ---------- 查询 ----------
    def scene(self, scene_id: str = "") -> Scene | None:
        sid = scene_id or self.active_scene
        for s in self.scenes:
            if s.id == sid:
                return s
        return self.scenes[0] if self.scenes else None

    def source(self, source_id: str) -> dict | None:
        return next((s for s in self.sources if s.get("id") == source_id), None)

    def target(self, target_id: str) -> dict | None:
        return next((t for t in self.targets if t.get("id") == target_id), None)

    def persons(self, target_id: str = "") -> list[dict]:
        tid = target_id
        if not tid:
            sc = self.scene()
            tid = sc.target_id if sc else ""
        t = self.target(tid)
        return list((t or {}).get("persons") or [])

    # ---------- 场景操作 ----------
    def add_scene(self, name: str, mode: str = "video", template: Scene | None = None) -> Scene:
        sc = Scene(id=new_id("scene"), name=name, mode=mode)
        if template is not None:
            sc.params = json.loads(json.dumps(template.params))
            sc.mode = template.mode
        else:
            sc.params = default_params()
        sc.params.setdefault("video", {})["resume"] = False
        self.scenes.append(sc)
        self.active_scene = sc.id
        self.dirty = True
        return sc

    def duplicate_scene(self, scene_id: str) -> Scene | None:
        src = self.scene(scene_id)
        if not src:
            return None
        dup = Scene.from_dict(json.loads(json.dumps(src.to_dict())))
        dup.id = new_id("scene")
        dup.name = f"{src.name} 副本"
        dup.created = dup.updated = now_str()
        self.scenes.append(dup)
        self.active_scene = dup.id
        self.dirty = True
        return dup

    def delete_scene(self, scene_id: str) -> bool:
        for i, s in enumerate(self.scenes):
            if s.id == scene_id:
                self.scenes.pop(i)
                if self.active_scene == scene_id:
                    self.active_scene = self.scenes[0].id if self.scenes else ""
                self.dirty = True
                return True
        return False

    def scene_output_dir(self, scene: Scene) -> Path:
        d = self.outputs_dir / version_folder(scene)
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---------- 持久化 ----------
    def to_dict(self) -> dict:
        return {
            "schema": 1,
            "id": self.id, "name": self.name, "created": self.created,
            "updated": self.updated, "active_scene": self.active_scene,
            "version": self.version, "meta": self.meta,
            "sources": self.sources, "targets": self.targets,
        }

    def _atomic_write_json(self, path: Path, obj: dict) -> None:
        """原子写入 JSON：写 tmp → fsync → replace；写前备份旧文件。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            bak = path.with_suffix(path.suffix + ".bak")
            try:
                shutil.copy2(path, bak)
            except Exception as exc:
                note_swallowed('app/core/project.py:231 Project._atomic_write_json', exc)
        tmp = path.with_suffix(path.suffix + ".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            replace_with_retry(str(tmp), str(path))
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError as exc:
                note_swallowed("app/core/project.py:Project._atomic_write_json.tmp", exc,
                               level="warning")

    def save(self) -> bool:
        try:
            self.ensure_dirs()
            self.updated = now_str()
            self._atomic_write_json(self.root / "project.json", self.to_dict())
            for sc in self.scenes:
                self.save_scene(sc)
            self.dirty = False
            return True
        except Exception as exc:
            note_swallowed("app/core/project.py:Project.save", exc, level="warning")
            return False

    def save_scene(self, scene: Scene) -> None:
        self.scenes_dir.mkdir(parents=True, exist_ok=True)
        self._atomic_write_json(self.scenes_dir / f"{scene.id}.json", scene.to_dict())

    def backlog(self) -> int:
        return 0


def version_folder(scene: Scene) -> str:
    return f"version_{len(scene.outputs) + 1:03d}"


def create_project(name: str, parent: Path | None = None) -> Project:
    """新建项目并落盘基础目录结构。"""
    parent = Path(parent or PROJECTS_DIR)
    parent.mkdir(parents=True, exist_ok=True)
    safe = "".join(c for c in name if c not in '\\/:*?"<>|').strip() or "Project"
    root = parent / f"{safe}_{time.strftime('%Y%m%d')}"
    suffix = 1
    while root.exists():
        suffix += 1
        root = parent / f"{safe}_{time.strftime('%Y%m%d')}_{suffix}"
    root.mkdir(parents=True, exist_ok=False)
    prj = Project(id=new_id("prj"), name=name, root=root)
    prj.scenes.append(Scene(id=new_id("scene"), name="场景 01", mode="video"))
    prj.active_scene = prj.scenes[0].id
    prj.ensure_dirs()
    if not prj.save():
        raise OSError(f"项目目录已创建，但初始项目文件保存失败：{root}")
    return prj


def load_project(path: str | Path) -> Project:
    p = Path(path)
    if p.is_dir():
        p = p / "project.json"
    data = None
    if p.exists():
        try:
            data = json.loads(p.read_text("utf-8"))
        except Exception:
            data = None
    if data is None:
        # 主文件损坏时尝试从写前备份恢复，避免用户项目直接打不开
        bak = p.with_suffix(p.suffix + ".bak")
        if bak.exists():
            try:
                data = json.loads(bak.read_text("utf-8"))
                from .support import log

                log(f"[project] 主项目文件损坏，已从 {bak.name} 恢复")
            except Exception:
                data = None
    if data is None:
        raise ValueError(f"项目文件损坏且无备份可恢复：{p}")
    if not isinstance(data, dict):
        raise ValueError(f"项目文件格式错误（顶层不是对象）：{p}")
    root = p.parent
    prj = Project(
        id=data.get("id") or new_id("prj"),
        name=data.get("name") or root.name,
        root=root,
        created=data.get("created") or now_str(),
        updated=data.get("updated") or now_str(),
        sources=list(data.get("sources") or []),
        targets=list(data.get("targets") or []),
        active_scene=data.get("active_scene") or "",
        version=int(data.get("version") or 1),
        meta=dict(data.get("meta") or {}),
    )
    sdir = root / "scenes"
    if sdir.exists():
        for f in sorted(sdir.glob("*.json")):
            try:
                scene_data = json.loads(f.read_text("utf-8"))
                if not isinstance(scene_data, dict):
                    raise ValueError("场景文件顶层不是对象")
                prj.scenes.append(Scene.from_dict(scene_data))
                continue
            except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError,
                    AttributeError) as primary_exc:
                backup = f.with_suffix(f.suffix + ".bak")
                try:
                    scene_data = json.loads(backup.read_text("utf-8"))
                    if not isinstance(scene_data, dict):
                        raise ValueError("备份场景文件顶层不是对象")
                    prj.scenes.append(Scene.from_dict(scene_data))
                    from .support import log

                    log(f"[project] 场景文件损坏，已从 {backup.name} 恢复")
                except (OSError, UnicodeError, json.JSONDecodeError, TypeError,
                        ValueError, AttributeError) as backup_exc:
                    raise ValueError(
                        f"场景文件损坏且无有效备份，未跳过该场景：{f} "
                        f"（原文件：{primary_exc}；备份：{backup_exc}）") from primary_exc
    if not prj.scenes:
        prj.scenes.append(Scene(id=new_id("scene"), name="场景 01", mode="video"))
    if not prj.scene(prj.active_scene):
        prj.active_scene = prj.scenes[0].id
    prj.ensure_dirs()
    return prj


def backup_project(prj: Project, backups_dir: Path) -> Path | None:
    """保存前备份 project.json 与 scenes，避免写坏配置。"""
    try:
        backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        dst = backups_dir / f"{prj.root.name}_{stamp}"
        dst.mkdir(parents=True, exist_ok=True)
        for name in ("project.json",):
            src = prj.root / name
            if src.exists():
                shutil.copy2(src, dst / name)
        if prj.scenes_dir.exists():
            shutil.copytree(prj.scenes_dir, dst / "scenes", dirs_exist_ok=True)
        return dst
    except Exception:
        return None
