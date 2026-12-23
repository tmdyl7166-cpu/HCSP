"""模型能力注册表（ModelCapabilityRegistry）。

登记各模型的能力、设备需求、性能特征，用于自动模型选择和
设备适配。支持按设备能力（CPU/GPU、显存、并行度）自动降级。

设计原则：
- 每个模型登记其家族、输入尺寸、显存需求、推理耗时（CPU/GPU）；
- 根据当前设备能力自动推荐合适的模型和参数；
- 不直接加载模型，只提供元数据；模型加载由 model_manager 完成；
- 支持模型族间的自动降级（如 GFPGAN -> CodeFormer -> USM）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "ModelCapability",
    "DeviceProfile",
    "ModelCapabilityRegistry",
    "get_model_registry",
]


@dataclass
class ModelCapability:
    """单个模型的能力元数据。"""
    key: str                         # 模型标识键（如 "gfpgan_1.4"）
    family: str                      # 模型家族：inswapper | arcface | yunet | gfpgan | codeformer | gpen | ...
    display: str                     # 人类可读名称
    input_size: int                  # 单次推理输入边长（像素）
    vram_mb: float                   # 预估显存占用（MB）
    cpu_ms_per_call: float           # CPU 上单次推理预估耗时（毫秒）
    gpu_ms_per_call: float           # GPU 上单次推理预估耗时（毫秒）
    supports_batch: bool = False     # 是否支持批量推理
    supports_temporal: bool = False  # 是否支持时间一致性处理
    quality_tier: str = "medium"     # high | medium | low
    identity_preservation: float = 0.8  # 身份保持能力（0~1）
    notes: str = ""                  # 备注
    available: bool = True           # 是否当前可用


@dataclass
class DeviceProfile:
    """设备能力档案。"""
    device_type: str                 # "CPU" | "CUDA" | "auto"
    vram_gb: float = 0.0             # 可用显存（GB）
    cpu_cores: int = 1               # CPU 核心数
    ram_gb: float = 1.0              # 系统内存（GB）
    is_low_end: bool = False         # 是否低端设备（如普通 Windows VM）

    @property
    def recommended_boost(self) -> int:
        """推荐的像素增强边长上限。"""
        if self.is_low_end or self.device_type == "CPU":
            return 256
        if self.vram_gb >= 4.0:
            return 512
        return 256

    @property
    def max_parallel_faces(self) -> int:
        """推荐的最大并行人脸数。"""
        if self.is_low_end or self.device_type == "CPU":
            return 2
        if self.vram_gb >= 4.0:
            return 4
        return 2


# --------------------------------------------------------------------------
# 模型能力数据库
# --------------------------------------------------------------------------

_MODEL_CAPABILITIES: dict[str, ModelCapability] = {
    # 检测模型
    "yunet": ModelCapability(
        key="yunet", family="yunet", display="YuNet 人脸定位",
        input_size=320, vram_mb=50, cpu_ms_per_call=15.0, gpu_ms_per_call=5.0,
        quality_tier="high", identity_preservation=1.0,
        notes="轻量级人脸检测，适合 CPU 实时处理"),
    # 身份特征
    "arcface_w600k_r50": ModelCapability(
        key="arcface_w600k_r50", family="arcface", display="ArcFace w600k_r50",
        input_size=112, vram_mb=150, cpu_ms_per_call=40.0, gpu_ms_per_call=8.0,
        quality_tier="high", identity_preservation=0.95,
        notes="512 维身份特征，用于来源提取和身份验证"),
    # 换脸模型
    "inswapper_128": ModelCapability(
        key="inswapper_128", family="inswapper", display="InSwapper 128",
        input_size=128, vram_mb=300, cpu_ms_per_call=800.0, gpu_ms_per_call=100.0,
        supports_batch=True, quality_tier="high", identity_preservation=0.90,
        notes="核心换脸模型，需要 emap 特征映射文件"),
    "hyperswap_256": ModelCapability(
        key="hyperswap_256", family="inswapper", display="HyperSwap 256",
        input_size=256, vram_mb=600, cpu_ms_per_call=2000.0, gpu_ms_per_call=200.0,
        supports_batch=True, quality_tier="high", identity_preservation=0.92,
        notes="更高分辨率换脸模型，CPU 上较慢"),
    # 修复模型
    "gfpgan_1.4": ModelCapability(
        key="gfpgan_1.4", family="gfpgan", display="GFPGAN 1.4",
        input_size=512, vram_mb=350, cpu_ms_per_call=1500.0, gpu_ms_per_call=200.0,
        quality_tier="high", identity_preservation=0.85,
        notes="人脸修复基线模型，锐化明显"),
    "gfpgan_1.3": ModelCapability(
        key="gfpgan_1.3", family="gfpgan", display="GFPGAN 1.3",
        input_size=512, vram_mb=350, cpu_ms_per_call=1500.0, gpu_ms_per_call=200.0,
        quality_tier="medium", identity_preservation=0.88,
        notes="比 1.4 略保守"),
    "codeformer": ModelCapability(
        key="codeformer", family="codeformer", display="CodeFormer",
        input_size=512, vram_mb=400, cpu_ms_per_call=2000.0, gpu_ms_per_call=300.0,
        quality_tier="high", identity_preservation=0.88,
        notes="五官结构与纹理更强，保真度 weight 可调"),
    "gpen_bfr_512": ModelCapability(
        key="gpen_bfr_512", family="gpen", display="GPEN-BFR 512",
        input_size=512, vram_mb=300, cpu_ms_per_call=1800.0, gpu_ms_per_call=250.0,
        quality_tier="medium", identity_preservation=0.82,
        notes="皮肤质感偏自然，偶有过度平滑"),
    # 超分辨率
    "realesrgan_x2": ModelCapability(
        key="realesrgan_x2", family="upscaler", display="Real-ESRGAN ×2",
        input_size=512, vram_mb=150, cpu_ms_per_call=3000.0, gpu_ms_per_call=100.0,
        quality_tier="high", identity_preservation=1.0,
        notes="通用画面超分辨率，CPU 上极慢"),
    # 解析模型
    "bisenet_face_parsing": ModelCapability(
        key="bisenet_face_parsing", family="parsing", display="BiSeNet 人脸解析",
        input_size=512, vram_mb=100, cpu_ms_per_call=200.0, gpu_ms_per_call=50.0,
        quality_tier="high", identity_preservation=1.0,
        notes="人脸区域语义解析，用于保护头发/眼镜"),
}


class ModelCapabilityRegistry:
    """模型能力注册表。

    提供模型元数据查询、自动模型推荐、设备适配能力。
    """

    def __init__(self) -> None:
        self._capabilities = dict(_MODEL_CAPABILITIES)
        self._device_profile: DeviceProfile | None = None

    # ------------------------------------------------------------------
    # 设备档案
    # ------------------------------------------------------------------

    def set_device_profile(self, profile: DeviceProfile) -> None:
        """设置设备能力档案。"""
        self._device_profile = profile

    def detect_device_profile(self) -> DeviceProfile:
        """自动检测并返回设备能力档案。"""
        if self._device_profile is not None:
            return self._device_profile

        import os
        vram_gb = 0.0
        cpu_cores = os.cpu_count() or 1
        ram_gb = 1.0
        is_low_end = False
        device_type = "CPU"

        try:
            from ..engines import registry as _reg
            st = _reg.engine().status
            provider = str(st.get("provider", ""))
            if "CUDA" in provider.upper():
                device_type = "CUDA"
        except Exception:
            pass

        # 简单的低端设备判断：CPU 核心少且无 GPU
        if cpu_cores <= 4 and device_type == "CPU":
            is_low_end = True

        self._device_profile = DeviceProfile(
            device_type=device_type,
            vram_gb=vram_gb,
            cpu_cores=cpu_cores,
            ram_gb=ram_gb,
            is_low_end=is_low_end,
        )
        return self._device_profile

    # ------------------------------------------------------------------
    # 模型查询
    # ------------------------------------------------------------------

    def get(self, key: str) -> ModelCapability | None:
        """获取模型能力元数据。"""
        return self._capabilities.get(key)

    def list_by_family(self, family: str) -> list[ModelCapability]:
        """按家族列出所有模型。"""
        return [c for c in self._capabilities.values() if c.family == family]

    def available_models(self, family: str | None = None) -> list[ModelCapability]:
        """列出当前可用的模型。"""
        if family:
            return [c for c in self._capabilities.values()
                    if c.family == family and c.available]
        return [c for c in self._capabilities.values() if c.available]

    def set_available(self, key: str, available: bool) -> None:
        """设置模型的可用性。"""
        cap = self._capabilities.get(key)
        if cap:
            cap.available = available

    # ------------------------------------------------------------------
    # 自动推荐
    # ------------------------------------------------------------------

    def recommend_swap_model(self, device_profile: DeviceProfile | None = None,
                             quality_tier: str = "high") -> ModelCapability | None:
        """推荐换脸模型。"""
        profile = device_profile or self.detect_device_profile()
        candidates = self.list_by_family("inswapper")
        if not candidates:
            return None

        # 低端设备优先选 128 版本
        if profile.is_low_end or profile.device_type == "CPU":
            for c in candidates:
                if c.input_size <= 128 and c.available:
                    return c
        # 高端设备可选 256 版本
        for c in candidates:
            if c.available and c.quality_tier == quality_tier:
                return c
        return candidates[0] if candidates else None

    def recommend_restore_model(self, face_sharpness: float,
                                device_profile: DeviceProfile | None = None,
                                prefer_codeformer: bool = False
                                ) -> ModelCapability | None:
        """根据人脸清晰度推荐修复模型。

        - 清晰度 < 20：CodeFormer（更强修复）
        - 清晰度 20-45：GFPGAN 1.4（基线）
        - 否则：不推荐修复（返回 None）
        """
        profile = device_profile or self.detect_device_profile()
        candidates = self.list_by_family("gfpgan") + self.list_by_family("codeformer")
        available = [c for c in candidates if c.available]
        if not available:
            return None

        if face_sharpness < 20:
            # 模糊严重，优先 CodeFormer
            for c in available:
                if c.family == "codeformer":
                    return c
            # 回退 GFPGAN
            for c in available:
                if c.family == "gfpgan":
                    return c
        elif face_sharpness < 45:
            # 中等模糊，GFPGAN
            for c in available:
                if c.family == "gfpgan" and c.key == "gfpgan_1.4":
                    return c
            for c in available:
                if c.family == "gfpgan":
                    return c

        return None

    def recommend_boost_size(self, device_profile: DeviceProfile | None = None) -> int:
        """推荐像素增强边长。"""
        profile = device_profile or self.detect_device_profile()
        return profile.recommended_boost

    def estimate_processing_seconds(self, module: str, model_key: str,
                                    face_count: int = 1,
                                    device_profile: DeviceProfile | None = None
                                    ) -> float:
        """估算单模块处理耗时（秒）。"""
        profile = device_profile or self.detect_device_profile()
        cap = self.get(model_key)
        if not cap:
            return 1.0

        per_call = (cap.cpu_ms_per_call if profile.device_type == "CPU"
                    else cap.gpu_ms_per_call)
        total_ms = per_call * face_count
        # 低端设备额外加成
        if profile.is_low_end:
            total_ms *= 1.5
        return round(total_ms / 1000.0, 2)


# --------------------------------------------------------------------------
# 全局实例

_registry: ModelCapabilityRegistry | None = None


def get_model_registry() -> ModelCapabilityRegistry:
    """获取全局模型能力注册表单例。"""
    global _registry
    if _registry is None:
        _registry = ModelCapabilityRegistry()
    return _registry
