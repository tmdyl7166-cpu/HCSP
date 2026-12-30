"""应用级设置（与项目无关的全局配置）。

性能约束：``set()`` 不再同步写盘。每次按钮点击/状态更新都会调用 set，
同步写 JSON 会让 UI 线程等待磁盘 IO（按钮响应慢的主因之一）。
现在改为：内存立即更新 + 后台防抖批量落盘（500ms），退出时强制冲刷。
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import threading
from pathlib import Path
from typing import Any

from .paths import SETTINGS_FILE, SETTINGS_DIR, ensure_dirs
from .error_log import note_swallowed

def _default_ort_threads() -> int:
    """v6.2.1：默认按物理核心数显式设置 ORT intra-op 线程（最多 6）。

    历史默认是 0（自动，按逻辑核数最多 16），在超线程 CPU 上会与主线程争抢；
    识别不到物理核数时保持 0（由 model_manager 再回退到安全上限）。
    """
    try:
        from .hardware import physical_cores

        cores = int(physical_cores() or 0)
        if cores > 0:
            return max(1, min(6, cores))
    except Exception as exc:
        note_swallowed('app/core/settings.py:31 _default_ort_threads', exc)
    return 0


# 快速模式（swap_fast_mode）固定使用的像素增强边长：1 tile/脸，速度优先。
FAST_MODE_BOOST = 128

DEFAULTS: dict[str, Any] = {
    "engine": "auto",                       # auto | inswapper | passthrough
    "swap_model": "Models/inswapper_128.onnx",
    "insightface_dir": "Models/insightface",
    "device": "auto",                       # auto | cuda | cpu
    "low_vram": True,
    "preview_audio": True,
    "last_project": "",
    "recent_projects": [],
    "output_dir": "Outputs",
    "ui_density": "comfortable",
    "language": "zh",
    # 画面窗口统一规格：所有上传素材、预览与输出都按该尺寸呈现
    # 720x1080（竖屏 2:3，默认）| 1080x720（横屏 3:2）| 1080x1920（竖屏高清）
    "frame_size": "720x1080",
    # fill=填满窗口（超出部分居中裁切）| fit=完整显示（比例不变，补黑边）
    "frame_fit": "fill",
    "max_concurrent": 1,                    # 产品规则固定为单任务串行，保留键兼容旧配置
    "vram_reserve_mb": 512,                 # 启动新任务前为驱动/桌面保留的显存
    # AI 提供商：auto=按当前电脑硬件自动选择；local=本机 Ollama；cloud=OpenAI 兼容接口
    "ai_provider": "auto",
    "ai_provider_explicit": False,           # 用户是否在模型中心手动保存过选择
    "ai_model": "qwen3.5:2b",
    "ai_base_url": "http://127.0.0.1:11434",
    "ai_cloud_base_url": "https://api.openai.com/v1",
    "ai_cloud_model": "gpt-4o-mini",
    # 用户首次确认过的自定义云端主机名（与预设服务商之外的主机才需要确认）
    "ai_cloud_host_approved": "",
    "ai_api_key": "",                       # 只存加密串；禁止明文
    # Ollama 请求参数：keep_alive 控制模型保驻内存时间（减少重复加载开销）；
    # num_predict 控制单次生成的最大 token 数（规划 JSON 通常很短，可设低值降低延迟）
    "ai_keep_alive": "30m",
    "ai_num_predict": 600,
    # AI 规划超时（秒）：本机 CPU 推理过慢时立即回退规则计划，
    # 避免“生成方案”按钮长时间无响应（实测旧链路可卡到约 160 秒）。
    "ai_plan_timeout": 30.0,
    "health_interval_s": 8,                 # 运行健康度巡检间隔
    # AI 结果优化：图片任务导出前由本地规则再检一遍；可选用大模型调工具深度优化
    "ai_auto_optimize": True,
    "ai_optimize_use_model": False,         # True=图片任务里追加一轮大模型工具调用
    "ai_optimize_rounds": 2,                # 本地规则优化最多重试几轮
    "ai_live_optimize": True,               # 虚拟摄像头：自动按画面情况调参
    "ai_live_analyze_s": 6.0,               # 实时画面 AI 分析间隔（秒）
    # M1 性能优化开关：全部默认开启；关闭即回到旧实现，便于逐项回退
    "perf_monitor": True,                   # 帧级耗时/资源监控（关闭后不采样、不写日志）
    "perf_adaptive_tracking": True,         # 自适应关键帧；False=固定 tracking_key_every 全图
    "perf_temporal_fusion": True,           # 实时时域融合；False=每帧独立换脸
    "perf_fusion_quality_gate": True,      # 融合后质量门禁；不合格回退到未融合帧
    "fusion_quality_max_delta": 40.0,       # 融合区域平均像素差上限（0–255）
    "perf_gfpgan_gate": True,               # 遮挡门禁；False=有修复请求就全部修复（旧行为）
    "occlusion_gate_enabled": True,         # 换脸前遮挡质量门禁；遮挡分>=阈值时跳过换脸
    "occlusion_threshold": 0.45,            # 遮挡门禁阈值，0-1，越大越宽松
    "swap_restore_strength": 0.0,           # GFPGAN 修复强度，0=不修复，1=全强度；实时模式默认 0
    # 像素增强（pixel boost）：把脸裁到该边长后按模型原生尺寸分块推理，再拼回。
    # 0 = 自动（inswapper 256 / 256 模型 512）；离线任务可用 512/768 换画质。
    "swap_pixel_boost": 0,
    "swap_pixel_boost_realtime": 0,         # 实时默认不增强（保帧率）
    # 设备感知的自动增强：True=CPU 上限 256 / 独显 512；False=用模型默认档（旧行为）
    "swap_boost_auto": True,
    # B 阶段：快速模式（用户显式开启的速度优先档）。默认关闭=保持 256 的原有自动策略；
    # 开启后离线任务固定按 128 执行（更快的代价：皮肤纹理/发丝细节下降、边缘融合略不同）。
    "swap_fast_mode": False,
    # 实时换脸最长边：0=自动（纯 CPU 480 / CUDA 720），也可固定 480/720/1080
    "realtime_max_side": 0,
    "restore_fidelity": 0.7,                # CodeFormer 保真度 weight：0=更激进修复，1=更贴近原脸
    "identity_guard_enabled": True,         # 换脸后身份一致性校验；低于阈值标记疑似身份丢失
    "identity_fallback_enabled": True,      # 身份丢失时回退到原帧（v6.2.1 起默认开启）
    "identity_sim_threshold": 0.35,         # ArcFace 原始余弦相似度下限（-1~1，与 identity.py 一致）
    "swap_grain_match": 0.18,               # 高频皮肤颗粒匹配强度（0=关闭，减轻“塑料脸”）
    "scene_change_threshold": 28.0,         # 场景切换检测阈值（灰度图下采样帧差，0-255）
    "smoother_alpha": 0.75,                 # 关键点/框 EMA 平滑强度；0=关闭
    "smoother_low_conf_alpha": 0.90,        # 低置信度时的平滑强度（更依赖历史）
    "smoother_max_lost_frames": 5,          # 跟踪丢失超过该帧数后移除平滑器
    "tracking_key_every": 8,                # 关闭自适应跟踪后的固定全图间隔（帧）

    # ===== 画质专项（QO）开关骨架 =====
    # 定义见 docs/performance/画质专项执行清单.md 第 3 章任务卡；
    # A4 只落键与读取点，具体算法在 B/C/D/E 阶段接入。
    # 不变量 I1：每个开关的默认值必须等于旧行为（关闭/0/旧参数），
    # 关闭时输出与基线一致；括号内为计划给出的“建议开启值”，不等于默认值。
    "qo_temporal_smooth_enabled": False,    # B1 离线双链路时域平滑（建议开）
    "qo_temporal_smooth_alpha": 0.65,       # B1 新观测权重（越小越平滑、越滞后）
    "qo_param_stabilize_enabled": False,    # B2 后处理参数跨帧低通（建议开）
    "qo_param_stabilize_alpha": 0.20,       # B2 新值权重
    "qo_guard_hysteresis_frames": 0,        # B3 0=旧硬切；建议 2（连续 N 帧失败才回退）
    "qo_guard_ramp_frames": 0,              # B3 0=旧硬切；建议 10（回退/恢复渐变帧数）
    "qo_scene_reset_enabled": False,        # B4 切镜/跟踪丢失时重置平滑与增益状态
    "qo_semantic_mask_enabled": False,      # C1 语义遮罩（需 BiSeNet 模型，缺失自动回退椭圆）
    "qo_mask_refresh_frames": 15,           # C1 遮罩重算间隔（帧）
    "qo_mask_warp_propagate": False,        # C1 中间帧用光流传播遮罩
    "qo_neck_band_ratio": 0.0,              # C2 颈部过渡带高度占比；0=关闭（建议 0.03）
    "qo_region_light_enabled": False,       # C3 分区光照（额/颊/鼻/下巴/颈）
    "qo_region_light_regions": 5,           # C3 分区数上限
    "qo_occlusion_local_enabled": False,    # C4 遮挡区域局部换脸（旧行为=整脸跳过）
    "qo_blur_match_enabled": False,         # D1 按目标帧模糊类型匹配换脸 ROI 模糊
    "qo_grain_field_consistent": False,     # D2 时序一致噪声场（旧行为=逐帧提取）
    "qo_restore_region_enabled": False,     # D3 分区域修复 + 高频回填（旧行为=全脸修复）
    "qo_restore_family": "gfpgan",          # D4 修复模型族：gfpgan | codeformer
    "qo_segment_quality_enabled": False,    # E1 分段质量分改用真实画质评估（旧行为=覆盖率分）
    "qo_temporal_gate_enabled": False,      # E2 时序阈值门禁（只标记+返工，初始不阻断出片）
    "qo_fullframe_audit_enabled": False,    # E4 整片复检抽样（切镜/遮挡/快运动/首尾）
    "qo_video_crf": 18,                     # F1 18=旧值（≈视觉无损）；建议 15
    "qo_video_preset": "veryfast",          # F1 veryfast=旧值；建议 medium
    "qo_single_pass_encode": False,         # F2 拼接降级避免二次有损编码
    # ORT 运行参数；默认顺序执行 + 按物理核数显式线程（v6.2.1：最多 6）
    "ort_execution_mode": "sequential",     # sequential | parallel
    "ort_intra_op_threads": _default_ort_threads(),  # 默认=物理核数（上限 6）；0=自动
    "ort_inter_op_threads": 1,
    "ort_enable_mem_pattern": False,
    "ort_provider": "auto",                 # auto | cuda | tensorrt | dml | cpu
    # 多 tile 换脸推理并行：按 CPU 核数开线程，只有切块数 > 1 时生效；
    # 若实测无收益可在设置里关闭（回退串行，代码路径完全一致）。
    "perf_parallel_tiles": True,
    # 布局：用户是否手动调整过侧栏/底部面板（手动后不再自动跟随窗口尺寸）
    "ui_nav_manual": False,
    "ui_dock_manual": False,
    "ui_nav_compact": False,
    "ui_inspector_hidden": True,
    "ui_license_hidden": False,
    # v6.2：窗口几何策略版本（旧版保存的坐标不直接恢复，首次按屏幕居中）
    "ui_geo_version": 0,
    # v6.2.1：配置迁移版本号（旧配置首次加载时把两个新默认值升级并显式化 ORT 线程）
    "settings_schema": 621,
    "ui_window_maximized": False,
    # 中间产物清理：任务完成后 / 退出时清理 artifacts_* 与已完成的 resume_*.json，
    # 保留 result_*.mp4 / report_*.* 等最终输出，保留仍可续跑的任务。
    "artifacts_clean": True,
    "artifacts_clean_days": 7,
    "artifacts_clean_on_exit": True,
    # 磁盘剩余空间低于该值（GB）时，忽略 days 阈值立即清理 artifacts_*，
    # 避免长期运行把系统盘占满；0 表示只按天数清理。
    "artifacts_min_free_gb": 2.0,

    # v6.0.0：基础分析 AI（llama.cpp，替代原 Ollama）
    "ai_engine": "llama.cpp",                     # 固定 llama.cpp，不再暴露 Ollama
    "ai_analysis_model": "qwen3-vl-2b",           # 基础分析模型名
    "ai_analysis_installed": False,               # Qwen3-VL-2B 是否已安装
    "ai_analysis_auto_install": True,             # 首次启动是否自动安装

    # v7.0.1：可选增强工具（MODNet/Real-ESRGAN/NAFNet/3DDFA/CodeFormer 等）
    "tools_auto_install": True,                   # 首启后台自动补齐（不阻塞 UI）
    "tools_max_parallel": 1,                      # 同时下载工具数（1 = 串行，推荐）
    "tools_codeformer_enabled": False,            # 授权受限：默认关闭，需手动解锁
    "tools_modnet_enabled": True,                 # 人像精细分割
    "tools_realesrgan_enabled": True,             # 超分辨率
    "tools_nafnet_enabled": True,                 # 去噪
    "tools_three_ddfa_enabled": True,             # 三维几何
    "tools_mediapipe_enabled": True,              # 478 点关键点（Sidecar）
    # P4-A 实测（真实换脸 A/B）无可测画质改善且 edge_stop/细节变差 → 默认关闭；
    # on = 手动启用（仍受 ROI 上限约束），auto = 兼容模式（按 ROI 上限自动判定），off = 原单尺度
    "pyramid_blend": "off",                       # off | on | auto（Laplacian 多尺度融合）
    "pyramid_blend_max_roi": 384,                 # 贴回 ROI 短边上限（超过则走原单尺度融合）
    "pyramid_blend_levels": 4,                    # 金字塔层数（1 等价单层重建）
    "dis_flow_enabled": True,                     # 视频光流传播
    "bytetrack_enabled": True,                    # 视频目标关联

    # v6.0.0：作图 AI 选择
    "image_ai_type": "api",                         # "api" | "local"
    "image_ai_selected": "YL1API",                  # 当前选中的作图 AI

    # v6.0.0：API 密钥（加密存储，DPAPI，界面不回显）
    "image_ai_y1_api_key": "",                      # YL1API (vidu) 密钥
    "image_ai_y2_api_key": "",                      # YL2API (gemini) 密钥
    "image_ai_y3_api_key": "",                      # YL3API (GPT) 密钥
    "image_ai_y4_api_key": "",                      # YL4API (alibaba / Alibaba MaaS) 密钥（v6.2.3）
    "image_ai_y5_api_key": "",                      # YL5API (阿里云百炼 Model Studio) 密钥（v6.3.2.2）
    "image_ai_custom_api_key": "",                   # YLCUSTOM (OpenAI 兼容自定义接口) 密钥（v7.0.0.1）
    "image_ai_api_activated": {                       # 各 API 激活状态（兼容旧字段）
        "YL1API": False,
        "YL2API": False,
        "YL3API": False,
        "YL4API": False,
        "YL5API": False,
        "YLCUSTOM": False
    },

    # v6.0.1：API 密钥真实验证（只有验证通过才算激活）
    "image_ai_api_verified": {                        # 是否已用真实密钥验证通过
        "YL1API": False,
        "YL2API": False,
        "YL3API": False,
        "YL4API": False,
        "YL5API": False,
        "YLCUSTOM": False
    },
    # v6.0.1：API 端点（真实部署文档默认值；用户可在「高级」里改）
    "image_ai_api_base_url": {                        # Base URL
        "YL1API": "https://api.vidu.com/ent/v2",
        "YL2API": "https://generativelanguage.googleapis.com/v1beta",
        "YL3API": "https://api.openai.com/v1",
        "YL4API": "https://maas-api.antdigital.com/v1",
        "YL5API": "https://dashscope.aliyuncs.com/api/v1"
    },
    "image_ai_api_model": {                           # 模型名
        "YL1API": "viduq1",
        "YL2API": "gemini-2.5-flash-image",
        "YL3API": "gpt-image-1",
        "YL4API": "qwen-image",
        "YL5API": "qwen-image"
    },
    # v6.0.1：API 请求代理（默认跟随系统代理；留空 = 系统代理）
    "image_ai_proxy": "",
    "image_ai_use_system_proxy": True,

    # v6.0.0：本地生成型模型安装状态
    "image_ai_local_model_installed": {               # 本地 YL 模型 1/2/3 是否已安装
        "本地YL模型1": False,
        "本地YL模型2": False,
        "本地YL模型3": False
    },
    "image_ai_local_model_path": {                    # 本地模型文件路径
        "本地YL模型1": "Models/generation/flux_klein_4b/",
        "本地YL模型2": "Models/generation/flux_dev_i2v_14b/",
        "本地YL模型3": "Models/generation/flux_dev_animate_14b/"
    },

    # v6.1：人脸关键点 / 人脸解析 / 光照匹配 / 智能调度 / 质量报告
    "landmarker_backend": "auto",              # auto=优先 MediaPipe，缺失时五点几何；geometry=强制几何
    "face_parsing_backend": "auto",            # auto=优先 BiSeNet，缺失时启发式；heuristic=强制启发式
    "swap_face_parsing": True,                  # 换脸贴回时使用人脸解析遮罩保护头发/眼镜区域
    "swap_face_parsing_realtime": False,        # 实时模式是否启用解析遮罩（默认关闭保帧率）
    # P4-B：解析遮罩跨帧复用（DIS 光流传播）。off=每帧重新解析（与 P4-B 之前逐像素一致）
    "parsing_mask_reuse": "on",                 # off|on；on=关键帧解析 + 后续帧用 DIS 光流传播
    "parsing_mask_reuse_frames": 3,             # 关键帧后最多连续复用的帧数（每 interval+1 帧重新解析）
    "parsing_mask_reuse_iou": 0.90,             # 复用所需的人脸框 IoU 下限，低于即重新解析
    "illumination_match_enabled": True,         # 换脸融合时使用 LAB 颜色与光照匹配
    "illumination_match_strength": 1.0,         # 光照匹配强度 0~1
    "illumination_shadow_aware": True,          # 阴影区分区亮度协调
    "illumination_highlight_guard": True,         # F3：高光溢出保护（候选使高光截断像素占比增加超限时回退）
    "illumination_highlight_clip_max": 0.03,    # F3：允许的高光截断占比最大增量
    "illumination_side_face_pose_offset": 0.22, # F3：超过该鼻偏移比例按侧脸抑制色度强拉，保护阴影层次
    "redundant_outer_blend_enabled": True,     # F1：冗余外层通用二次融合开关；True 走外层接缝融合，False 旁路直接用引擎内部结果
    "blend_preserve_interior": True,            # F1：外层融合仅在外圈接缝带过渡，人脸内部 alpha=1 不回填原目标脸
    "blend_pose_guard_enabled": True,           # F1：极端侧脸/姿态偏移时跳过外层通用二次融合，保留内层换脸结果
    "blend_pose_guard_offset": 0.38,            # F1：鼻点相对双眼中点偏移/脸宽超过该值判定为侧脸风险
    "restore_adaptive_enabled": True,           # F2：自动/内部恢复按人脸清晰度、尺寸、姿态、遮挡调制强度
    "restore_auto_max_strength": 0.85,          # F2：自动与重试路径 GFPGAN 强度上限（显式指定强度不受此上限压制）
    "restore_retry_strength": 0.55,             # F2：返工/重试恢复的基础强度（替代散落的硬编码 1.0）
    "restore_face_sharpness_trigger": 35.0,     # F2：自动补修复按人脸区 Laplacian 方差阈值触发（非整帧灰度）
    "quality_face_sharpness_enabled": True,     # F4：清晰度评分与偏软重试优先用人脸区清晰度（不被人为保留字段替代）
    "quality_face_sharpness_min": 25.0,         # F4：人脸区清晰度偏软阈值（替代整帧 Laplacian<25）
    "quality_threshold_overrides": {},          # F4：质量门禁/维度阈值覆盖字典（空=默认阈值）
    "smart_scheduler_enabled": True,            # 智能工具调度：按素材条件决定是否调用增强模块
    "quality_report_enabled": True,             # 输出多维度质量报告（写入任务报告）
    "restore_auto_select": True,                # True=按人脸清晰度自动选择 CodeFormer(<35)/GFPGAN
    "restore_auto_trigger": True,               # 调度器检测到明显模糊但方案未要求时自动补适度修复
    "upscale_auto": True,                       # 输出分辨率不足时自动建议/执行超分
    "upscale_use_model": True,                  # True=优先 Real-ESRGAN；False=只用 Lanczos（非 AI）
    "upscale_scale": 2,                         # 超分倍率 2/4
    "segmentation_backend": "auto",             # auto=MODNet（已装）→ SAM 2 → GrabCut；grabcut=强制 GrabCut
    # v7 P3：修复前整图降噪（NAFNet，工具安装后生效；整强度会抹平纹理，默认 0.5 混合）
    "restore_nafnet": True,                     # 工具权重就绪时在修复前做一次整图降噪
    "restore_nafnet_strength": 0.5,             # 降噪输出与原图混合比例 0–1
    # v6.1：实时跟踪状态锁定与丢失恢复
    "tracking_hold_frames": 6,                  # 人脸短暂丢失时保留跟踪状态的最大帧数（0=关闭）
    "tracking_redetect_every": 4,               # 画面无人脸时每 N 帧重检一次，避免永久丢失
    "realtime_quality_preview": True,           # 实时画面上报检测状态/质量/FPS/模型信息
}


def _portable_value(value: Any, fallback: str, anchors: tuple[str, ...]) -> str:
    """把设置里的绝对路径改成以项目根为基准的相对路径。"""
    raw = str(value or "").strip()
    if not raw:
        return fallback
    p = Path(raw)
    if not p.is_absolute():
        return raw.replace("\\", "/").lstrip("./")
    parts = list(p.parts)
    for anchor in anchors:
        if anchor in parts:
            idx = len(parts) - 1 - parts[::-1].index(anchor)
            tail = [x for x in parts[idx + 1:] if x not in ("", ".")]
            if tail:
                prefix = "Models/" if anchor.lower() == "models" else (anchor + "/")
                return prefix + "/".join(tail)
    return fallback


_PATH_DEFAULTS = {
    "swap_model": ("Models/inswapper_128.onnx", ("Models", "models")),
    "insightface_dir": ("Models/insightface", ("Models", "models")),
    "output_dir": ("Outputs", ("Outputs", "outputs")),
}


def migrate_portable_paths(data: dict[str, Any]) -> bool:
    """旧配置里的盘符路径迁移成相对路径，换电脑后仍指向当前安装目录。"""
    changed = False
    for key, (fallback, anchors) in _PATH_DEFAULTS.items():
        if key not in data:
            continue
        new = _portable_value(data.get(key), fallback, anchors)
        if new != data.get(key):
            data[key] = new
            changed = True
    return changed


def migrate_legacy_provider(data: dict[str, Any]) -> bool:
    """旧版把默认写死为 local；用户没手动选过且没配云端 Key 时，迁移为自动。

    已经保存过选择的配置（ai_provider_explicit=True）不再改动；有云端 Key
    的旧配置也不动，避免把用户主动保留的本机模式悄悄切走。
    """
    if data.get("ai_provider_explicit"):
        return False
    if str(data.get("ai_provider", "")).lower() != "local":
        return False
    if data.get("ai_api_key"):
        return False
    data["ai_provider"] = "auto"
    return True


SETTINGS_SCHEMA = 621


def migrate_v621_defaults(data: dict[str, Any], *, had_schema: bool = False) -> bool:
    """v6.2.1 一次性默认值迁移：身份回退/自动修复选择默认开启，ORT 线程显式化。

    只对还没有 ``settings_schema`` 标记的旧配置执行一次；迁移后写入标记，
    用户后续在设置页手动关闭不会被再次覆盖。新安装的 DEFAULTS 已是目标值，
    此函数不会产生额外改动。
    """
    if had_schema and int(data.get("settings_schema") or 0) >= SETTINGS_SCHEMA:
        return False
    changed = False
    for key in ("restore_auto_select", "identity_fallback_enabled"):
        if key in data and not bool(data.get(key)):
            data[key] = True
            changed = True
    if int(data.get("ort_intra_op_threads") or 0) == 0:
        threads = _default_ort_threads()
        if threads:
            data["ort_intra_op_threads"] = threads
            changed = True
    if int(data.get("settings_schema") or 0) < SETTINGS_SCHEMA:
        data["settings_schema"] = SETTINGS_SCHEMA
        changed = True
    return changed


def migrate_api_type_defaults(data: dict[str, Any]) -> bool:
    """v6.2.3：旧配置里补齐新增接口类型（YL4API、YL5API）的默认条目。

    只补缺失的键，不覆盖用户已保存的值（YL1/YL2/YL3/YL4 的端点、模型、标记原样保留），
    也不回填用户主动「恢复默认」后从字典里移除的其他键。补完后旧配置在「模型中心 / 设置页」
    就能看到 YL4API/YL5API 的条目与状态。
    """
    changed = False
    for name in ("image_ai_api_activated", "image_ai_api_verified",
                 "image_ai_api_base_url", "image_ai_api_model"):
        defaults = DEFAULTS.get(name) or {}
        cur = data.get(name)
        if not isinstance(cur, dict):
            data[name] = dict(defaults)
            changed = True
            continue
        for key in ("YL4API", "YL5API", "YLCUSTOM"):
            if key not in cur and key in defaults:
                cur[key] = defaults[key]
                changed = True
    if "image_ai_y4_api_key" not in data:
        data["image_ai_y4_api_key"] = DEFAULTS.get("image_ai_y4_api_key", "")
        changed = True
    if "image_ai_y5_api_key" not in data:
        data["image_ai_y5_api_key"] = DEFAULTS.get("image_ai_y5_api_key", "")
        changed = True
    if "image_ai_custom_api_key" not in data:
        data["image_ai_custom_api_key"] = DEFAULTS.get("image_ai_custom_api_key", "")
        changed = True
    return changed


class AppSettings:
    """极简 JSON 配置，读写失败不影响主流程。

    set() 内存立即生效，磁盘写入由后台防抖线程批量完成（500ms），
    避免每次按钮点击都同步写盘造成 UI 卡顿。save() 仍为同步语义，
    供退出/关键节点强制落盘。
    """

    def __init__(self) -> None:
        ensure_dirs()
        self._path = SETTINGS_FILE
        self._data: dict[str, Any] = dict(DEFAULTS)
        self._data_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._save_timer: threading.Timer | None = None
        self._shutdown = False
        self._loaded_had_schema = False
        self.load()
        changed = migrate_portable_paths(self._data)
        if migrate_legacy_provider(self._data):
            changed = True
        if migrate_v621_defaults(self._data, had_schema=self._loaded_had_schema):
            changed = True
        if migrate_api_type_defaults(self._data):
            changed = True
        if changed:
            self.save()
        atexit.register(self._flush_on_exit)

    def load(self) -> None:
        """加载设置；主文件损坏时自动尝试从 ``app.json.bak`` 恢复。"""
        data: dict[str, Any] | None = None
        had_schema = False
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text("utf-8"))
                if isinstance(raw, dict):
                    data = raw
                    had_schema = "settings_schema" in raw
            except Exception:
                data = None
        if data is None:
            # 主文件缺失或损坏：尝试从写前备份恢复，避免用户设置丢失
            bak = self._path.with_suffix(".json.bak")
            if bak.exists():
                try:
                    raw = json.loads(bak.read_text("utf-8"))
                    if isinstance(raw, dict):
                        data = raw
                        had_schema = "settings_schema" in raw
                        from .support import log

                        log(f"[settings] 主配置损坏，已从 {bak.name} 恢复")
                except Exception:
                    data = None
        if data is None:
            data = {}
        self._loaded_had_schema = had_schema
        with self._data_lock:
            self._data.update(data)

    def save(self) -> bool:
        """同步落盘（原子写 + 写前备份 + fsync）；线程安全。"""
        with self._data_lock:
            data = dict(self._data)
        with self._write_lock:
            try:
                SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
                # 写前备份：保留一份 .bak 供主文件损坏时恢复
                if self._path.exists():
                    bak = self._path.with_suffix(".json.bak")
                    try:
                        shutil.copy2(self._path, bak)
                    except Exception as exc:
                        note_swallowed('app/core/settings.py:398 AppSettings.save', exc)
                tmp = self._path.with_suffix(".json.tmp")
                with tmp.open("w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                tmp.replace(self._path)
                return True
            except Exception:
                return False

    def _debounced_save(self) -> None:
        """防抖线程回调：关闭流程已启动时不再写盘，避免覆盖最终状态。"""
        if self._shutdown:
            return
        self.save()

    def _schedule_save(self, delay: float = 0.5) -> None:
        """防抖：连续 set 只在最后一次之后 delay 秒写一次盘。"""
        with self._write_lock:
            if self._shutdown:
                return
            if self._save_timer is not None:
                self._save_timer.cancel()
            self._save_timer = threading.Timer(delay, self._debounced_save)
            self._save_timer.daemon = True
        try:
            self._save_timer.start()
        except RuntimeError as exc:
            # 线程 / 句柄耗尽（内存压力）时退化为同步落盘，避免 UI 回调被线程启动失败打断。
            note_swallowed('app/core/settings.py:_schedule_save', exc)
            self.save()
            self._save_timer = None

    def _flush_on_exit(self) -> None:
        with self._write_lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
        self.save()

    def shutdown(self) -> None:
        """显式关闭：取消防抖定时器并强制最终落盘（程序退出前调用）。"""
        self._shutdown = True
        with self._write_lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
        self.save()

    def get(self, key: str, default: Any = None) -> Any:
        with self._data_lock:
            return self._data.get(key, DEFAULTS.get(key, default))

    def get_effective_boost(self, mode: str = "offline") -> int:
        """按运行模式返回像素增强边长，作为画质的单一事实来源。

        实时模式读 ``swap_pixel_boost_realtime``（默认 0，保帧率）；
        离线模式读 ``swap_pixel_boost``（用户可设 512/768 提画质）。
        ``swap_fast_mode`` 显式开启时，离线固定返回 ``FAST_MODE_BOOST``（128），
        关闭后完全回到原有「显式设置 > 自动」逻辑；实时链路不受该开关影响。
        ``0`` 表示“未指定”，由调用方结合 ``get_recommended_boost()`` 决定。
        """
        if str(mode or "offline").lower() == "realtime":
            return int(self.get("swap_pixel_boost_realtime", 0) or 0)
        if self.fast_mode_enabled():
            return FAST_MODE_BOOST
        return int(self.get("swap_pixel_boost", 0) or 0)

    def fast_mode_enabled(self) -> bool:
        """快速模式是否显式开启（默认 False，保持原有 256 自动策略）。"""
        return bool(self.get("swap_fast_mode", False))

    def get_recommended_boost(self) -> int:
        """按当前设备能力给出离线像素增强建议边长（非阻塞）。

        纯 CPU 上限 256：这是画质基线里的性价比拐点，再往上只是线性拖慢；
        4 GB 显存 384；独显 / 大显存 512。设备信息用 ``gpu.snapshot()``，
        探测未完成时按 CPU 保守取值，避免启动期再跑一次子进程。
        """
        try:
            from . import gpu

            info = gpu.snapshot()
        except Exception:
            return 256
        if info.get("ready") is False:
            return 256
        if not info.get("ort_ok"):
            return 0
        vram = float(info.get("vram_gb") or 0.0)
        if info.get("device") == "CUDA" or vram >= 8.0:
            return 512
        if vram >= 4.0:
            return 384
        return 256

    def set(self, key: str, value: Any) -> None:
        with self._data_lock:
            self._data[key] = value
        self._schedule_save()

    def push_recent(self, path: str) -> None:
        with self._data_lock:
            recent = list(self._data.get("recent_projects") or [])
            if path in recent:
                recent.remove(path)
            recent.insert(0, path)
            self._data["recent_projects"] = recent[:10]
            self._data["last_project"] = path
        self._schedule_save()

    @property
    def data(self) -> dict[str, Any]:
        with self._data_lock:
            return dict(self._data)


settings = AppSettings()


QO_PREFIX = "qo_"
QO_VIDEO_PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast",
                    "medium", "slow", "slower", "veryslow")


def quality_ops_flags(source: Any = None) -> dict[str, Any]:
    """返回画质专项（QO）全部开关的当前生效值。

    报告与 sidecar 用它记录“本帧/本段实际生效的开关值”（不变量 I5），
    也方便 A/B 对比时确认另一侧确实关闭。传入 ``source`` 可读取任意
    字典或 AppSettings（默认读全局 settings），便于测试注入。
    """
    src = settings if source is None else source
    out: dict[str, Any] = {}
    for key, default in DEFAULTS.items():
        if not key.startswith(QO_PREFIX):
            continue
        try:
            value = src.get(key, default)
        except Exception as exc:
            note_swallowed(f"app/core/settings.py quality_ops_flags:{key}", exc)
            value = default
        out[key] = value
    return out


def qo_video_params() -> tuple[int, str]:
    """F1 编码参数：CRF 与 preset 由设置决定，默认 18/veryfast 等价旧行为。

    非法值收敛到旧值，避免用户误填导致 ffmpeg 失败或画质/体积失控。
    """
    try:
        crf = int(settings.get("qo_video_crf", 18) or 18)
    except (TypeError, ValueError):
        crf = 18
    crf = max(0, min(51, crf))
    preset = str(settings.get("qo_video_preset", "veryfast") or "veryfast").strip().lower()
    if preset not in QO_VIDEO_PRESETS:
        preset = "veryfast"
    return crf, preset
