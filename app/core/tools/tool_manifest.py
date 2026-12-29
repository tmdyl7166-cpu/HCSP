"""十项可选工具的元数据（唯一事实源）。

修改纪律：
- 下载地址与 SHA256 **只允许在这里改**；UI / 任务 / 安装器 / 门禁一律读这里；
- 不许把地址散落到 model_service / processing_planner / model_center / 独立脚本；
- ``sha256`` 为空表示"尚未由开发者实测锁定"，状态记 ``candidate``；
  ``--release`` 门禁会把未锁定的资产判为失败，禁止带未锁定哈希发货；
- ``license_commercial`` 只表达"是否允许随包分发/自动下载"，不代替法务结论。
"""
from __future__ import annotations

from dataclasses import dataclass, replace

# 工具批次：数字越小越先补齐（首启队列按批次串行，见 download_coordinator）
BATCH_CORE_EXTENSION = 1      # 补齐现有实现缺口：BiSeNet / MediaPipe / CodeFormer
BATCH_PORTRAIT = 2            # MODNet
BATCH_ENHANCE = 3             # Real-ESRGAN / Laplacian
BATCH_VIDEO = 4               # DIS / ByteTrack
BATCH_GEOMETRY_NOISE = 5     # 3DDFA_V2 / NAFNet

LICENSE_OK = "ok"
LICENSE_RESTRICTED = "restricted"
LICENSE_BLOCKED = "blocked"

ASSET_LOCKED = "locked"
ASSET_CANDIDATE = "candidate"


@dataclass(frozen=True)
class ToolFile:
    """一个需要落盘的文件。``rel`` 相对 ``files_root``（见 ToolSpec）。"""

    rel: str
    url: str
    size: int = 0                    # 0 = 未锁定
    sha256: str = ""                 # 空 = 未锁定
    kind: str = "model"              # model | params | worker
    transform: str = ""              # "" | "pkl_to_npz"（安装期一次性转换）
    mirrors: tuple[str, ...] = ()

    @property
    def locked(self) -> bool:
        return bool(self.size) and bool(self.sha256)


@dataclass(frozen=True)
class ToolSpec:
    tool_id: str
    name_zh: str
    purpose: str
    category: str                    # onnx_model | worker | opencv_algo | numpy_algo
    batch: int
    runtime: str                     # onnxruntime | sidecar | opencv | numpy
    version: str
    files: tuple[ToolFile, ...] = ()
    files_root: str = "tools"        # tools → TOOLS_DIR ；models → MODELS_DIR（内嵌）
    bundled: bool = False            # True：随安装包（只允许内嵌授权已定的权重）
    requires_modules: tuple[str, ...] = ()
    requires_component: str = ""     # 例：MediaPipeWorker（随包目录名）
    license_id: str = ""
    license_commercial: str = LICENSE_OK
    license_note: str = ""
    fallback: str = ""
    auto_install: bool = True
    unlock_setting: str = ""         # 需手动解锁的设置键（空 = 无需解锁）
    probe: str = ""                  # 探活实现标识，见 tool_health_check.PROBES
    source_note: str = ""
    asset_state: str = ASSET_CANDIDATE
    notes: str = ""
    model_key: str = ""              # 接入既有模型族的键（如修复族 gfpgan）；空=不接线
    model_version: str = ""          # 注册到该键下的版本名
    model_family: str = ""           # 写进版本条目的 family（供 restore_models 识别）

    @property
    def needs_download(self) -> bool:
        return any(f.url and not self.bundled for f in self.files)

    @property
    def locked(self) -> bool:
        if self.bundled:
            return bool(self.bundled_rel_size()) or not self.files
        return self.asset_state == ASSET_LOCKED and all(f.locked for f in self.files)

    def bundled_rel_size(self) -> list[str]:
        return [f.rel for f in self.files]


# 候选地址：全部待实测（HTTP 200 + 实际体积 + 实际 SHA256），见 TOOL_ASSET_LOCK.md。
TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        tool_id="bisenet",
        name_zh="BiSeNet 人脸解析",
        purpose="精确分割皮肤/眉毛/眼睛/嘴唇/头发，减少换脸边缘与五官错位",
        category="onnx_model",
        batch=BATCH_CORE_EXTENSION,
        runtime="onnxruntime",
        version="resnet18_v2",
        files=(ToolFile(
            rel="bisenet_face_parsing.onnx",
            url="https://github.com/yakhyo/face-parsing/releases/download/weights/"
                "resnet18_v2.onnx",
        ),),
        files_root="face_parsing",
        bundled=True,
        license_id="CelebAMask-HQ / MIT(code)",
        license_commercial=LICENSE_RESTRICTED,
        license_note="权重基于 CelebAMask-HQ 数据集的研究用途限制；本项目内嵌仅本地自用，"
                     "对外再分发前需自行取得授权",
        fallback="启发式区域估计（face_parsing 内置）",
        auto_install=False,             # 随安装包，不下载
        probe="onnx_bisenet_19cls",
        source_note="yakhyo/face-parsing（ResNet18 v2 权重，修正 v1 左右眉/眼/耳标签）",
    ),
    ToolSpec(
        tool_id="mediapipe",
        name_zh="MediaPipe 精细关键点",
        purpose="478 点三维关键点 + 52 项表情系数，改善姿态、轮廓与遮挡判断",
        category="worker",
        batch=BATCH_CORE_EXTENSION,
        runtime="sidecar",
        version="1.5.0",
        files=(ToolFile(
            rel="mediapipe/face_landmarker.task",
            url="https://storage.googleapis.com/mediapipe-models/face_landmarker/"
                "face_landmarker/float16/1/face_landmarker.task",
        ),),
        requires_component="MediaPipeWorker",
        license_id="Apache-2.0",
        license_commercial=LICENSE_OK,
        fallback="五点几何/MediaPipe 不可用时自动回退",
        probe="sidecar_landmarker",
        source_note="google-ai-edge mediapipe face_landmarker float16/1",
    ),
    ToolSpec(
        tool_id="codeformer",
        name_zh="CodeFormer 人脸细节修复",
        purpose="修复合成后模糊/失真的眼睛、鼻子、嘴巴与面部细节",
        category="onnx_model",
        batch=BATCH_CORE_EXTENSION,
        runtime="onnxruntime",
        version="v0.1.0-onnx",
        files=(ToolFile(
            rel="codeformer/codeformer.onnx",
            url="https://huggingface.co/facefusion/models-3.0.0/resolve/main/codeformer.onnx",
        ),),
        license_id="NTU S-Lab License 1.0",
        license_commercial=LICENSE_BLOCKED,
        license_note="非商业用途限制；默认不下载，需在设置页手动解锁后才补齐",
        fallback="GFPGAN（现有修复模型）",
        auto_install=False,
        unlock_setting="tools_codeformer_enabled",
        probe="onnx_codeformer_weight",
        source_note="facefusion/models-3.0.0 的 ONNX 转换（weight 输入保真度 0~1）",
        model_key="gfpgan",                  # 复用现有修复模型族（swap._restore_one_impl）
        model_version="codeformer_onnx",
        model_family="codeformer",
    ),
    ToolSpec(
        tool_id="modnet",
        name_zh="MODNet 人像精细分割",
        purpose="精细提取人物轮廓与头发边缘，减少人物与背景的融合痕迹",
        category="onnx_model",
        batch=BATCH_PORTRAIT,
        runtime="onnxruntime",
        version="photographic-portrait-matting",
        files=(ToolFile(
            rel="modnet/modnet_photographic_portrait_matting.onnx",
            url="https://huggingface.co/Xenova/modnet/resolve/main/onnx/model.onnx",
        ),),
        license_id="Apache-2.0（MODNet 官方），转换版来源单列",
        license_commercial=LICENSE_OK,
        fallback="SAM 2 → GrabCut → 椭圆近似（sam2_segmenter 现有三级回退）",
        probe="onnx_modnet_alpha",
        source_note="MODNet 官方仓库 + 社区 ONNX 转换（需实测 IO 与 alpha 值域）",
    ),
    ToolSpec(
        tool_id="realesrgan",
        name_zh="Real-ESRGAN 超分辨率",
        purpose="提升最终输出分辨率、纹理细节与整体清晰度",
        category="onnx_model",
        batch=BATCH_ENHANCE,
        runtime="onnxruntime",
        version="x4plus",
        files=(ToolFile(
            rel="upscaler/RealESRGAN_x4plus.onnx",
            url="https://huggingface.co/skillsafe-ai/realesrgan-x4plus/resolve/main/model.onnx",
        ),),
        license_id="BSD-3-Clause",
        license_commercial=LICENSE_OK,
        fallback="Lanczos 放大（upscaler 现有回退）",
        probe="onnx_realesrgan_scale",
        source_note="xinntao/Real-ESRGAN x4plus 权重 + ONNX 转换",
    ),
    ToolSpec(
        tool_id="pyramid_blender",
        name_zh="Laplacian 多尺度融合",
        purpose="多尺度融合改善脸部与画面的亮度、颜色与边缘过渡",
        category="opencv_algo",
        batch=BATCH_ENHANCE,
        runtime="opencv",
        version="builtin",
        files=(),
        requires_modules=("cv2", "numpy"),
        license_id="OpenCV/NumPy 现有依赖",
        license_commercial=LICENSE_OK,
        fallback="单尺度羽化贴回（swap._paste_back 现有实现）",
        auto_install=False,
        probe="opencv_pyramid",
        source_note="cv2.pyrDown/pyrUp 内置，无外部资产",
    ),
    ToolSpec(
        tool_id="dis_flow",
        name_zh="DIS 光流运动分析",
        purpose="相邻帧运动估计与遮罩传播，改善视频遮罩跟随与稳定性",
        category="opencv_algo",
        batch=BATCH_VIDEO,
        runtime="opencv",
        version="builtin",
        files=(),
        requires_modules=("cv2",),
        license_id="OpenCV 现有依赖",
        license_commercial=LICENSE_OK,
        fallback="Farneback 光流 → 每帧重检测",
        auto_install=False,
        probe="opencv_dis_flow",
        source_note="cv2.DISOpticalFlow_create，无需额外模型",
    ),
    ToolSpec(
        tool_id="three_ddfa",
        name_zh="3DDFA_V2 三维几何",
        purpose="分析面部三维姿态与几何结构，改善大角度下的面部贴合",
        category="onnx_model",
        batch=BATCH_GEOMETRY_NOISE,
        runtime="onnxruntime",
        version="mb1_120x120",
        files=(
            ToolFile(
                rel="3ddfa/mb1_120x120.onnx",
                url="https://huggingface.co/Stable-Human/3ddfa_v2/resolve/main/mb1_120x120.onnx",
            ),
            ToolFile(
                rel="3ddfa/bfm_noneck_v3.pkl",
                url="https://huggingface.co/Stable-Human/3ddfa_v2/resolve/main/"
                    "bfm_noneck_v3.pkl",
                kind="params", transform="pkl_to_npz",
            ),
            ToolFile(
                rel="3ddfa/param_mean_std_62d_120x120.pkl",
                url="https://huggingface.co/Stable-Human/3ddfa_v2/resolve/main/"
                    "param_mean_std_62d_120x120.pkl",
                kind="params", transform="pkl_to_npz",
            ),
            ToolFile(
                rel="3ddfa/tri.pkl",
                url="https://huggingface.co/Stable-Human/3ddfa_v2/resolve/main/tri.pkl",
                kind="params", transform="pkl_to_npz",
            ),
        ),
        license_id="MIT（3DDFA_V2），BFM 资源单独记录",
        license_commercial=LICENSE_OK,
        fallback="MediaPipe 姿态 → 五点几何",
        probe="onnx_3ddfa_params",
        source_note="cleardusk/3DDFA_V2 的 MB1 ONNX + BFM 资源（第三方镜像，需实测）",
        notes="运行期只加载安装时转换出的 .npz，禁止直接反序列化来源未验证的 pickle",
    ),
    ToolSpec(
        tool_id="bytetrack",
        name_zh="ByteTrack 目标关联",
        purpose="高低置信度检测框关联，减少视频轨迹断裂与目标切换",
        category="numpy_algo",
        batch=BATCH_VIDEO,
        runtime="numpy",
        version="builtin-min",
        files=(),
        requires_modules=("numpy", "cv2"),
        license_id="MIT（算法参考 FoundationVision/ByteTrack）",
        license_commercial=LICENSE_OK,
        fallback="逐帧独立处理（现有 _run_video_once）",
        auto_install=False,
        probe="bytetrack_association",
        source_note="自实现（NumPy + cv2.KalmanFilter + 贪心 IoU 两阶段），不引入 torch/YOLOX",
    ),
    ToolSpec(
        tool_id="nafnet",
        name_zh="NAFNet 图像去噪",
        purpose="减少噪点、压缩伪影与局部退化，改善最终输出质量",
        category="onnx_model",
        batch=BATCH_GEOMETRY_NOISE,
        runtime="onnxruntime",
        version="sidd-w32",
        files=(ToolFile(
            rel="nafnet/nafnet_sidd_w32.onnx",
            url="https://huggingface.co/tomfl/obscura-models/resolve/main/nafnet-sidd-w32.onnx",
        ),),
        license_id="MIT（NAFNet 官方），转换版来源单列",
        license_commercial=LICENSE_OK,
        fallback="不处理（保留原始画面）",
        probe="onnx_nafnet_denoise",
        source_note="megvii-research/NAFNet SIDD width32 + 第三方 ONNX 转换",
    ),
)

_BY_ID = {spec.tool_id: spec for spec in TOOL_SPECS}

# 实测锁定表（2026-12-29，由 tools.model_management.probe_tool_assets --download --lock 实测）
# 证据：docs/operations/tool_asset_probe.json / tool_asset_patch.json / TOOL_ASSET_LOCK.md
_ASSET_LOCK_2026_12_29: dict[str, dict[str, tuple[int, str]]] = {
    "bisenet": {
        "bisenet_face_parsing.onnx": (
            53374205,
            "e2be78c67f667d59d2ab4a21071b00954824c4c3b329dd92593afd319dd70a16"),
    },
    "mediapipe": {
        "mediapipe/face_landmarker.task": (
            3758596,
            "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"),
    },
    "codeformer": {
        "codeformer/codeformer.onnx": (
            376951650,
            "21710e7ab61c82683576c428e9c1b6fe1ed419586b7b39e394c3449c294b550f"),
    },
    "modnet": {
        "modnet/modnet_photographic_portrait_matting.onnx": (
            25888640,
            "07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9"),
    },
    "realesrgan": {
        "upscaler/RealESRGAN_x4plus.onnx": (
            67051650,
            "4851ec156207d271f5328605d0582eeb851e656227da8aca093ced9e60789291"),
    },
    "three_ddfa": {
        "3ddfa/mb1_120x120.onnx": (
            13184521,
            "1c0a8acd50db28987773324a9b2b816361468e3aa13cb6b212c911b889e08c3e"),
        "3ddfa/bfm_noneck_v3.pkl": (
            24393598,
            "89ac96480eddc331120f2c8401737c55a5fcc97b10f8a64574e63976c3d246ca"),
        "3ddfa/param_mean_std_62d_120x120.pkl": (
            713,
            "090d7150f77cb66c29ddae21e4508fbde59123dcd1dea7facc24a7ed06d1c795"),
        "3ddfa/tri.pkl": (
            913040,
            "0562a594d8369f7d1c86306522ff76fd3a2c81cf90ba9443893c1191ad0abbb8"),
    },
    "nafnet": {
        "nafnet/nafnet_sidd_w32.onnx": (
            117085438,
            "092dc37894ee36f3ceef1359f73b0e566a24c9194138458cfd92b56d8f74647a"),
    },
}


def _apply_asset_locks() -> None:
    """把实测 size/sha256 注入清单（不改写源文本，避免手抄漂移）。"""
    global TOOL_SPECS, _BY_ID
    out: list[ToolSpec] = []
    for spec in TOOL_SPECS:
        table = _ASSET_LOCK_2026_12_29.get(spec.tool_id)
        if not table:
            out.append(spec)
            continue
        files = tuple(
            replace(f, size=table[f.rel][0], sha256=table[f.rel][1])
            if f.rel in table else f
            for f in spec.files)
        out.append(replace(spec, files=files, asset_state=ASSET_LOCKED))
    TOOL_SPECS = tuple(out)
    _BY_ID = {spec.tool_id: spec for spec in TOOL_SPECS}


_apply_asset_locks()


def get(tool_id: str) -> ToolSpec | None:
    return _BY_ID.get(str(tool_id))


def require(tool_id: str) -> ToolSpec:
    spec = _BY_ID.get(str(tool_id))
    if spec is None:
        raise KeyError(f"未注册的工具：{tool_id}")
    return spec


def all_specs() -> tuple[ToolSpec, ...]:
    return TOOL_SPECS


def specs_in_batch(batch: int) -> tuple[ToolSpec, ...]:
    return tuple(s for s in TOOL_SPECS if s.batch == int(batch))


def download_queue(include_unlocked: bool = True) -> tuple[ToolSpec, ...]:
    """首启补齐顺序：批次升序 + 同批次按注册顺序；内嵌/纯内置算法不入队。"""
    items = [s for s in TOOL_SPECS if s.needs_download and s.auto_install]
    if not include_unlocked:
        items = [s for s in items if s.asset_state == ASSET_LOCKED]
    return tuple(sorted(items, key=lambda s: (s.batch, TOOL_SPECS.index(s))))


def structural_problems() -> list[str]:
    """结构自检（门禁与单测共用）：缺字段/重复 id/非 HTTPS/批次越界。"""
    problems: list[str] = []
    seen: set[str] = set()
    batches = {BATCH_CORE_EXTENSION, BATCH_PORTRAIT, BATCH_ENHANCE,
               BATCH_VIDEO, BATCH_GEOMETRY_NOISE}
    for spec in TOOL_SPECS:
        if spec.tool_id in seen:
            problems.append(f"{spec.tool_id}: 重复注册")
        seen.add(spec.tool_id)
        if not spec.name_zh or not spec.purpose:
            problems.append(f"{spec.tool_id}: 缺中文名或用途")
        if spec.batch not in batches:
            problems.append(f"{spec.tool_id}: 批次 {spec.batch} 未登记")
        if spec.category not in ("onnx_model", "worker", "opencv_algo", "numpy_algo"):
            problems.append(f"{spec.tool_id}: 类别 {spec.category} 非法")
        if spec.bundled and spec.auto_install:
            problems.append(f"{spec.tool_id}: 内嵌资产不得同时自动下载")
        if spec.bundled and spec.files_root not in ("models", "face_parsing"):
            problems.append(f"{spec.tool_id}: 内嵌资产必须落 Models（models/face_parsing）")
        if not spec.bundled and spec.files_root != "tools":
            problems.append(f"{spec.tool_id}: 外部工具必须落 Tools 根")
        for f in spec.files:
            if f.url and not f.url.startswith("https://"):
                problems.append(f"{spec.tool_id}/{f.rel}: 只允许 HTTPS 下载源")
            if f.transform not in ("", "pkl_to_npz"):
                problems.append(f"{spec.tool_id}/{f.rel}: 未支持的转换 {f.transform}")
    return problems


def pending_assets() -> list[str]:
    """尚未锁定（size 或 sha256 为空）的文件，供门禁与日志展示。"""
    out: list[str] = []
    for spec in TOOL_SPECS:
        if not spec.files:
            continue  # 纯算法工具无资产，不参与锁定统计
        if spec.asset_state != ASSET_LOCKED:
            out.append(f"{spec.tool_id}: 工具级 asset_state={spec.asset_state}")
        for f in spec.files:
            if not f.locked:
                out.append(f"{spec.tool_id}/{f.rel}: size={f.size} sha256={f.sha256 or '空'}")
    return out


def manifest_document() -> dict:
    """构建期导出的只读镜像（manifests/tool_manifest.json），字段与 dataclass 对齐。"""
    specs: list[dict] = []
    for spec in TOOL_SPECS:
        specs.append({
            "tool_id": spec.tool_id,
            "name_zh": spec.name_zh,
            "purpose": spec.purpose,
            "category": spec.category,
            "batch": spec.batch,
            "runtime": spec.runtime,
            "version": spec.version,
            "files_root": spec.files_root,
            "bundled": spec.bundled,
            "requires_modules": list(spec.requires_modules),
            "requires_component": spec.requires_component,
            "license_id": spec.license_id,
            "license_commercial": spec.license_commercial,
            "license_note": spec.license_note,
            "fallback": spec.fallback,
            "auto_install": spec.auto_install,
            "unlock_setting": spec.unlock_setting,
            "probe": spec.probe,
            "source_note": spec.source_note,
            "asset_state": spec.asset_state,
            "notes": spec.notes,
            "files": [
                {"rel": f.rel, "url": f.url, "size": f.size, "sha256": f.sha256,
                 "kind": f.kind, "transform": f.transform,
                 "mirrors": list(f.mirrors)}
                for f in spec.files
            ],
        })
    return {"schema": 1, "generated_from": "app/core/tools/tool_manifest.py",
            "tools": specs}
