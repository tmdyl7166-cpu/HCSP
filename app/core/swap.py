"""换脸推理引擎：人脸对齐 → 特征提取 → 换脸 → 融合贴回 → 可选修复。

实现依据（均已在本机实测验证）：
- 人脸定位：YuNet（5 点关键点，顺序与 ArcFace 模板一致）
- 人脸特征：arcface_w600k_r50，输入 112×112 RGB，按 (x/127.5-1) 归一化，输出 512 维后做 L2 归一化
- 换脸：inswapper_128，输入 target 128×128 RGB(0..1) 与 source 512 维；
  关键点必须先用模型内置的 emap 矩阵（最后一个 initializer，512×512）投影并重新归一化，
  否则身份几乎不生效（实测：不投影时余弦相似度≈0，投影后可用）
- 修复：gfpgan_1.4，输入 512×512 RGB(-1..1)，输出同量纲，需 *0.5+0.5 还原

画质升级（v4.6）：
- 像素增强（pixel boost）：把脸裁到 ``swap_pixel_boost`` 指定边长，再按模型原生尺寸
  切块分别推理并拼回。inswapper 128 切成 2×2/4×4 后细节显著提升；
- 模型族适配：``app/core/swap_models.py`` 描述 inswapper / hyperswap / alphaface 的
  模板、归一化与 source 输入形式，换 256 模型不需要改算法；
- 修复默认值：离线链路可按 ``swap_restore_strength`` 真正启用 GFPGAN。
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from threading import Lock, RLock
from time import perf_counter

import numpy as np

from . import (face_parsing, illumination_match, landmarker, models, model_specs,
               occlusion, parsing_mask_cache, restore_models, scheduler, swap_models)
from .model_manager import _ensure_ort, manager as model_manager
from .paths import MODELS_DIR
from .performance_monitor import FrameMetric, ProcessingMode, monitor as perf_monitor
from .settings import quality_ops_flags, settings
from .error_log import note_swallowed

# ArcFace 标准 5 点模板（112 版）；128 裁剪时按 128/112 缩放并整体右移 8px（insightface 约定）
_ARCFACE_DST = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                         [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)
# FFHQ 512 模板（GFPGAN 使用）
_FFHQ_DST = np.array([[0.37691676, 0.46864664], [0.62285697, 0.46912813],
                      [0.50123859, 0.61331904], [0.39308822, 0.72541100],
                      [0.61150205, 0.72490465]], np.float32)

EMAP_PATH = MODELS_DIR / "inswapper_emap.npy"


def _ensure_runtime() -> None:
    """部分 Windows 环境缺少 VC++ 运行库，先加载 Qt 自带的运行库再导入 onnxruntime。"""
    try:
        import PySide6.QtCore  # noqa: F401
    except Exception as exc:
        note_swallowed('app/core/swap.py:52 _ensure_runtime', exc)


_TILE_POOL_LOCK = Lock()
_TILE_POOL: ThreadPoolExecutor | None = None
_TILE_POOL_WORKERS = 0


def _get_tile_pool(workers: int) -> ThreadPoolExecutor:
    """模块级复用线程池，避免每帧每脸创建/销毁 OS 线程。"""
    global _TILE_POOL, _TILE_POOL_WORKERS
    with _TILE_POOL_LOCK:
        if _TILE_POOL is None or _TILE_POOL_WORKERS != workers:
            if _TILE_POOL is not None:
                _TILE_POOL.shutdown(wait=False)
            _TILE_POOL = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="tile-ort")
            _TILE_POOL_WORKERS = workers
        return _TILE_POOL


def _template_points(template: str, size: int) -> np.ndarray:
    """按模板名返回目标对齐点（单位：像素）。

    - ``arcface_128``：ArcFace 112 模板按 128 的比例缩放并整体右移 8px；
      与本工程既有的 inswapper 对齐方式完全一致（已在 v4.4 基线实测）；
    - ``ffhq_512``：FFHQ 归一化模板 × 边长（GFPGAN / UniFace 使用）。
    """
    if template == swap_models.TEMPLATE_FFHQ_512:
        return _FFHQ_DST * float(size)
    return _dst_points(size)


def _dst_points(size: int) -> np.ndarray:
    if size % 128 == 0:
        ratio = size / 128.0
        d = _ARCFACE_DST * ratio
        d[:, 0] += 8.0 * ratio
        return d
    return _ARCFACE_DST * (size / 112.0)


def _pixel_boost(spec: swap_models.SwapModelSpec, mode: "ProcessingMode | str | None" = None) -> int:
    """决定像素增强边长：实时不增强（保帧率），离线按设置/设备能力自动。

    返回值一定是模型尺寸的整数倍；``0`` 表示只用模型原生分辨率。

    优先级：用户显式设置 > 实时（原生尺寸）> ``swap_boost_auto`` 设备建议
    > 模型默认档。CPU 机器上 ``get_recommended_boost()`` 会给 256 上限，
    避免 512/768 把单帧耗时翻倍（这是“执行中卡顿”的主要来源之一）。
    """
    selected = ProcessingMode.normalize(mode or ProcessingMode.OFFLINE)
    # 画质设置统一由 settings.get_effective_boost() 提供，避免多处读键不一致
    raw = settings.get_effective_boost(selected.value)
    if raw > 0:
        boost = raw
    elif selected is ProcessingMode.REALTIME:
        boost = spec.size
    elif bool(settings.get("swap_boost_auto", True)):
        boost = max(spec.size, settings.get_recommended_boost())
    else:
        boost = spec.default_boost or spec.size
    if boost < spec.size:
        boost = spec.size
    blocks = max(1, boost // spec.size)
    # 单脸最多 4×4 块：再多在 CPU 上只会把任务拖慢，画质收益递减。
    blocks = min(blocks, 4)
    return blocks * spec.size


def _implode_tiles(crop: np.ndarray, size: int) -> list[np.ndarray]:
    """把对齐后的脸做 pixel-unshuffle，拆成 ``size`` 见方的子图列表。

    与 FaceFusion ``implode_pixel_boost`` 完全一致（numpy 同构）：
    裁切图按 (size, n, size, n, 3) 重排，第 (a,b) 张子图是**隔行隔列**采样出的
    整张脸（相位不同），而不是把脸切成象限——这一点直接决定身份是否保住。
    """
    h, w = crop.shape[:2]
    n = max(1, min(h // size, w // size))
    if n == 1:
        return [crop]
    tiles = crop.reshape(size, n, size, n, 3)
    tiles = tiles.transpose(1, 3, 0, 2, 4).reshape(n * n, size, size, 3)
    return list(tiles)


def _explode_tiles(tiles: list[np.ndarray], size: int) -> np.ndarray:
    """pixel-shuffle 还原：把 n×n 张子图拼回 (size*n)² 的高分辨率脸。"""
    n = max(1, int(round(len(tiles) ** 0.5)))
    if n == 1:
        return tiles[0]
    stacked = np.stack(tiles).reshape(n, n, size, size, 3)
    return stacked.transpose(2, 0, 3, 1, 4).reshape(size * n, size * n, 3)


def _postprocess_restore(out: np.ndarray, spec: "restore_models.RestoreModelSpec") -> np.ndarray:
    """修复模型输出 CHW（-1..1 量纲）→ BGR uint8。"""
    x = out.transpose(1, 2, 0).astype(np.float32)
    mean = np.asarray(spec.mean, np.float32)
    std = np.asarray(spec.std, np.float32)
    x = np.clip(x * std + mean, 0.0, 1.0)
    return (x[:, :, ::-1] * 255.0).astype(np.uint8)


def _prepare_tile(tile: np.ndarray, spec: swap_models.SwapModelSpec) -> np.ndarray:
    """BGR uint8 → RGB float32 NCHW，并按模型 mean/std 归一化。"""
    import cv2
    x = cv2.cvtColor(tile, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    mean = np.asarray(spec.mean, np.float32)
    std = np.asarray(spec.std, np.float32)
    x = (x - mean) / std
    return x.transpose(2, 0, 1)[None]


def _postprocess_tile(out: np.ndarray, spec: swap_models.SwapModelSpec) -> np.ndarray:
    """模型输出 CHW → BGR uint8（hyperswap 需要 *std+mean 还原）。"""
    x = out.transpose(1, 2, 0).astype(np.float32)
    mean = np.asarray(spec.mean, np.float32)
    std = np.asarray(spec.std, np.float32)
    x = np.clip(x * std + mean, 0.0, 1.0)
    return (x[:, :, ::-1] * 255.0).astype(np.uint8)


@dataclass
class EngineStatus:
    backend: str = "none"        # inswapper | passthrough | none
    swap_ready: bool = False
    device: str = "CPU"
    provider: str = ""
    reason: str = ""
    detail: str = ""

    @property
    def label(self) -> str:
        if self.swap_ready:
            return f"换脸引擎就绪 · {self.device}"
        return "换脸暂不可用"


@dataclass
class DetectedFace:
    box: tuple[float, float, float, float]     # x, y, w, h
    landmark: np.ndarray                       # 5×2
    score: float = 0.0

    @property
    def area(self) -> float:
        return self.box[2] * self.box[3]

    @property
    def center(self) -> tuple[float, float]:
        return self.box[0] + self.box[2] / 2, self.box[1] + self.box[3] / 2


@dataclass
class SourceFace:
    latent: np.ndarray            # 已做 emap 投影并归一化的 512 维（inswapper 用）
    box: tuple[float, float, float, float] = (0, 0, 0, 0)
    preview: np.ndarray | None = field(default=None, repr=False)
    raw: np.ndarray | None = field(default=None, repr=False)     # 未归一化 ArcFace（alphaface 用）
    normed: np.ndarray | None = field(default=None, repr=False)   # L2 归一化 ArcFace（hyperswap 用）

    def embedding_for(self, kind: str) -> np.ndarray:
        """按模型族返回 512 维 source 输入。"""
        if kind == "emap":
            return self.latent
        if kind == "normed":
            return self.normed if self.normed is not None else self.latent
        if kind == "raw":
            return self.raw if self.raw is not None else self.latent
        raise ValueError(f"不支持的 source 形式：{kind}")


class SwapEngine:
    """真实换脸引擎。首次调用时才加载模型，界面启动不受影响。"""

    def __init__(self) -> None:
        self._lock = Lock()
        self._run_lock = RLock()      # 保护 inswapper/arcface 推理（可写共享状态）
        self._detect_lock = Lock()    # 保护 YuNet 检测（只读，与推理分离，避免实时/离线互相阻塞）
        self._det = None
        self._sessions: dict[str, object] = {}
        # v6.2.1：按任务临时覆盖修复模型版本（None=跟随全局 active 版本）
        self._restore_version: str | None = None
        self._emap: np.ndarray | None = None
        self._source_cache: dict[str, SourceFace] = {}
        self._last_error = ""
        self._manager_generation = -1
        self._io_cache: dict[int, list[str]] = {}
        self._frame_counter = 0
        self.monitor = perf_monitor
        self.monitor.enabled = bool(settings.get("perf_monitor", True))
        self.mode = ProcessingMode.OFFLINE
        self.last_swap_info: dict = {}
        self._last_restore_error = ""
        self.status: EngineStatus = self._probe()
        self._occlusion_gate_enabled = bool(settings.get("occlusion_gate_enabled", True))
        self._occlusion_threshold = float(settings.get("occlusion_threshold", 0.45))
        self._occlusion_skip_count = 0
        self._identity_guard_enabled = bool(settings.get("identity_guard_enabled", True))
        self._identity_fallback_enabled = bool(settings.get("identity_fallback_enabled", True))
        self._identity_sim_threshold = float(settings.get("identity_sim_threshold", 0.35))
        self._identity_fallback_count = 0
        self._identity_sim_mean = 1.0
        # v6.1：人脸解析遮罩（保护头发/眼镜）与关键点姿态分析
        self._face_parsing_enabled = bool(settings.get("swap_face_parsing", True))

    def set_restore_version(self, version: str | None) -> None:
        """v6.2.1：按任务临时指定修复模型版本（None=跟随全局 active 版本）。

        调度器在单次任务里按清晰度选择 CodeFormer/GFPGAN 时调用；不修改
        versions.json 的全局选择，任务结束由调用方恢复 None。
        """
        with self._lock:
            self._restore_version = str(version) if version else None
        self._sessions.pop("gfpgan", None)

    def set_quality_modules(self, face_parsing_enabled: bool | None = None) -> None:
        """运行期切换 v6.1 画质模块（设置页“应用画质设置”调用）。"""
        if face_parsing_enabled is not None:
            self._face_parsing_enabled = bool(face_parsing_enabled)

    def set_occlusion_gate(self, enabled: bool = True, threshold: float = 0.45) -> None:
        """开关与阈值：遮挡严重时跳过换脸，避免口罩/手/头发被贴上换脸贴图。"""
        self._occlusion_gate_enabled = bool(enabled)
        self._occlusion_threshold = max(0.0, min(1.0, float(threshold)))

    @property
    def occlusion_skip_count(self) -> int:
        return self._occlusion_skip_count

    @property
    def identity_fallback_count(self) -> int:
        return self._identity_fallback_count

    @property
    def identity_sim_mean(self) -> float:
        return round(self._identity_sim_mean, 4)

    def set_identity_guard(self, enabled: bool = True, fallback: bool = True,
                           threshold: float | None = None) -> None:
        """身份一致性校验开关：低于阈值且无遮挡时标记疑似身份丢失；默认回退原帧。

        ``threshold=None`` 表示沿用设置项 ``identity_sim_threshold``（单一事实来源），
        避免与 ``__init__`` 的默认值出现两套口径（旧签名默认 0.55，与设置默认 0.35 冲突）。
        """
        self._identity_guard_enabled = bool(enabled)
        self._identity_fallback_enabled = bool(fallback)
        if threshold is None:
            threshold = float(settings.get("identity_sim_threshold", 0.35) or 0.35)
        self._identity_sim_threshold = max(0.0, min(1.0, float(threshold)))

    def _identity_guard(self, output_frame: np.ndarray, lm: np.ndarray,
                        source_latent: np.ndarray,
                        occlusion_score: float = 0.0) -> dict:
        """多因子身份一致性判定。

        不使用固定阈值一票否决：结合相似度、对齐是否成功、遮挡分、关键点置信度。
        返回 {"similarity": float, "passed": bool, "reason": str}
        """
        result = {"similarity": 1.0, "passed": True, "reason": "identity_ok"}
        if not self._identity_guard_enabled:
            return result
        import cv2
        try:
            # 对输出帧中的人脸区域再次对齐到 112×112，提取 ArcFace embedding
            crop112, mat = self._align(output_frame, lm, 112)
            if crop112 is None or mat is None:
                return {"similarity": 0.0, "passed": False,
                        "reason": "align_failed"}
            emb = self._embedding(crop112)
            # 原始 ArcFace 余弦相似度（-1~1，与 app/core/identity.py 保持一致）
            # 修复：不再用 (cos+1)/2 压缩，避免无关人脸（cos=0.10）被映成 0.55 误放行。
            sim = float(np.dot(emb, source_latent.reshape(-1)) /
                        (np.linalg.norm(emb) * np.linalg.norm(source_latent) + 1e-9))
            sim = max(-1.0, min(1.0, sim))

            # 多因子判定：相似度低 + 无严重遮挡 + 对齐成功 → 疑似身份丢失
            passed = True
            reasons = []
            if sim < self._identity_sim_threshold:
                if occlusion_score < 0.30:  # 无严重遮挡，低相似度更可疑
                    passed = False
                    reasons.append(f"cos={sim:.2f}<{self._identity_sim_threshold:.2f}")
                else:
                    reasons.append(f"cos={sim:.2f}低但有遮挡(抑制误报)")

            if passed:
                result["similarity"] = sim
                result["passed"] = True
                result["reason"] = "; ".join(reasons) if reasons else "identity_ok"
            else:
                result["similarity"] = sim
                result["passed"] = False
                result["reason"] = "; ".join(reasons)
        except Exception as exc:
            result = {"similarity": 0.0, "passed": False,
                      "reason": f"guard_error:{type(exc).__name__}"}
        return result

    # ---------- 状态 ----------
    def active_spec(self) -> swap_models.SwapModelSpec | None:
        """当前换脸模型族的推理规格；判断不出来时返回 None。"""
        return model_specs.active_swap_spec()

    def _probe(self) -> EngineStatus:
        st = EngineStatus()
        _ensure_runtime()
        try:
            ort = _ensure_ort()
        except Exception as exc:
            st.backend = "passthrough"
            st.reason = "AI 运算组件无法加载"
            detail = str(exc).strip().splitlines()
            st.detail = (f"{detail[-1] if detail else ''}。"
                         "请在「设置」里点“修复安装”，通常缺 VC++ 运行库。")
            return st

        providers = list(ort.get_available_providers())
        st.provider = ",".join(providers)
        st.device = "显卡加速" if "CUDAExecutionProvider" in providers else "CPU"
        missing = models.missing_required()
        if missing:
            st.backend = "passthrough"
            st.reason = "换脸模型未安装"
            st.detail = ("缺少：" + "、".join(m.name for m in missing) +
                         f"（约 {models.total_missing_mb():.0f} MB）。"
                         "到「设置 → 模型管理」点“检查随包模型”；仍缺失请重新运行安装程序修复。")
            return st
        spec = self.active_spec()
        if spec is None:
            st.backend = "passthrough"
            st.reason = "换脸模型无法识别"
            st.detail = ("当前换脸模型文件不在已适配的模型族里。已支持："
                         + "、".join(swap_models.supported_keys())
                         + "。请在「设置 → 模型管理」里切回官方模型，"
                           "或在该版本的 versions.json 条目里补 \"family\" 字段。")
            return st
        if not spec.supported:
            st.backend = "passthrough"
            st.reason = "换脸模型类型暂不支持"
            st.detail = f"{spec.display}：{spec.reason}"
            return st
        if spec.source_kind == "emap" and not EMAP_PATH.exists():
            st.backend = "passthrough"
            st.reason = "模型需要重新整理"
            st.detail = "缺少特征映射文件。请到「设置 → 模型管理」点“修复模型”。"
            return st

        st.backend = "inswapper"
        st.swap_ready = True
        st.reason = "换脸已就绪"
        try:
            sw_ver = model_manager.current("inswapper") or "v1"
        except Exception:
            sw_ver = "v1"
        boost = _pixel_boost(spec, ProcessingMode.OFFLINE)
        st.detail = (f"使用 {spec.display}（{spec.size}px，离线像素增强 {boost}px），"
                     f"版本 {sw_ver}，运算设备：{st.device}。")
        return st

    def refresh(self) -> EngineStatus:
        self.status = self._probe()
        return self.status

    def swap_model(self, key: str, new_version: str) -> dict:
        """在线热更换模型；失败保持旧版本，推理异常由 manager 自动回滚。"""
        with self._run_lock:
            res = model_manager.swap_model(key, new_version)
            if res.get("ok"):
                # 检测器、来源特征缓存都依赖具体模型版本，切换后必须失效
                if key == "yunet":
                    self._det = None
                if key in ("arcface", "inswapper"):
                    self._source_cache.clear()
                # 热更换后清空输入名缓存并同步代数，避免旧 Session 的输入名残留
                self._io_cache.clear()
                self._manager_generation = model_manager.generation
                if key in ("arcface", "inswapper", "gfpgan"):
                    try:
                        if key == "gfpgan":
                            self._restore_version = None
                        self._sessions[key] = model_manager.session(key)
                    except Exception as exc:
                        note_swallowed('app/core/swap.py:429 SwapEngine.swap_model', exc)
                self.status = self._probe()
            return res

    # ---------- 加载 ----------
    def _options(self):
        # 保留此入口兼容旧调用；真正参数统一由 ModelManager 管理，避免两套 ORT 配置漂移。
        return model_manager._options()

    def _session(self, key: str, path: Path | None = None, *,
                 version: str | None = None):
        """会话由 ModelManager 统一缓存；path 只作旧调用点的兼容参数。

        ``self._sessions`` 仅保留“哪些模型已加载”的兼容标记，不再作为独立缓存：
        每次仍从 ModelManager 取指定版本（默认 active）的会话。检测到代数变化时，
        先清空输入名缓存，避免热更换后按旧 Session 的输入名喂数据。
        """
        if model_manager.generation != self._manager_generation:
            self._io_cache.clear()
            self._manager_generation = model_manager.generation
        sess = model_manager.session(key, version)
        self._sessions[key] = sess
        return sess

    def _io_names(self, sess) -> list[str]:
        """缓存 ORT 会话的输入名。

        名字在会话生命周期内固定，但 ``sess.get_inputs()`` 每次都要跨 pybind 边界，
        逐块/逐帧调用纯属浪费；缓存按会话对象区分，热换模型后由代数变化清空。
        """
        cache = self._io_cache
        key = id(sess)
        names = cache.get(key)
        if names is None:
            names = [str(i.name) for i in sess.get_inputs()]
            if len(cache) > 8:          # 热换模型会换会话，别让旧键无限堆积
                cache.clear()
            cache[key] = names
        return names

    @property
    def detector(self):
        if self._det is None:
            import cv2
            path = model_manager.active_path("yunet")
            if not path or not path.exists():
                path = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
            self._det = cv2.FaceDetectorYN.create(
                str(path), "", (320, 320), 0.6, 0.3, 5000)
        return self._det

    def _load_emap(self) -> np.ndarray:
        if self._emap is None:
            self._emap = np.load(str(EMAP_PATH)).astype(np.float32)
        return self._emap

    def release_sessions(self) -> int:
        """释放引擎持有的 Session 引用并让 ModelManager 卸载全部会话。

        用途：跑完一个模型后立刻回收内存（对比测试/长任务前），
        否则旧会话会被引擎字典和 fallback 同时引用，10 GB 机器上会换页。
        v6.2.1：任务间由 JobScheduler 在低内存时自动调用。
        """
        with self._lock:
            count = len(self._sessions)
            self._sessions.clear()
            self._io_cache.clear()
            self._restore_version = None
        model_manager.unload_all()
        return count

    def ensure_loaded(self) -> bool:
        """按需加载全部模型；失败时把原因写进 status.detail。"""
        if model_manager.generation != self._manager_generation:
            # 运行参数/缓存或 active 版本已变化：丢弃旧 Session 引用与输入名缓存，
            # 不能只看字典非空就复用。
            if self._sessions:
                self._sessions.clear()
            self._io_cache.clear()
            self._manager_generation = model_manager.generation
        if (self.status.swap_ready
                and "arcface" in self._sessions and "inswapper" in self._sessions):
            return True
        if not self.status.swap_ready:
            self.status = self._probe()
            if not self.status.swap_ready:
                return False
        with self._lock:
            if "arcface" in self._sessions and "inswapper" in self._sessions:
                return True
            try:
                spec = self.active_spec()
                self._session("arcface", models.item_by_key("arcface").path)
                self._session("inswapper", models.item_by_key("inswapper").path)
                if spec is not None and spec.source_kind == "emap":
                    self._load_emap()
                elif spec is not None:
                    # 非 inswapper 模型不需要映射矩阵；保留旧缓存也不影响正确性。
                    self._emap = None
                self.detector  # 触发 YuNet 加载
                self._manager_generation = model_manager.generation
                label = spec.display if spec else "换脸模型"
                self.status.detail = f"已加载 {label}，运算设备：{self.status.device}。"
                return True
            except Exception as exc:
                self._last_error = str(exc)
                self.status.swap_ready = False
                self.status.backend = "passthrough"
                self.status.reason = "换脸模型加载失败"
                self.status.detail = f"{exc}。可到「设置 → 模型管理」点“修复模型”后重试。"
                return False

    def prewarm(self, include_restore: bool = False) -> bool:
        """实时线程启动前一次性预热；帧循环里不再触发 Session 创建。

        GFPGAN 默认不预热：只有用户开启修复且真正需要时才加载，避免实时链路
        被 340MB 的修复模型拖慢启动。
        """
        ok = self.ensure_loaded()
        if ok and include_restore:
            ver = getattr(self, "_restore_version", None)
            item = models.item_by_key("gfpgan")
            if ver:
                try:
                    path, _digest = model_manager.verify_file("gfpgan", ver)
                except Exception:
                    path = model_manager.active_path("gfpgan", item.path if item else None)
            else:
                path = model_manager.active_path("gfpgan", item.path if item else None)
            if path and path.exists():
                self._session("gfpgan", version=ver)
        return ok

    # ---------- 检测 ----------
    def detect(self, frame: np.ndarray, max_side: int = 1280) -> list[DetectedFace]:
        with self._detect_lock:
            return self._detect_impl(frame, max_side)

    def _detect_impl(self, frame: np.ndarray, max_side: int = 1280) -> list[DetectedFace]:
        import cv2
        if frame is None or frame.size == 0:
            return []
        h, w = frame.shape[:2]
        scale = min(1.0, max_side / max(h, w))
        if scale < 1:
            small = cv2.resize(frame, (int(w * scale), int(h * scale)),
                               interpolation=cv2.INTER_AREA)
        else:
            small = frame
        sh, sw = small.shape[:2]
        self.detector.setInputSize((sw, sh))
        _, faces = self.detector.detect(small)
        if faces is None:
            return []
        out: list[DetectedFace] = []
        for f in faces:
            box = (float(f[0]) / scale, float(f[1]) / scale,
                   float(f[2]) / scale, float(f[3]) / scale)
            lm = (f[4:14].reshape(5, 2) / scale).astype(np.float32)
            out.append(DetectedFace(box, lm, float(f[-1])))
        out.sort(key=lambda d: -d.area)
        return out

    # ---------- 特征 ----------
    def _align(self, frame: np.ndarray, lm: np.ndarray, size: int, dst: np.ndarray | None = None):
        import cv2
        target = dst if dst is not None else _dst_points(size)
        mat, _ = cv2.estimateAffinePartial2D(lm.astype(np.float32),
                                             target.astype(np.float32), method=cv2.LMEDS)
        if mat is None:
            return None, None
        crop = cv2.warpAffine(frame, mat, (size, size), flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_REPLICATE)
        return crop, mat

    def _embedding(self, crop112: np.ndarray, normalize: bool = True) -> np.ndarray:
        with self._run_lock:
            import cv2
            blob = (cv2.cvtColor(crop112, cv2.COLOR_BGR2RGB).astype(np.float32) / 127.5 - 1.0)
            blob = blob.transpose(2, 0, 1)[None]
            sess = self._session("arcface")
            inp_name = self._io_names(sess)[0]
            emb = model_manager.run("arcface", {inp_name: blob})[0][0] \
                .astype(np.float32)
            if not normalize:
                return emb
            return emb / (np.linalg.norm(emb) + 1e-9)

    def _latent(self, normed_emb: np.ndarray) -> np.ndarray:
        latent = normed_emb.reshape(1, -1) @ self._load_emap()
        return latent / (np.linalg.norm(latent) + 1e-9)

    def prepare_source(self, image: np.ndarray | str | Path,
                       box: tuple[float, float, float, float] | None = None) -> SourceFace | None:
        """从来源照片中取一张脸作为身份；box 为空时取画面中最大的脸。"""
        key = ""
        if isinstance(image, (str, Path)):
            from .media import file_fingerprint, imread_unicode
            fp = file_fingerprint(image)
            if fp is None:
                # 文件缺失/不可访问：不复用陈旧缓存，直接判无可用人脸
                return None
            key = f"{fp}|{box}"
            if key in self._source_cache:
                return self._source_cache[key]
            image = imread_unicode(str(image))
            if image is None:
                return None
        if not self.ensure_loaded():
            return None

        faces = self.detect(image)
        if not faces:
            return None
        picked = _pick_face(faces, box, image.shape)
        crop112, _ = self._align(image, picked.landmark, 112)
        if crop112 is None:
            return None
        raw = self._embedding(crop112, normalize=False).reshape(-1)
        normed = raw / (np.linalg.norm(raw) + 1e-9)
        latent = self._latent(normed) if EMAP_PATH.exists() else normed
        face = SourceFace(latent=latent, box=picked.box, preview=crop112,
                          raw=raw, normed=normed)
        if key:
            self._source_cache[key] = face
        return face

    def prepare_source_multi(
            self, images: list[np.ndarray | str | Path],
            boxes: list[tuple[float, float, float, float] | None] | None = None,
    ) -> SourceFace | None:
        """多参考照身份融合：提取多张照片 ArcFace 向量并按检测置信度加权平均。

        显著提升侧脸、跨光照、不同表情下的身份像真度；单张可用时自动退化为单照结果。
        """
        if not images:
            return None
        if not self.ensure_loaded():
            return None
        raws: list[np.ndarray] = []
        weights: list[float] = []
        first_box: tuple[float, float, float, float] = (0, 0, 0, 0)
        first_preview: np.ndarray | None = None
        from .media import imread_unicode
        for idx, item in enumerate(images):
            img = imread_unicode(str(item)) if isinstance(item, (str, Path)) else item
            if img is None:
                continue
            faces = self.detect(img)
            if not faces:
                continue
            box = boxes[idx] if boxes and idx < len(boxes) else None
            picked = _pick_face(faces, box, img.shape)
            crop112, _ = self._align(img, picked.landmark, 112)
            if crop112 is None:
                continue
            raw = self._embedding(crop112, normalize=False).reshape(-1)
            normed = raw / (np.linalg.norm(raw) + 1e-9)
            w = max(0.2, float(getattr(picked, "score", 0.5) or 0.5))
            raws.append(normed)
            weights.append(w)
            if first_preview is None:
                first_box = picked.box
                first_preview = crop112
        if not raws:
            return None
        wt = np.asarray(weights, np.float32)
        wt = wt / max(1e-9, float(wt.sum()))
        merged = np.zeros_like(raws[0], dtype=np.float32)
        for vec, w in zip(raws, wt):
            merged += vec * w
        normed = merged / (np.linalg.norm(merged) + 1e-9)
        latent = self._latent(normed) if EMAP_PATH.exists() else normed
        return SourceFace(latent=latent, box=first_box, preview=first_preview,
                          raw=merged, normed=normed)

    # ---------- 换脸 ----------
    def swap(self, frame: np.ndarray, source: SourceFace,
             targets: list[tuple[float, float, float, float]] | None = None,
             restore: bool = False, color: bool = True,
             feather: float = 0.22,
             only_largest: bool = False,
             faces: list | None = None,
             mode: ProcessingMode | str | None = None,
             queue_wait_ms: float = 0.0,
             frame_index: int | None = None,
             detect_ms: float | None = None,
             track_ms: float | None = None,
             restore_strength: float = 0.0,
             pixel_boost: int | None = None,
             face_parsing: bool | None = None,
             illumination_strength: float | None = None,
             use_landmarker: bool | None = None,
             identity_guard: bool | None = None,
             adaptive_restore: bool | None = None) -> tuple[np.ndarray, int]:
        """对 frame 中的人脸换脸。targets 为空表示画面里所有可用人脸。

        faces 可传入已经检测好的人脸，避免调用方为“按人物筛选”再检测一遍。
        only_largest=True 时只换画面中最大的一张脸（实时场景更快）。
        mode/queue_wait_ms 只用于性能监控，不改变换脸算法。
        restore_strength: GFPGAN 修复强度，0.0=不修复，1.0=全强度。
        pixel_boost: 像素增强边长；None=按设置/模型自动（实时模式不增强）。
        face_parsing: 是否用解析遮罩保护头发/眼镜；None=按设置。
        illumination_strength: LAB 光照匹配强度；None=按设置。
        use_landmarker: 是否做关键点姿态分析；None=按设置。
        """
        started = perf_counter()
        selected_mode = ProcessingMode.normalize(mode or self.mode)
        self._frame_counter += 1
        frame_no = self._frame_counter if frame_index is None else int(frame_index)
        with self._run_lock:
            try:
                out, done = self._swap_impl(frame, source, targets, restore, color, feather,
                                            only_largest, faces,
                                            restore_strength=restore_strength,
                                            pixel_boost=pixel_boost,
                                            mode=selected_mode,
                                            face_parsing=face_parsing,
                                            illumination_strength=illumination_strength,
                                            use_landmarker=use_landmarker,
                                            identity_guard=identity_guard,
                                            adaptive_restore=adaptive_restore)
            except Exception as exc:
                # 实时线程不能被单帧推理异常打断；离线保持抛错，避免静默产出坏结果。
                self._last_error = str(exc)
                if selected_mode is ProcessingMode.REALTIME:
                    out, done = frame, 0
                else:
                    raise
            total_ms = (perf_counter() - started) * 1000.0
            profile = getattr(self, "_last_profile", {}) or {}
            self.last_swap_info = {
                "mode": selected_mode.value,
                "frame_index": frame_no,
                "faces": int(done),
                "restore_skipped": int(profile.get("restore_skipped", 0)),
                "restore_failed": int(profile.get("restore_failed", 0)),
                "occlusion_skipped": int(profile.get("occlusion_skipped", 0)),
                "restore_error": str(getattr(self, "_last_restore_error", "")),
                "restore_strength": round(float(getattr(self, "_restore_strength", 0.0) or 0.0), 4),
                "restore_details": [dict(d) for d in (profile.get("restore_details") or [])],
                "landmarker": str(profile.get("landmarker", "")),
                "pose": dict(profile.get("pose") or {}),
                "parsing": dict(profile.get("parsing") or {}),
                "parsing_cache": dict(profile.get("parsing_cache") or {}),
                "pyramid": dict(profile.get("pyramid") or {}),
                "illumination": dict(profile.get("illumination") or {}),
                "stage_ms": {k: round(float(profile.get(k, 0.0)), 2) for k in
                             ("detect_ms", "track_ms", "align_ms", "swap_ms",
                              "blend_ms", "restore_ms", "parsing_ms")},
                # 画质专项：本帧实际生效的 QO 开关（只增不改，不变量 I5）。
                # 关闭态下值全部等于旧行为，便于 A/B 侧逐项断言“另一侧确实关闭”。
                "quality_ops": quality_ops_flags(),
            }
            self.monitor.record(FrameMetric(
                mode=selected_mode.value,
                task_id=getattr(self.monitor, "task_id", "default"),
                frame_index=frame_no,
                detect_ms=float(profile.get("detect_ms", 0.0) if detect_ms is None else detect_ms),
                track_ms=float(profile.get("track_ms", 0.0) if track_ms is None else track_ms),
                align_ms=float(profile.get("align_ms", 0.0)),
                swap_ms=float(profile.get("swap_ms", 0.0)),
                blend_ms=float(profile.get("blend_ms", 0.0)),
                restore_ms=float(profile.get("restore_ms", 0.0)),
                total_ms=total_ms,
                queue_wait_ms=max(0.0, float(queue_wait_ms)),
                faces=int(done),
                restore_skipped=int(profile.get("restore_skipped", 0)),
                restore_failed=int(profile.get("restore_failed", 0)),
                occlusion_skipped=int(profile.get("occlusion_skipped", 0)),
            ))
            return out, done

    def _swap_impl(self, frame, source, targets, restore, color, feather, only_largest,
                   faces=None, restore_strength: float = 0.0,
                   pixel_boost: int | None = None, mode=None,
                   face_parsing: bool | None = None,
                   illumination_strength: float | None = None,
                   use_landmarker: bool | None = None,
                   identity_guard: bool | None = None,
                   adaptive_restore: bool | None = None):
        profile = {"detect_ms": 0.0, "align_ms": 0.0, "swap_ms": 0.0,
                   "blend_ms": 0.0, "restore_ms": 0.0, "parsing_ms": 0.0,
                   "restore_skipped": 0, "restore_failed": 0,
                   "restore_details": [],
                   "occlusion_skipped": 0, "landmarker": "", "pose": {},
                   "parsing": {}, "illumination": {}, "pyramid": {},
                   "parsing_cache": {"reuse": 0, "parse": 0, "dis_ms": 0.0}}
        self._last_profile = profile
        self._last_restore_error = ""
        self._restore_strength = max(0.0, min(1.0, float(restore_strength or 0.0)))
        if restore and self._restore_strength <= 0.0:
            # v6.1 修复：调用方显式要求修复但没给强度时，不能静默变成“修复 0 强度”。
            cfg = float(settings.get("swap_restore_strength", 0.0) or 0.0)
            self._restore_strength = scheduler.fixed_or_default_strength(cfg)
        parsing_on = self._face_parsing_enabled if face_parsing is None else bool(face_parsing)
        if mode is not None and ProcessingMode.normalize(mode) is ProcessingMode.REALTIME \
                and face_parsing is None:
            # 实时默认关闭解析（避免额外耗时拖慢帧率），可在设置里显式开启
            parsing_on = bool(settings.get("swap_face_parsing_realtime", False))
        lm_on = bool(settings.get("landmarker_backend", "auto")) != "geometry" \
            if use_landmarker is None else bool(use_landmarker)
        if source is None or not self.ensure_loaded():
            return frame, 0
        spec = self.active_spec()
        if spec is None or not spec.supported:
            raise RuntimeError(self.status.detail or "换脸模型不可用")
        if pixel_boost is None:
            boost = _pixel_boost(spec, mode)
        else:
            boost = max(spec.size, (int(pixel_boost) // spec.size) * spec.size)
            boost = min(boost, spec.size * 4)
        t = perf_counter()
        faces = self.detect(frame) if faces is None else faces
        profile["detect_ms"] += (perf_counter() - t) * 1000.0
        if not faces:
            return frame, 0
        if only_largest and not targets:
            faces = [max(faces, key=lambda f: f.area)]
        chosen = [f for f in faces if _match(f.box, targets)] if targets else faces
        chosen = [f for f in chosen if min(f.box[2], f.box[3]) >= 32]
        if not chosen:
            return frame, 0

        out = frame.copy()
        done = 0
        fh, fw = frame.shape[:2]
        for f in chosen:
            # 遮挡质量门禁：单脸只算一次并复用到修复门禁（ROI 内计算）
            occ_checked = False
            occ_score = 0.0
            if self._occlusion_gate_enabled:
                occ = occlusion.analyze_face(
                    out, list(f.box), f.landmark, float(getattr(f, "score", 0.0)))
                occ_checked = True
                occ_score = float(occ.get("score") or 0.0)
                if occ_score >= self._occlusion_threshold:
                    self._occlusion_skip_count += 1
                    profile["occlusion_skipped"] = int(profile.get("occlusion_skipped", 0)) + 1
                    continue
            # 人脸姿态分析（v6.1）：侧脸/大角度会在报告里体现，便于解释质量波动
            if lm_on and not profile.get("pose"):
                try:
                    lres = landmarker.analyze(out, list(f.box), f.landmark,
                                              use_landmarker=True)
                    profile["landmarker"] = lres.get("backend", "")
                    profile["pose"] = dict(lres.get("pose") or {})
                except Exception as exc:
                    note_swallowed('app/core/swap.py:861 SwapEngine._swap_impl', exc)
            # 人脸在原图中的相对占比，用于自适应 feather
            face_ratio = min(f.box[2], f.box[3]) / max(min(fh, fw), 1)
            try:
                res = self._swap_one(out, f.landmark, source, spec, boost, color, feather,
                                     face_ratio=face_ratio, face_parsing=parsing_on,
                                     illumination_strength=illumination_strength,
                                     in_place=True,
                                     track_key=getattr(f, "track_id", None), box=f.box)
            except TypeError as exc:
                # 兼容旧替身/旧调用点：只接受旧参数签名时退回旧调用方式
                if ("face_parsing" in str(exc) or "illumination_strength" in str(exc)
                        or "in_place" in str(exc) or "track_key" in str(exc)
                        or "box" in str(exc)):
                    res = self._swap_one(out, f.landmark, source, spec, boost, color,
                                         feather, face_ratio=face_ratio)
                else:
                    raise
            if res is None:
                continue
            out, times = res
            done += 1
            for k in ("align_ms", "swap_ms", "blend_ms", "parsing_ms"):
                profile[k] += float(times.get(k, 0.0))
            if times.get("parsing"):
                profile["parsing"] = dict(times["parsing"])
            if times.get("illumination"):
                profile["illumination"] = dict(times["illumination"])
            if times.get("pyramid"):
                profile["pyramid"] = dict(times["pyramid"])
            pcache = times.get("parsing") or {}
            if pcache.get("cache") in ("hit_propagated", "hit_same_frame"):
                profile["parsing_cache"]["reuse"] += 1
                profile["parsing_cache"]["dis_ms"] += float(pcache.get("dis_ms") or 0.0)
            elif parsing_on:
                profile["parsing_cache"]["parse"] += 1
            # 身份一致性校验：换脸后再次提取该人脸 embedding，与来源对比
            guard_on = self._identity_guard_enabled if identity_guard is None else (
                self._identity_guard_enabled and bool(identity_guard))
            guard = {"similarity": 1.0, "passed": True, "reason": "identity_guard_disabled"}
            if guard_on:
                guard = self._identity_guard(
                    out, f.landmark,
                    source.normed if source.normed is not None else source.latent,
                    occlusion_score=occ_score)
                sim = float(guard.get("similarity", 1.0))
                # 累加到全局均值（简单滑动）
                self._identity_sim_mean = (self._identity_sim_mean * 0.9 + sim * 0.1)
                if not guard["passed"] and self._identity_fallback_enabled:
                    # 回退：用原始帧的人脸区域覆盖换脸结果，避免花脸（修复边缘裁切偏移）
                    import cv2
                    x, y, bw, bh = [int(v) for v in f.box]
                    x0, y0 = max(0, x), max(0, y)
                    x1, y1 = min(out.shape[1], x + bw), min(out.shape[0], y + bh)
                    if x1 > x0 and y1 > y0 and bw > 0 and bh > 0:
                        mask = np.zeros((y1 - y0, x1 - x0), np.float32)
                        cx = (bw // 2) - (x0 - x)
                        cy = (bh // 2) - (y0 - y)
                        cv2.ellipse(mask, (cx, cy),
                                    (max(1, int(bw * 0.35)), max(1, int(bh * 0.42))),
                                    0, 0, 360, 1.0, -1)
                        mask = cv2.GaussianBlur(mask, (0, 0), max(bw, bh) * 0.1)[..., None]
                        region = out[y0:y1, x0:x1].astype(np.float32)
                        orig = frame[y0:y1, x0:x1].astype(np.float32)
                        out[y0:y1, x0:x1] = (region * (1 - mask) + orig * mask).astype(np.uint8)
                        self._identity_fallback_count += 1
            if restore:
                # 遮挡门禁：复用单脸已算的遮挡分，不再整帧重复跑第二遍
                skip = False
                if bool(settings.get("perf_gfpgan_gate", True)):
                    if not occ_checked:
                        occ = occlusion.analyze_face(
                            out, list(f.box), f.landmark, float(getattr(f, "score", 0.0)))
                        occ_score = float(occ.get("score") or 0.0)
                    if occ_score >= self._occlusion_threshold or occ_score > 0.45:
                        skip = True
                orig_face_sharp = _roi_laplacian_var(frame, f.box)
                swap_face_sharp = _roi_laplacian_var(out, f.box)
                pose_off = scheduler.face_pose_offset_from_lm(f.landmark, f.box)
                pol = scheduler.adaptive_restore_strength(
                    self._restore_strength,
                    face_sharpness=orig_face_sharp,
                    face_size=min(float(f.box[2]), float(f.box[3])),
                    pose_offset=pose_off,
                    occlusion_score=occ_score,
                    apply_cap=False,
                    # 006 修复：显式固定强度（含 restore_strength=0 走默认 0.6）不被自适应静默压到 0.35；
                    # 仅调用方显式传 adaptive_restore=True（如 assistant restore_strength=None 自适应模式）时调制。
                    enabled=bool(adaptive_restore),
                )
                detail = {
                    "box": [round(float(v), 1) for v in f.box[:4]],
                    "strength_requested": round(float(self._restore_strength), 4),
                    "restore_strength": round(float(pol["strength"]), 4),
                    "restore_level": pol["level"],
                    "pose_offset": round(pose_off, 4),
                    "occlusion_score": round(float(occ_score), 4),
                    "sharpness_target_orig": round(float(orig_face_sharp), 2),
                    "sharpness_before": round(float(swap_face_sharp), 2),
                    "sharpness_after": None,
                    "restore_status": "pending",
                    "restore_reason": pol["reason"],
                    "restore_seconds": 0.0,
                    "degraded": False,
                }
                if skip:
                    profile["restore_skipped"] += 1
                    detail["restore_status"] = "skipped_occlusion"
                    detail["degraded"] = True
                    detail["restore_reason"] = f"遮挡分 {occ_score:.2f} 超门禁，跳过恢复保留原纹理"
                elif not pol["run"]:
                    profile["restore_skipped"] += 1
                    detail["restore_status"] = "skipped_policy"
                else:
                    t = perf_counter()
                    try:
                        # 复用原目标人脸保护遮罩（防止修复把眼镜/刘海涂糊）
                        prot = times.get("_protected_mask")
                        try:
                            out = self._restore_one(
                                out, f.landmark, strength=pol["strength"],
                                protected=prot, in_place=True)
                        except TypeError as te:
                            if "protected" in str(te) or "in_place" in str(te):
                                out = self._restore_one(
                                    out, f.landmark, strength=pol["strength"])
                            else:
                                raise
                        detail["restore_seconds"] = round(perf_counter() - t, 4)
                        detail["sharpness_after"] = round(
                            _roi_laplacian_var(out, f.box), 2)
                        detail["restore_status"] = "restored"
                        detail["restore_reason"] = pol["reason"]
                        profile["restore_ms"] += (perf_counter() - t) * 1000.0
                    except Exception as exc:
                        # GFPGAN 显存不足/模型异常时保住已换脸结果，绝不让修复拖垮整帧。
                        detail["restore_seconds"] = round(perf_counter() - t, 4)
                        profile["restore_ms"] += (perf_counter() - t) * 1000.0
                        profile["restore_failed"] += 1
                        self._last_restore_error = f"{type(exc).__name__}: {exc}"
                        detail["restore_status"] = "failed_kept_swap"
                        detail["degraded"] = True
                        detail["error"] = self._last_restore_error
                        detail["restore_reason"] = (
                            f"GFPGAN 恢复异常，降级保留换脸结果：{self._last_restore_error}")
                profile["restore_details"].append(detail)
        return out, done

    def _run_tiles(self, tiles, spec, target_name, source_name, source_input):
        """逐块推理换脸模型；仅在不会过度订阅 CPU 核时使用常驻线程池并行。

        旧实现每帧每脸重建 ThreadPoolExecutor，并与 ORT 内部 intra_op_num_threads
        （上限 6）叠加造成最多 24 线程争抢 4 核。现仅当 ORT 核内线程 <= 2 且
        切块数 > 1 时复用模块级线程池并行。
        """

        def _one(tile):
            feed = {target_name: _prepare_tile(tile, spec), source_name: source_input}
            return model_manager.run("inswapper", feed)[0][0]

        if len(tiles) <= 1 or not bool(settings.get("perf_parallel_tiles", True)):
            return [_one(tile) for tile in tiles]
        intra = int(getattr(model_manager.runtime, "intra_op_threads", 0) or 0)
        if intra <= 0:
            intra = min(6, max(1, os.cpu_count() or 4))
        if intra >= 3 and self.status.device == "CPU":
            return [_one(tile) for tile in tiles]
        workers = min(4, len(tiles), max(1, (os.cpu_count() or 4) // max(1, intra)))
        if workers <= 1:
            return [_one(tile) for tile in tiles]
        pool = _get_tile_pool(workers)
        futures = {pool.submit(_one, tile): i for i, tile in enumerate(tiles)}
        outs: list = [None] * len(tiles)
        for future in as_completed(futures):
            outs[futures[future]] = future.result()
        return outs

    def _swap_one(self, frame, lm, source, spec, boost, color, feather,
                  face_ratio: float | None = None, face_parsing: bool = False,
                  illumination_strength: float | None = None,
                  in_place: bool = False,
                  track_key: int | None = None, box=None):
        """单张脸：对齐到 ``boost`` → 按模型原生尺寸分块推理 → 拼回 → 羽化贴回。

        v6.1+ 关键修复：``parse_source=crop`` 传换脸前的**原目标裁切图**给
        ``face_parsing.protected_mask``，确保检测的是原目标的眼镜/刘海/帽子，
        而不是换脸模型已抹除后的生成脸。
        """
        t = perf_counter()
        template_pts = _template_points(spec.template, boost)
        crop, mat = self._align(frame, lm, boost, template_pts)
        align_ms = (perf_counter() - t) * 1000.0
        if crop is None:
            return None
        source_input = source.embedding_for(spec.source_kind).reshape(1, 512).astype(np.float32)
        sess = self._session("inswapper")
        input_names = self._io_names(sess)
        target_name = "target" if "target" in input_names else input_names[0]
        source_name = "source" if "source" in input_names else input_names[-1]
        tiles = _implode_tiles(crop, spec.size)
        t = perf_counter()
        outs = self._run_tiles(tiles, spec, target_name, source_name, source_input)
        swap_ms = (perf_counter() - t) * 1000.0
        merged = _explode_tiles([_postprocess_tile(o, spec) for o in outs], spec.size)
        grain_strength = float(settings.get("swap_grain_match", 0.18) or 0.0)
        t = perf_counter()
        stats: dict = {}
        blended = _paste_back(frame, merged, mat, boost, feather, color=color,
                              face_ratio=face_ratio, use_parsing=bool(face_parsing),
                              parse_landmarks=template_pts, parse_source=crop,
                              parse_track=track_key, parse_box=box,
                              stats=stats,
                              color_strength=illumination_strength,
                              use_lab=True, in_place=in_place,
                              grain_match=grain_strength)
        blend_ms = (perf_counter() - t) * 1000.0
        parsing_stats = dict(stats.get("parsing") or {})
        illum_stats = dict(stats.get("illumination") or {})
        return blended, {
            "align_ms": align_ms, "swap_ms": swap_ms, "blend_ms": blend_ms,
            "parsing_ms": float(stats.get("parsing_ms", 0.0)),
            "parsing": parsing_stats, "illumination": illum_stats,
            "pyramid": dict(stats.get("pyramid") or {}),
            "_protected_mask": stats.get("_protected_mask"),
            "tiles": len(tiles), "boost": boost}

    def _restore_one(self, frame, lm, strength: float = 1.0,
                     protected: np.ndarray | None = None,
                     in_place: bool = False):
        """单脸 GFPGAN 修复。

        默认 1.0：调用方（``engines/registry._restore``）会再按用户强度做一次混合，
        这里若默认 0 会让整条修复链路“调用成功但画面没变”（v4.5 之前的静默缺陷）。
        """
        with self._run_lock:
            return self._restore_one_impl(frame, lm, strength=strength,
                                          protected=protected, in_place=in_place)

    def restore_spec(self) -> restore_models.RestoreModelSpec | None:
        """当前修复模型族（GFPGAN / CodeFormer / GPEN…）；判断不出来返回 None。

        v6.2.1：若任务临时覆盖了修复模型版本（``_restore_version``），优先按该版本
        的路径/家族识别规格，不改变全局 active 版本。
        """
        ver = getattr(self, "_restore_version", None)
        if ver:
            try:
                entry = model_manager.entry("gfpgan", ver)
                name = Path(str(entry.get("path") or "")).name
                spec = restore_models.spec_for(name, str(entry.get("family") or ""))
                if spec is not None:
                    return spec
            except Exception as exc:
                note_swallowed('app/core/swap.py:1054 SwapEngine.restore_spec', exc)
        return model_specs.active_restore_spec()

    def _restore_one_impl(self, frame, lm, strength: float = 0.0,
                          protected: np.ndarray | None = None,
                          in_place: bool = False):
        """人脸修复：按当前修复模型族对齐、推理、贴回，再按 strength 混合。

        支持 GFPGAN / CodeFormer（额外 weight 输入）/ GPEN，规格见
        ``app/core/restore_models.py``；三种模型共用 FFHQ-512 对齐与 (x-0.5)/0.5 归一化。
        """
        strength = max(0.0, min(1.0, float(strength)))
        if strength <= 0.0:
            return frame
        import cv2
        spec = self.restore_spec()
        if spec is None:
            self._last_restore_error = "修复模型无法识别（可在设置页导入或切回 gfpgan_1.4）"
            return frame
        if not spec.supported:
            self._last_restore_error = spec.reason or "该修复模型暂不支持"
            return frame
        item = models.item_by_key("gfpgan")
        ver = getattr(self, "_restore_version", None)
        if ver:
            try:
                path, _digest = model_manager.verify_file("gfpgan", ver)
            except Exception:
                path = model_manager.active_path("gfpgan", item.path if item else None)
        else:
            path = model_manager.active_path("gfpgan", item.path if item else None)
        if not path or not path.exists():
            return frame
        size = spec.size
        template = _template_points(spec.template, size)
        crop, mat = self._align(frame, lm, size, template)
        if crop is None:
            return frame
        mean = np.asarray(spec.mean, np.float32)
        std = np.asarray(spec.std, np.float32)
        blob = (cv2.cvtColor(crop, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0 - mean) / std
        blob = blob.transpose(2, 0, 1)[None]
        sess = self._session("gfpgan", version=ver)
        names = self._io_names(sess)
        feed = {(names[0] if names else "input"): blob}
        if "input" in names:
            feed = {"input": blob}
        if spec.needs_weight and "weight" in names:
            feed["weight"] = np.array(
                [max(0.0, min(1.0, float(settings.get("restore_fidelity", 0.7) or 0.7)))],
                np.float64)
        out = model_manager.run("gfpgan", feed, version=ver)[0][0]
        fixed = _postprocess_restore(out, spec)
        return _paste_back_restore(frame, fixed, mat, size, template, strength,
                                   protected=protected, color_match_strength=0.35,
                                   in_place=in_place)

    def swap_image(self, image: np.ndarray, source: SourceFace, targets: list | None = None,
                   restore: bool | None = None, color: bool = True,
                   feather: float = 0.22,
                   restore_strength: float | None = None) -> tuple[np.ndarray, int]:
        """图片换脸便捷入口。

        restore_strength 未显式给出时取设置里的 ``swap_restore_strength``；
        如果显式要求 ``restore=True`` 而设置是 0，按 0.6 执行——请求修复却什么都不做
        比“用中等强度修一下”更容易误导用户（v4.5 之前正是这样静默失效）。
        """
        if restore is None:
            restore = bool(settings.get("swap_restore", False))
        if restore_strength is None:
            restore_strength = float(settings.get("swap_restore_strength", 0.0) or 0.0)
            if restore and restore_strength <= 0.0:
                restore_strength = scheduler.RESTORE_DEFAULT_STRENGTH
        return self.swap(image, source, targets, restore=restore, color=color, feather=feather,
                         restore_strength=restore_strength)


def _roi_laplacian_var(image: np.ndarray, box) -> float:
    """人脸框内 Laplacian 方差（避免整帧背景纹理误导清晰度判断）。"""
    import cv2
    try:
        x, y, w, h = [int(round(float(v))) for v in box[:4]]
        x0, y0 = max(0, x), max(0, y)
        x1 = min(image.shape[1], x + max(0, w))
        y1 = min(image.shape[0], y + max(0, h))
        roi = image[y0:y1, x0:x1]
        if roi.size == 0:
            return 0.0
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
        return float(cv2.Laplacian(gray, cv2.CV_64F).var())
    except Exception:
        return 0.0


def _pick_face(faces: list[DetectedFace],
               box: tuple[float, float, float, float] | None,
               shape) -> DetectedFace:
    if not box:
        return faces[0]
    h, w = shape[:2]
    b = box
    if max(b) <= 1.01:                      # 归一化坐标
        b = (b[0] * w, b[1] * h, b[2] * w, b[3] * h)
    cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
    return min(faces, key=lambda f: abs(f.center[0] - cx) + abs(f.center[1] - cy))


def _match(box, targets: list[tuple[float, float, float, float]]) -> bool:
    return any(_iou(box, t) > 0.25 for t in targets)


def _iou(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    return inter / (aw * ah + bw * bh - inter + 1e-9)


def _face_mask(size: int, feather: float, adaptive: bool = True,
               template: np.ndarray | None = None) -> np.ndarray:
    """对齐裁剪范围内的人脸掩膜：内切椭圆 + 自适应羽化。

    adaptive=True 时，根据裁剪尺寸自动调整羽化半径：
    - 小裁剪（如 128×128，对应原图小脸）羽化更弱，保留边缘细节；
    - 大裁剪（如 512×512，对应原图大脸）羽化更强，边缘更自然。

    掩膜只由 (尺寸, 羽化, 自适应) 决定，因此按这三项缓存；``template`` 仅为兼容
    旧调用保留（掩膜与对齐模板无关），传了就跳过缓存以免误命中。
    返回副本，调用方可以随意改写。
    """
    if template is None:
        return _face_mask_cached(int(size), round(float(feather), 4), bool(adaptive)).copy()
    return _face_mask_build(int(size), float(feather), bool(adaptive))


@lru_cache(maxsize=32)
def _face_mask_cached(size: int, feather: float, adaptive: bool) -> np.ndarray:
    return _face_mask_build(size, feather, adaptive)


def _face_mask_build(size: int, feather: float, adaptive: bool) -> np.ndarray:
    import cv2
    mask = np.zeros((size, size), np.float32)
    cx, cy = size * 0.5, size * 0.5
    cv2.ellipse(mask, (int(cx), int(cy)),
                (int(size * 0.40), int(size * 0.46)), 0, 0, 360, 1.0, -1)
    # 自适应羽化：尺寸越小，核越小；size=128 时 feather 系数约 0.35，size=512 时约 0.55
    if adaptive:
        scale = size / 128.0
        feather = feather * (0.35 + 0.20 * min(scale, 1.0))
    k = max(3, int(size * max(0.02, feather * 0.5)) | 1)
    return cv2.GaussianBlur(mask, (k, k), 0)


def _dest_roi(inv: np.ndarray, src_w: int, src_h: int,
              dst_w: int, dst_h: int, margin: int = 2
              ) -> tuple[int, int, int, int] | None:
    """源矩形经 ``inv`` 变换后的目标 ROI（x0, y0, x1, y1），裁到帧内。

    ``margin`` 给双线性插值和边界复制留余量。脸完全落在画面外时返回 None，
    调用方据此跳过这一帧的贴回。
    """
    import cv2
    corners = np.array([[0.0, 0.0], [src_w, 0.0], [src_w, src_h], [0.0, src_h]],
                       np.float32).reshape(-1, 1, 2)
    pts = cv2.transform(corners, np.asarray(inv, np.float64)).reshape(-1, 2)
    x0 = max(0, int(np.floor(pts[:, 0].min())) - margin)
    y0 = max(0, int(np.floor(pts[:, 1].min())) - margin)
    x1 = min(int(dst_w), int(np.ceil(pts[:, 0].max())) + margin)
    y1 = min(int(dst_h), int(np.ceil(pts[:, 1].max())) + margin)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return x0, y0, x1, y1


def _shift_inv(inv: np.ndarray, dx: int, dy: int) -> np.ndarray:
    """把 inv 的目标原点平移到 ROI 左上角，等价于只对 ROI 区域做 warpAffine。"""
    out = np.array(inv, copy=True)
    out[0, 2] -= dx
    out[1, 2] -= dy
    return out


def _match_skin_grain(swapped: np.ndarray, original: np.ndarray,
                      mask_2d: np.ndarray, strength: float) -> np.ndarray:
    """高频皮肤颗粒匹配：估测原目标 ROI 的高频亮度残差并按比例注入，减轻“塑料脸”。"""
    import cv2
    sel = mask_2d > 0.35
    if int(sel.sum()) < 64:
        return swapped
    tgt_y = cv2.cvtColor(original, cv2.COLOR_BGR2GRAY).astype(np.float32)
    src_y = cv2.cvtColor(swapped, cv2.COLOR_BGR2GRAY).astype(np.float32)
    tgt_hp = tgt_y - cv2.GaussianBlur(tgt_y, (5, 5), 1.0)
    src_hp = src_y - cv2.GaussianBlur(src_y, (5, 5), 1.0)
    tgt_std = float(np.std(tgt_hp[sel]))
    src_std = float(np.std(src_hp[sel]))
    delta_std = tgt_std - src_std
    if delta_std <= 0.35:
        return swapped
    # 只注入上限温和的亮度高频残差（确定性使用目标高频噪声，避免帧间闪烁）
    sigma = min(delta_std * strength, 4.5)
    scale = sigma / max(1e-3, tgt_std)
    grain = np.clip(tgt_hp * scale, -8.0, 8.0) * np.clip(mask_2d, 0.0, 1.0)
    out = swapped.astype(np.float32) + grain[..., None]
    return np.clip(out, 0.0, 255.0).astype(np.uint8)


def _pyramid_plan(rw: int, rh: int, force: bool | None = None) -> tuple[bool, int, str]:
    """多尺度融合启用判定：返回（是否启用, 层数, 原因）。

    规则（P4-A 批准口径）：
    - ``force=False`` → 强制单尺度，逐像素等价于 P4-A 之前；
    - ``force=True`` → 视为 ``on``（仍受 ROI 上限与能力判定约束）；
    - ``pyramid_blend=off`` → 不启用，走原单尺度混合；
    - 贴回 ROI 任一边超过 ``pyramid_blend_max_roi``（默认 384）→ 不启用，走原单尺度；
    - OpenCV 缺少金字塔能力 / 适配器不可导入 → 不启用；
    - 其余 ``auto`` / ``on`` 启用。
    """
    if force is False:
        return False, 1, "调用方强制单尺度"
    mode = "on" if force is True else \
        str(settings.get("pyramid_blend", "auto") or "auto").strip().lower()
    if mode in ("off", "false", "0", "no", ""):
        return False, 1, "开关关闭"
    try:
        from .tools.adapters import pyramid_blender as _pyramid_adapter
    except Exception as exc:                     # 适配器缺失：保持原有功能
        note_swallowed("app/core/swap.py:_pyramid_plan:import", exc)
        return False, 1, "适配器不可用"
    if not _pyramid_adapter.available():
        return False, 1, "当前 OpenCV 缺少 pyrDown/pyrUp"
    try:
        max_roi = int(settings.get("pyramid_blend_max_roi", 384) or 384)
    except Exception:
        max_roi = 384
    if max_roi > 0 and max(int(rw), int(rh)) > max_roi:
        return False, 1, f"ROI {rw}x{rh} 超过上限 {max_roi}"
    try:
        levels = max(1, int(settings.get("pyramid_blend_levels", 4) or 4))
    except Exception:
        levels = 4
    return True, levels, f"启用（levels={levels}）"


def _paste_back(frame: np.ndarray, face: np.ndarray, mat: np.ndarray, size: int,
                feather: float, color: bool = True,
                face_ratio: float | None = None,
                use_parsing: bool = False, parse_landmarks=None,
                parse_source: np.ndarray | None = None,
                parse_track: int | None = None,
                parse_box=None,
                stats: dict | None = None,
                color_strength: float | None = None,
                use_lab: bool = False,
                in_place: bool = False,
                grain_match: float = 0.0,
                pyramid: bool | None = None) -> np.ndarray:
    """把 ``size×size`` 的对齐脸图贴回 ``frame``：羽化 + 可选色彩匹配 + 颗粒匹配 + 混合。

    ``parse_source`` 应为换脸前的**原目标对齐裁切图**；缺省时回退到 ``face``。
    ``in_place=True`` 时直接写 ``frame`` 的 ROI 切片（调用方保证已复制原帧），
    避免多人脸场景每张脸分配一次整帧拷贝。
    ``pyramid``：``None`` 按设置判定（``pyramid_blend`` + ROI 上限），
    ``False`` 强制单尺度（逐像素等价于 P4-A 之前），``True`` 在 ROI 上限内强制启用。
    """
    import cv2
    stats = stats if stats is not None else {}
    if face_ratio is not None:
        # face_ratio ≈ 人脸边长 / 画面短边，范围约 0.05–0.4
        feather = feather * (0.6 + 0.8 * min(face_ratio, 0.5))
        feather = max(0.05, min(0.9, feather))
    inv = cv2.invertAffineTransform(mat)
    h, w = frame.shape[:2]
    roi = _dest_roi(inv, size, size, w, h)
    if roi is None:                     # 脸完全在画面外：返回副本，保持“总是新数组”的契约
        return frame if in_place else frame.copy()
    x0, y0, x1, y1 = roi
    rw, rh = x1 - x0, y1 - y0
    inv_roi = _shift_inv(inv, x0, y0)
    base_mask = _face_mask(size, feather)
    mask = base_mask
    if use_parsing:
        t0 = perf_counter()
        try:
            src_for_parse = parse_source if parse_source is not None else face
            # P4-B：先尝试“上一条解析结果 + DIS 光流传播”；未命中再走真实解析
            prot, pinfo = None, {}
            try:
                prot, cinfo = parsing_mask_cache.lookup(
                    parse_track, src_for_parse, parse_box, frame)
            except Exception as exc:
                prot, cinfo = None, {"cache": "miss",
                                     "reason": f"缓存异常：{type(exc).__name__}"}
                note_swallowed("app/core/swap.py:_paste_back:parsing_cache", exc)
            if prot is not None:
                pinfo = dict(cinfo)
                if base_mask is not None:
                    total = float(np.asarray(base_mask, np.float32).sum())
                    occupied = (float((np.asarray(base_mask, np.float32)
                                       * np.clip(prot, 0.0, 1.0)).sum() / total)
                                if total > 1.0 else 0.0)
                    if occupied > 0.55:
                        prot = np.zeros(prot.shape[:2], np.float32)
                        pinfo.update(skipped=True, protected_ratio=round(occupied, 4),
                                     reason="复用遮罩保护面积过高，放弃保护避免整脸不融合")
                    elif occupied < 0.002:
                        prot = np.zeros(prot.shape[:2], np.float32)
                        pinfo.update(skipped=True, protected_ratio=round(occupied, 4),
                                     reason="复用遮罩保护面积过小，按无保护处理")
                    else:
                        pinfo.update(skipped=False, protected_ratio=round(occupied, 4))
            else:
                prot, pinfo = face_parsing.protected_mask(
                    src_for_parse, parse_landmarks, base_mask=base_mask)
                pinfo = dict(pinfo)
                pinfo["cache"] = cinfo.get("cache", "miss")
                if cinfo.get("reason"):
                    pinfo["cache_reason"] = cinfo["reason"]
                if parse_track is not None and not pinfo.get("skipped"):
                    try:
                        parsing_mask_cache.store(
                            parse_track, src_for_parse, prot, parse_box, frame,
                            backend=str(pinfo.get("backend", "")))
                    except Exception as exc:
                        note_swallowed("app/core/swap.py:_paste_back:parsing_store", exc)
            if float(pinfo.get("protected_ratio") or 0.0) > 0.0 \
                    and not pinfo.get("skipped"):
                mask = np.clip(base_mask * (1.0 - prot), 0.0, 1.0)
                k = max(3, int(round(size * 0.006 * 3)) * 2 + 1)
                mask = cv2.GaussianBlur(mask, (k, k), 0)
                stats["_protected_mask"] = prot
            stats["parsing"] = dict(pinfo)
        except Exception as exc:
            stats["parsing"] = {"backend": "error", "skipped": True,
                                "reason": f"{type(exc).__name__}: {exc}"[:120]}
        stats["parsing_ms"] = (perf_counter() - t0) * 1000.0
    warped = cv2.warpAffine(face, inv_roi, (rw, rh), flags=cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REPLICATE)
    alpha = np.clip(cv2.warpAffine(mask, inv_roi, (rw, rh))[..., None], 0, 1)
    base = frame[y0:y1, x0:x1]
    base_f = base.astype(np.float32)
    if color:
        # 局部色彩匹配：仅在人脸 alpha 区域内做色调对齐，背景不干扰
        if color_strength is not None and float(color_strength) <= 0.0:
            pass                     # 调度器判定差异很小：跳过匹配以节省耗时
        else:
            illum_stats: dict = {}
            if use_lab:
                matched = _local_color_match_lab(
                    warped, base_f, alpha[..., 0],
                    stats=illum_stats, strength=color_strength)
                # 平滑混合替代硬阈值 alpha > 0.1，避免过渡圈跳变
                warped = matched
            else:
                matched = _local_color_match(
                    warped, base_f, alpha[..., 0])
                warped = np.where(alpha > 0.1, matched, warped)
            if illum_stats:
                stats["illumination"] = illum_stats
    if grain_match > 0.0:
        warped = _match_skin_grain(warped, base, alpha[..., 0], float(grain_match))
    # P4-A：多尺度（Laplacian 金字塔）混合；任何一步失败/超限/关闭都回到原单尺度
    use_pyramid, pyr_levels, pyr_reason = _pyramid_plan(rw, rh, force=pyramid)
    blended_f: np.ndarray | None = None
    if use_pyramid:
        t_pyr = perf_counter()
        try:
            from .tools.adapters import pyramid_blender as _pyramid_adapter
            m8 = np.clip(alpha[..., 0] * 255.0, 0.0, 255.0).astype(np.uint8)
            blended_f = _pyramid_adapter.blend(
                base, warped, m8, levels=pyr_levels).astype(np.float32)
            stats["pyramid"] = {"backend": "tool", "levels": pyr_levels,
                                "roi": [int(rw), int(rh)], "reason": pyr_reason,
                                "ms": (perf_counter() - t_pyr) * 1000.0}
        except Exception as exc:
            blended_f = None
            note_swallowed("app/core/swap.py:_paste_back:pyramid", exc)
            stats["pyramid"] = {"backend": "fallback", "levels": pyr_levels,
                                "roi": [int(rw), int(rh)],
                                "reason": f"{type(exc).__name__}: {exc}"[:120],
                                "ms": (perf_counter() - t_pyr) * 1000.0}
    if blended_f is None:
        blended = base_f * (1 - alpha) + warped.astype(np.float32) * alpha
        stats.setdefault("pyramid", {"backend": "single", "levels": 1,
                                     "roi": [int(rw), int(rh)], "reason": pyr_reason})
    else:
        blended = blended_f
    out = frame if in_place else frame.copy()
    out[y0:y1, x0:x1] = blended.clip(0, 255).astype(np.uint8)
    return out


def _paste_back_restore(frame: np.ndarray, fixed: np.ndarray, mat: np.ndarray,
                        size: int, template: np.ndarray | None,
                        strength: float,
                        protected: np.ndarray | None = None,
                        color_match_strength: float = 0.0,
                        in_place: bool = False) -> np.ndarray:
    """修复结果贴回：同为 ROI 运算，可选保护遮罩 + 轻量 LAB 颜色回对齐 + 强度混合。"""
    import cv2
    inv = cv2.invertAffineTransform(mat)
    h, w = frame.shape[:2]
    roi = _dest_roi(inv, size, size, w, h)
    if roi is None:
        return frame
    x0, y0, x1, y1 = roi
    rw, rh = x1 - x0, y1 - y0
    inv_roi = _shift_inv(inv, x0, y0)
    mask = _face_mask(size, 0.18, template=template)
    if protected is not None and getattr(protected, "size", 0) > 0:
        prot = np.asarray(protected, dtype=np.float32)
        if prot.shape[:2] != (size, size):
            prot = cv2.resize(prot, (size, size), interpolation=cv2.INTER_LINEAR)
        mask = np.clip(mask * (1.0 - np.clip(prot, 0.0, 1.0)), 0.0, 1.0)
    warped = cv2.warpAffine(fixed, inv_roi, (rw, rh), flags=cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REPLICATE)
    alpha = np.clip(cv2.warpAffine(mask, inv_roi, (rw, rh))[..., None], 0, 1)
    base = frame[y0:y1, x0:x1]
    base_f = base.astype(np.float32)
    if color_match_strength > 0.0 and illumination_match.enabled():
        try:
            warped, _ = illumination_match.match_local(
                warped, base, alpha[..., 0], strength=float(color_match_strength))
        except Exception as exc:
            note_swallowed('app/core/swap.py:1360 _paste_back_restore', exc)
    gfpgan_result = (base_f * (1 - alpha)
                     + warped.astype(np.float32) * alpha).clip(0, 255).astype(np.uint8)
    # 按强度混合：strength=0 保留换脸结果，strength=1 完全使用修复结果
    blended = (base_f * (1.0 - strength)
               + gfpgan_result.astype(np.float32) * strength)
    out = frame if in_place else frame.copy()
    out[y0:y1, x0:x1] = blended.clip(0, 255).astype(np.uint8)
    return out


def _local_color_match_lab(swapped: np.ndarray, original_crop: np.ndarray,
                           alpha_mask: np.ndarray, stats: dict | None = None,
                           strength: float | None = None) -> np.ndarray:
    """v6.1：LAB 空间肤色/光照匹配（阴影分区协调）；异常回退旧 RGB 实现。"""
    if illumination_match.enabled():
        try:
            matched, info = illumination_match.match_local(
                swapped, original_crop, alpha_mask, strength=strength)
            if stats is not None:
                stats.update(info)
            return matched
        except Exception as exc:
            if stats is not None:
                stats["fallback"] = f"{type(exc).__name__}: {exc}"[:120]
    elif stats is not None:
        stats["fallback"] = "illumination_match_disabled"
    return _local_color_match(swapped, original_crop, alpha_mask)


def _local_color_match(swapped: np.ndarray, original_crop: np.ndarray,
                       alpha_mask: np.ndarray, stats: dict | None = None,
                       strength: float | None = None) -> np.ndarray:
    """局部肤色与光照匹配（旧 RGB 实现；v6.1 作为 LAB 匹配的兼容/回退路径）。

    不匹配背景区域，避免换脸结果的背景色污染原图周边，也避免
    原图背景色“染”进换脸的人脸内部。
    alpha_mask: 0-1 浮点掩膜，与 swapped 同尺寸，表示人脸区域权重。
    """
    out = swapped.astype(np.float32)
    src = original_crop.astype(np.float32)
    mask = np.asarray(alpha_mask, dtype=np.float32)
    if mask.ndim == 2:
        mask = mask[..., None]
    mask = np.clip(mask, 0.0, 1.0)

    # 只在 mask 权重足够的区域内统计 mean/std
    for c in range(3):
        m = mask[..., 0] if mask.ndim == 3 else mask
        w = m.astype(np.float32)
        total_w = w.sum() + 1e-6
        if total_w < 10:  # 掩膜太小，退回到全图匹配
            ma, sa = out[..., c].mean(), out[..., c].std() + 1e-6
            mb, sb = src[..., c].mean(), src[..., c].std() + 1e-6
            out[..., c] = (out[..., c] - ma) * (sb / sa) + mb
            continue
        # 加权均值/标准差（仅在人脸区域内）
        ma = (out[..., c] * w).sum() / total_w
        sa = np.sqrt(((out[..., c] - ma) ** 2 * w).sum() / total_w) + 1e-6
        mb = (src[..., c] * w).sum() / total_w
        sb = np.sqrt(((src[..., c] - mb) ** 2 * w).sum() / total_w) + 1e-6
        # 只在人脸区域应用变换；边缘用 alpha 混合，避免硬边界
        matched = (out[..., c] - ma) * (sb / sa) + mb
        out[..., c] = out[..., c] * (1.0 - w) + matched * w
    return out.clip(0, 255).astype(np.uint8)
