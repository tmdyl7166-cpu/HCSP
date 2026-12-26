"""生成式 AI 服务接口（v6.3.0 §5.3）。

**边界声明（必须严格遵守）**：

- 传统图像处理（人脸检测 / 特征提取 / 换脸 / 修复 / 融合 / 换背景）由
  ``app/core`` 与 ``app/engines`` 提供，**不是**生成式能力；
- 生成式图片 / 生成式视频必须由本接口的某个 ``GenerativeService`` 实现提供；
- 外部服务未配置、本地模型未接入推理后端时，``status()`` 必须如实返回
  ``available=False`` 与中文原因，``generate()`` 必须返回 ``ok=False``，
  **绝不允许**把传统换脸包装成“文生图/文生视频”，也不允许伪造生成成功。

当前实现：
- ``ApiGenerativeService``：复用 ``core.image_ai`` 已激活的云端 API
  （Vidu / Gemini / GPT / Alibaba MaaS），这是仓库里**唯一**已接通真实
  生成能力的路径；
- ``LocalGenerativeService``：对应 ``core.model_download`` 登记的本地
  生成模型（FLUX / Wan）。模型可以下载校验，但本版本尚未接入本地推理后端，
  因此状态明确为“不可用：未接入本地推理后端”，而不是假装能生成。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Capability(str, Enum):
    """生成式能力类型。"""

    IMAGE_GENERATION = "image_generation"
    VIDEO_GENERATION = "video_generation"

    @property
    def label(self) -> str:
        return {"image_generation": "生成式图片",
                "video_generation": "生成式视频"}.get(self.value, self.value)


CAPABILITY_LABELS = {c.value: c.label for c in Capability}


@dataclass
class GenerativeRequest:
    """一次生成请求；``images`` 为参考素材路径（可选）。"""

    capability: str
    prompt: str = ""
    images: list[str] = field(default_factory=list)
    reference_video: str = ""
    params: dict = field(default_factory=dict)
    out_dir: str = ""

    def capability_enum(self) -> Capability | None:
        try:
            return Capability(str(self.capability))
        except Exception:
            return None


@dataclass
class GenerativeResult:
    """生成结果；``ok=False`` 时 ``message`` 必须是可读的中文原因。"""

    ok: bool
    capability: str
    provider: str = ""
    output: str = ""
    message: str = ""
    available: bool = True
    meta: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"ok": bool(self.ok), "capability": self.capability,
                "provider": self.provider, "output": self.output,
                "message": self.message, "available": bool(self.available),
                "meta": dict(self.meta)}


class GenerativeService:
    """生成式服务基类：子类必须实现 ``status`` 与 ``generate``。"""

    id: str = "base"
    name: str = "生成式服务"

    def capabilities(self) -> list[str]:
        return []

    def status(self, capability: str | None = None) -> dict:
        raise NotImplementedError

    def generate(self, request: GenerativeRequest) -> GenerativeResult:
        raise NotImplementedError


class ApiGenerativeService(GenerativeService):
    """云端 API 生成服务：直接复用 ``core.image_ai`` 的激活状态与调用。"""

    id = "cloud_api"
    name = "云端绘图 / 视频 API"

    def capabilities(self) -> list[str]:
        return [Capability.IMAGE_GENERATION.value, Capability.VIDEO_GENERATION.value]

    def _providers(self, capability: str) -> list[Any]:
        from ..core import image_ai

        out = []
        for item in image_ai.api_types():
            if item.provider == "vidu" and capability == Capability.VIDEO_GENERATION.value:
                out.append(item)
            elif item.provider != "vidu" and capability == Capability.IMAGE_GENERATION.value:
                out.append(item)
        return out

    def status(self, capability: str | None = None) -> dict:
        from ..core import image_ai

        target = str(capability or Capability.IMAGE_GENERATION.value)
        providers = self._providers(target)
        ready: list[str] = []
        pending: list[str] = []
        for item in providers:
            try:
                ok, _why = image_ai.readiness(item.key)
            except Exception:
                ok = False
            (ready if ok else pending).append(item.label)
        available = bool(ready)
        label = CAPABILITY_LABELS.get(target, target)
        reason = (f"已就绪：{'、'.join(ready)}" if available
                  else f"未配置可用的{label}服务（需要填写并激活 "
                       f"{'/'.join(p.label for p in providers) or '对应 API'} 的密钥）")
        return {
            "id": self.id, "name": self.name, "capability": target,
            "capability_label": label,
            "available": available, "reason": reason,
            "requirements": ["在设置页填写对应服务商的 API 密钥并点击「激活」",
                             "生成会消耗服务商额度"],
            "ready": ready, "pending": pending,
        }

    def generate(self, request: GenerativeRequest) -> GenerativeResult:
        from ..core import image_ai

        cap = request.capability_enum()
        if cap is None:
            return GenerativeResult(ok=False, capability=str(request.capability),
                                    provider=self.id, available=False,
                                    message=f"未知的生成能力：{request.capability}")
        provider = ""
        chosen = None
        for item in self._providers(cap.value):
            try:
                ok, _why = image_ai.readiness(item.key)
            except Exception:
                ok = False
            if ok:
                chosen, provider = item, item.label
                break
        if chosen is None:
            status = self.status(cap.value)
            return GenerativeResult(ok=False, capability=cap.value, provider=self.id,
                                    available=False, message=status["reason"],
                                    meta={"requirements": status["requirements"]})
        reference = request.images[0] if request.images else ""
        ok, detail = image_ai.generate_api(chosen.key, request.prompt,
                                           request.out_dir or ".", reference=reference)
        if ok:
            return GenerativeResult(ok=True, capability=cap.value, provider=provider,
                                    output=str(detail), message="生成完成",
                                    meta={"api_key": chosen.key})
        return GenerativeResult(ok=False, capability=cap.value, provider=provider,
                                message=str(detail))


class LocalGenerativeService(GenerativeService):
    """本地生成模型（FLUX / Wan）：可下载校验，但本版本未接入推理后端。"""

    id = "local_generative"
    name = "本地生成模型（FLUX / Wan）"

    def capabilities(self) -> list[str]:
        return [Capability.IMAGE_GENERATION.value, Capability.VIDEO_GENERATION.value]

    def status(self, capability: str | None = None) -> dict:
        from ..core import model_download

        target = str(capability or Capability.IMAGE_GENERATION.value)
        installed: list[str] = []
        try:
            for item in model_download.catalog():
                if model_download.is_installed(item.key):
                    installed.append(item.label)
        except Exception:
            installed = []
        reason = ("本地推理后端尚未接入（模型文件可下载校验，但本版本不会执行本地生成）；"
                  "请使用云端 API 或在后续版本启用")
        if not installed:
            reason = ("尚未下载本地生成模型，且本地推理后端尚未接入；"
                      "请到设置页下载模型并使用云端 API 生成")
        return {
            "id": self.id, "name": self.name, "capability": target,
            "capability_label": CAPABILITY_LABELS.get(target, target),
            "available": False, "reason": reason,
            "requirements": ["下载本地生成模型（Models/generation）",
                             "本地推理后端（当前版本未接入）"],
            "installed_models": installed,
        }

    def generate(self, request: GenerativeRequest) -> GenerativeResult:
        info = self.status(request.capability)
        return GenerativeResult(ok=False, capability=str(request.capability),
                                provider=self.id, available=False,
                                message=info["reason"],
                                meta={"installed_models": info.get("installed_models", [])})


_SERVICES: dict[str, GenerativeService] = {}


def register(service: GenerativeService) -> GenerativeService:
    _SERVICES[str(service.id)] = service
    return service


def services() -> list[GenerativeService]:
    if not _SERVICES:
        register(ApiGenerativeService())
        register(LocalGenerativeService())
    return list(_SERVICES.values())


def find(capability: str) -> list[GenerativeService]:
    cap = str(capability or "")
    return [s for s in services() if cap in s.capabilities()]


def status(capability: str | None = None) -> dict:
    """所有服务的能力/可用状态汇总（界面与报告直接展示）。"""
    caps = ([str(capability)] if capability else [c.value for c in Capability])
    out: dict[str, dict] = {}
    for cap in caps:
        rows = []
        for svc in find(cap):
            try:
                rows.append(svc.status(cap))
            except Exception as exc:
                rows.append({"id": svc.id, "name": svc.name, "capability": cap,
                             "capability_label": CAPABILITY_LABELS.get(cap, cap),
                             "available": False, "reason": f"状态检查失败：{exc}",
                             "requirements": []})
        available = [r for r in rows if r.get("available")]
        out[cap] = {
            "capability": cap, "capability_label": CAPABILITY_LABELS.get(cap, cap),
            "available": bool(available),
            "provider": available[0]["id"] if available else "",
            "reason": (available[0].get("reason", "") if available else
                       "；".join(r.get("reason", "") for r in rows
                                 if r.get("reason")) or "没有可用的生成式服务"),
            "services": rows,
        }
    return out[capability] if capability else out


def generate(request: GenerativeRequest) -> GenerativeResult:
    """按能力挑一个可用服务执行；没有可用服务时返回明确不可用（不抛异常）。"""
    cap = request.capability_enum()
    if cap is None:
        return GenerativeResult(ok=False, capability=str(request.capability),
                                provider="", available=False,
                                message=f"未知的生成能力：{request.capability}")
    for svc in find(cap.value):
        info = svc.status(cap.value)
        if not info.get("available"):
            continue
        result = svc.generate(request)
        if result.ok or result.available:
            return result
    info = status(cap.value)
    return GenerativeResult(ok=False, capability=cap.value, provider="",
                            available=False, message=info["reason"],
                            meta={"services": info.get("services", [])})


def describe() -> list[dict]:
    """给界面用的能力清单（中文文案 + 是否可用 + 原因）。"""
    out = []
    for cap, info in status().items():
        out.append({"capability": cap, "label": info["capability_label"],
                    "available": info["available"], "provider": info["provider"],
                    "reason": info["reason"]})
    return out
