"""成果管理服务：封装成果登记、预览、导出、复制、移动、删除、搜索和筛选等能力。

对外提供统一的成果管理入口，供 UI 层和 AI 工作台调用。
底层复用 app/core/project.py 的输出目录结构，以及文件系统的实际文件。
"""
from __future__ import annotations

from typing import Any

from pathlib import Path

from app.core.project import Project
from app.core.paths import OUTPUTS_DIR
from app.core.media import probe as media_probe
from app.core.job_scheduler import JobScheduler


class ArtifactService:
    """成果管理业务服务。"""

    def __init__(self, container=None) -> None:
        self._container = container
        self._scheduler: JobScheduler | None = None

    @property
    def scheduler(self) -> JobScheduler:
        if self._scheduler is None:
            self._scheduler = (
                self._container.scheduler if self._container else JobScheduler()
            )
        return self._scheduler

    # ------------------------------------------------------------------
    # 成果列表
    # ------------------------------------------------------------------
    def list_artifacts(
        self,
        project: Project | None = None,
        output_dir: Path | None = None,
    ) -> list[dict[str, Any]]:
        """列出所有成果文件，包含缩略图、文件名、类型、分辨率、时长、大小等信息。"""
        root = output_dir or (project.outputs_dir if project else OUTPUTS_DIR)
        if not root.exists():
            return []

        artifacts: list[dict[str, Any]] = []
        for f in sorted(root.rglob("*")):
            if not f.is_file() or f.name == "artifact_index.json":
                continue
            rel = f.relative_to(root)
            info: dict[str, Any] = {
                "name": f.name,
                "path": str(f),
                "relative_path": str(rel),
                "size": f.stat().st_size,
                "type": self._classify_file(f),
                "project": project.name if project else "",
            }
            # 图片/视频的额外信息
            if info["type"] in ("image", "video"):
                media_info = media_probe(str(f))
                if media_info is not None:
                    md = media_info.to_dict()
                    info.update(
                        {
                            "width": md.get("width", 0),
                            "height": md.get("height", 0),
                            "duration": md.get("duration", 0),
                            "fps": md.get("fps", 0),
                            "has_audio": False,
                        }
                    )
            artifacts.append(info)
        return artifacts

    def _classify_file(self, path: Path) -> str:
        """根据扩展名分类文件类型。"""
        ext = path.suffix.lower()
        if ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff"):
            return "image"
        if ext in (".mp4", ".mov", ".mkv", ".avi"):
            return "video"
        if ext in (".json",):
            return "report"
        return "other"

    # ------------------------------------------------------------------
    # 成果操作
    # ------------------------------------------------------------------
    def preview_artifact(self, artifact_path: str) -> dict[str, Any]:
        """预览成果：返回文件基本信息和是否可读取。"""
        p = Path(artifact_path)
        if not p.exists():
            return {"exists": False, "reason": "文件不存在"}
        info = {"exists": True, "name": p.name, "size": p.stat().st_size}
        if self._classify_file(p) in ("image", "video"):
            media_info = media_probe(str(p))
            if media_info is not None:
                info["decodable"] = True
                info["media_info"] = media_info.to_dict()
            else:
                info["decodable"] = False
        return info

    def open_containing_folder(self, artifact_path: str) -> bool:
        """打开文件所在目录。"""
        import os
        import subprocess

        p = Path(artifact_path)
        if not p.exists():
            return False
        folder = str(p.parent if p.is_file() else p)
        try:
            # 用参数列表调用，避免 shell=True 带来的命令拼接与注入风险
            subprocess.Popen(["explorer", folder])
            return True
        except Exception as exc:
            note_swallowed("app/application/artifact_service.py:open_containing_folder",
                           exc, level="warning")
            return False

    def delete_artifact(self, artifact_path: str, confirm: bool = False) -> bool:
        """删除成果文件（需确认，避免误删）。"""
        if not confirm:
            return False
        p = Path(artifact_path)
        if not p.exists():
            return False
        try:
            if p.is_file():
                p.unlink()
            return True
        except Exception:
            return False

    def register_artifact(
        self,
        project: Project,
        output_path: str,
        source_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """将处理结果登记为项目成果。"""
        p = Path(output_path)
        if not p.exists():
            return {"registered": False, "reason": "输出文件不存在"}
        media_info = media_probe(str(p))
        media_dict = media_info.to_dict() if media_info is not None else {}
        record = {
            "path": str(p),
            "name": p.name,
            "type": self._classify_file(p),
            "size": p.stat().st_size,
            "project_id": project.id,
            "project_name": project.name,
            "source_info": source_info or {},
            "media_info": media_dict,
        }
        # 记录到项目 meta 或成果清单（这里写入 outputs 下的 artifact_index.json）
        index_file = project.outputs_dir / "artifact_index.json"
        index: list[dict[str, Any]] = []
        if index_file.exists():
            import json
            try:
                loaded = json.loads(index_file.read_text("utf-8"))
                if not isinstance(loaded, list):
                    return {"registered": False, "reason": "成果索引格式无效，未覆盖原索引"}
                index = loaded
            except Exception as exc:
                return {"registered": False, "reason": f"成果索引读取失败：{exc}"}
        index.append(record)
        try:
            import json
            index_file.parent.mkdir(parents=True, exist_ok=True)
            temp_file = index_file.with_suffix(index_file.suffix + ".tmp")
            temp_file.write_text(json.dumps(index, ensure_ascii=False, indent=2), "utf-8")
            temp_file.replace(index_file)
        except Exception as exc:
            try:
                temp_file.unlink(missing_ok=True)
            except Exception:
                pass
            return {"registered": False, "reason": f"成果索引写入失败：{exc}", "record": record}
        return {"registered": True, "record": record}
