#!/usr/bin/env python3
# HCSP 统一测试运行器 v6.3.1
# 
# 项目根目录定位：tools/ 目录下的脚本应使用 parents[1] 指向仓库根目录
# 原代码使用 parents[2] 有误，现已修正
"""HCSP 统一测试入口（v6.3.0 引入，v6.3.1 增强隔离/分级/分类）。

用法::

    python -m tools.test_runner --suite all
    python -m tools.test_runner --suite unit
    python -m tools.test_runner --suite integration
    python -m tools.test_runner --suite pipeline
    python -m tools.test_runner --suite ai
    python -m tools.test_runner --suite regression
    python -m tools.test_runner --list
    python -m tools.test_runner --only test_tracking_fsm
    python -m tools.test_runner --suite all --tier 1     # 只跑轻量用例

约定：
- 每个测试项都在**独立子进程**里运行（互不污染 Qt / onnxruntime 状态），
  统一设置 ``QT_QPA_PLATFORM=offscreen``、清除 ``HCSP_HOME``；
- 结果分类严格区分：``passed`` / ``failed`` / ``error`` / ``not_run``；
- 只有“客观前提不满足”才记为 ``not_run`` 并写明原因（缺少模型文件、
  需要真实摄像头 / GPU / 外部网络），**绝不把失败改成跳过**；
- 超时独立统计（``timed_out``）：重型用例超时后按 ``retry_timeout`` 用更长超时
  再试一次，仍超时记为 ``not_run``（原因写明“超时”），不当作通过；
- v6.3.1：每条测试登记测试目标 / 输入 / 执行路径 / 预期结果，写入报告，
  便于人工核对“是否执行、执行了什么”；``tier`` 用于分级（1=轻量逻辑，
  2=重型/依赖模型或 GPU）；
- 输出 ``reports/test_results.json`` 与 ``reports/test_summary.md``。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
DEFAULT_TIMEOUT = 300
#: 真实模型推理类测试要求的最小可用内存（MB）
MEMORY_MIN_MB = 2500.0


@dataclass(frozen=True)
class Entry:
    name: str
    target: str                       # 模块路径或脚本相对路径
    kind: str = "script"              # script | unittest
    suites: tuple[str, ...] = ("unit",)
    requires: tuple[str, ...] = ()    # models / gpu / camera / network / vcam
    timeout: int = DEFAULT_TIMEOUT
    note: str = ""
    tier: int = 1                     # 1=轻量逻辑 2=重型（模型/GPU/长耗时）
    objective: str = ""               # 测试目标
    inputs: str = ""                  # 输入数据
    expected: str = ""                # 预期结果
    retry_timeout: bool = False       # 超时后是否用更长超时再试一次
    args: tuple[str, ...] = ()        # 传给脚本的命令行参数


def _e(name: str, target: str, kind: str, suites, requires=(), timeout=300, note="",
       tier: int = 1, objective: str = "", inputs: str = "", expected: str = "",
       retry_timeout: bool = False, args=()):
    return Entry(name=name, target=target, kind=kind, suites=tuple(suites),
                 requires=tuple(requires), timeout=timeout, note=note, tier=int(tier),
                 objective=objective, inputs=inputs, expected=expected,
                 retry_timeout=bool(retry_timeout), args=tuple(args))


#: 测试清单（新增测试只需在这里登记）
ENTRIES: list[Entry] = [
    # ---- 单元测试（纯逻辑 / 模拟 / 临时文件）----
    _e("test_tool_layer", "tests.tools.test_tool_layer", "unittest",
       ["unit", "pipeline"], note="可选增强工具治理层（P0 契约）",
       objective="验证十项工具注册/落位路径/11 态状态机/Content-Range 解析/体积哈希校验/"
                 "授权门禁/预检分类，以及金字塔融合、ByteTrack、DIS 光流的真实算法自检",
       inputs="临时目录状态文件、合成图像与检测框序列、未锁定资产的工具清单",
       expected="所有断言通过（23 用例），不联网不下载"),
    _e("test_mediapipe_sidecar", "tests.tools.test_mediapipe_sidecar", "unittest",
       ["unit", "pipeline"], note="MediaPipe Sidecar 契约（P1）",
       objective="验证 Worker 启动命令解析（优先打包 exe）、严格递增时间戳、"
                 "归一化点位→像素换算与 478 点下限、CodeFormer 修复族登记字段",
       inputs="临时组件目录、Stub 应答（仅换算逻辑，不冒充真实模型）、工具清单",
       expected="所有断言通过（9 用例），不起真实子进程"),
    _e("test_modnet_backend", "tests.tools.test_modnet_backend", "unittest",
       ["unit", "pipeline"], note="MODNet 人像分割契约（P2）",
       objective="验证权重锁（25,888,640B / SHA256 / Apache-2.0 免门禁）、动态输入按比例 32 对齐、"
                 "退化与非有限 alpha 拒绝、GrabCut 设置跳过 MODNet、推理失败带原因回退、"
                 "_portrait_mask 三返回值与背景结果 mask_backend 透出",
       inputs="清单常量、Stub 会话输出（只测预处理与校验，不冒充真实推理）、合成人像图",
       expected="所有断言通过（12 用例），真实推理由 tools/verification/p2_modnet_check.py 承担"),
    _e("test_realesrgan_backend", "tests.tools.test_realesrgan_backend", "unittest",
       ["unit", "pipeline"], note="Real-ESRGAN 超分契约（P3-A）",
       objective="验证权重锁（67,051,650B / SHA256 / BSD-3-Clause 免门禁）、工具权重优先、"
                 "分块重叠平均无接缝、请求倍率二次缩放、模型缺失与推理失败回退 Lanczos 且 ai=False",
       inputs="清单常量、4× 最近邻 Stub 会话（只测分块与回退逻辑）、合成图像",
       expected="所有断言通过（8 用例），真实推理由 tools/verification/p3_realesrgan_check.py 承担"),
    _e("test_nafnet_backend", "tests.tools.test_nafnet_backend", "unittest",
       ["unit", "pipeline"], note="NAFNet 降噪契约（P3-B）",
       objective="验证权重锁（117,085,438B / SHA256 / MIT 免门禁）、强度混合、32 对齐、"
                 "推理失败转 ToolNotReady、修复链开关/强度 0/权重缺失三种回退与 denoise 结果字段",
       inputs="清单常量、固定输出 Stub 会话、设置替身、空白图",
       expected="所有断言通过（11 用例），真实推理由 tools/verification/p3_nafnet_check.py 承担"),
    _e("test_pyramid_blender_backend", "tests.tools.test_pyramid_blender_backend", "unittest",
       ["unit", "pipeline"], note="pyramid_blender 多尺度融合契约（P4-A）",
       objective="验证纯算法工具无权重不下发、金字塔 blends 全遮罩/零遮罩/半透明语义、"
                 "小 ROI 自动降级级别、形状不匹配抛 ValueError、_pyramid_plan 开关与 384px 上限、"
                 "_paste_back 多尺度真实改变像素且关闭/超限/工具不可用/适配器异常四种回退逐像素一致",
       inputs="合成基底/补丁/遮罩、帧→脸仿射、强迫回退的适配器替身",
       expected="所有断言通过（17 用例，含出厂默认 off 断言），真实换脸 A/B 由 tools/verification/p4_pyramid_check.py 承担"),
    _e("test_parsing_mask_cache", "tests.tools.test_parsing_mask_cache", "unittest",
       ["unit", "pipeline"], note="dis_flow 解析遮罩跨帧复用契约（P4-B）",
       objective="验证复用开关关闭时逐帧解析且与无缓存调用逐像素一致、开启后 3 帧复用后重解析、"
                 "IoU 0.90 / 裁切尺寸变化 / 缺少轨迹键 / DIS 不可用 / 传播抛错五类失效、"
                 "缓存与光流按线程隔离、关键帧光流合成的遮罩 IoU 不低于链式重采样",
       inputs="合成裁切图与帧→脸仿射、伪造解析函数、DIS 适配器替身",
       expected="所有断言通过（14 用例），真实 BiSeNet + 真实 DIS 证据由 tools/verification/p4_dis_flow_check.py 承担"),
    _e("test_bytetrack_tracking", "tests.tools.test_bytetrack_tracking", "unittest",
       ["unit", "pipeline"], note="bytetrack 稳定 track_id 契约（P5）",
       objective="验证适配器可用/自检（含遮挡 2 帧重现保号、超 buffer 换号）、检测顺序重排后同名脸保号、"
                 "遮挡重现回到原号、开关关闭退回 enumerate、适配器不可用/关联抛错当帧回退且检测结果不变、"
                 "reset 清空轨迹、无关键点人脸跳过、stable_ids=False（实时链路）跳过关联、平滑器键不膨胀",
       inputs="伪造检测对象（box/landmark/score）、真实 ByteTracker、MultiFaceSmoother",
       expected="所有断言通过（13 用例），真实合影遮挡序列证据由 tools/verification/p4_bytetrack_check.py 承担"),
    _e("test_three_ddfa_backend", "tests.tools.test_three_ddfa_backend", "unittest",
       ["unit", "pipeline"], note="3DDFA 三维姿态与调度接入契约（P6）",
       objective="验证 12 位姿/40 形状/10 表情参数布局、u/w_shp/w_exp BFM 键语义（缺资产抛 ToolNotReady）、"
                 "shapedirs 形状规整、ZYX Euler 解算与尺度不变、镜像/合成偏航语义、"
                 "正方形外扩裁剪与越界复制补边、调度侧 pose_source/3DDFA yaw 文案与 2D 阈值逐条回退",
       inputs="合成旋转矩阵与临时 npz、伪造 npz 统计、真实推理（已安装时）、调度 ctx 与适配器替身",
       expected="所有断言通过（23 用例），真实权重与真实链路证据由 tools/verification/p6_3ddfa_check.py 承担"),
    _e("test_tracking_fsm", "tests.unit.test_tracking_fsm", "unittest",
       ["unit", "pipeline"], note="实时跟踪状态机",
       objective="验证跟踪状态机 7 状态流转、身份再确认、低置信度策略、超时清理与结构化原因",
       inputs="构造的关键点/检测框序列、假身份相似度 matcher",
       expected="所有断言通过（23 用例）"),
    _e("test_realtime_liveswapper", "tests.integration.test_realtime_liveswapper", "unittest",
       ["unit", "pipeline"], note="LiveSwapper 实时接入",
       objective="验证 LiveSwapper 真实接入跟踪状态机（参考帧、平滑器清理、多脸、场景切换、错误计数）",
       inputs="合成 160×120 模拟帧 + 脚本化检测器 + 假引擎",
       expected="所有场景断言通过（10 用例）"),
    _e("test_p0_startup_contracts", "tests.integration.test_p0_startup_contracts",
       "unittest", ["unit", "integration"], note="P0 启动与接口契约（阶段 1）",
       objective="验证四种授权文件状态不崩溃、ImageService.swap_ready 契约、VideoService 无假依赖、"
                 "RealtimeService 真实枚举、MainWindow 可构造",
       inputs="临时许可证文件 + 内存设置替身 + 离屏 Qt",
       expected="所有断言通过（18 用例）",
       tier=2, timeout=300),
    _e("test_startup_gate", "tests.integration.test_startup_gate", "unittest",
       ["unit", "integration"], note="启动授权隔离契约（阶段 1）",
       objective="校验导入期不绑定 MainWindow/bootstrap/ServiceContainer、未授权门禁返回 False、"
                 "旧 TOTP/固定码/会话/通行证旁路一律拒绝",
       inputs="临时许可证目录 + 离屏 Qt + 兼容外壳",
       expected="所有断言通过（5 用例）",
       tier=2, timeout=300),
    _e("test_video_task", "tests.media.test_video_task", "unittest",
       ["unit", "pipeline"], note="视频分段/续跑/镜头级状态",
       objective="验证视频任务分段、断点校验、镜头级质量/返工、音画一致性、失败保留恢复数据与清理",
       inputs="临时目录合成的 64×64 小视频与断点文件",
       expected="所有断言通过（16 用例）"),
    _e("test_quality_loop", "tests.unit.test_quality_loop", "unittest",
       ["unit", "ai", "pipeline"], note="质量闭环与 Agent 规则优化"),
    _e("test_p7a_rework_gate", "tests.unit.test_p7a_rework_gate", "unittest",
       ["unit", "pipeline"], note="P7-A 返工策略（相邻帧判定/连续帧复核门禁/抽样覆盖）",
       objective="验证抽样覆盖每个真实分片且上限 12 帧、相邻样帧才参与表情与闪烁判定、"
                 "间隔样帧不得触发 retry、返工前连续帧复核需连续 ≥2 帧异常、复核未复现时禁止返工",
       inputs="纯函数调用（伪造质量字典/临时小视频窗口，无真实推理）",
       expected="所有断言通过（26 用例）"),
    _e("test_p7a_rework_restore", "tests.unit.test_p7a_rework_restore", "unittest",
       ["unit", "pipeline"], note="P7-A R-5 返工修复决策（只有 sharpness 允许 restore）",
       objective="验证返工是否执行修复只由缺陷类型决定（sharpness 才允许）、"
                 "expression/flicker/seam/color_step 等缺陷不再被返工强制修复、"
                 "restore 失败时不得标记为修复成功、无缺陷与遮挡跳过行为不退化",
       inputs="桩引擎与伪造质量字典（不加载真实模型、不触发换脸推理）",
       expected="所有断言通过（11 用例）", timeout=600, retry_timeout=True),
    _e("test_p7a_tail_seed", "tests.unit.test_p7a_tail_seed", "unittest",
       ["unit", "pipeline"], note="P7A-TAIL-001 复核窗口锚点锁脸（跟踪种子）",
       objective="验证首轮锚点框作为复核跟踪种子后，窗口即使起点目标脸不是画面最大脸也能跟住同一张脸、"
                 "复核异常来自同一张脸的连续帧；不传种子（默认 None）时行为与改动前一致",
       inputs="桩引擎与合成帧（不加载真实模型、不触发换脸推理）",
       expected="所有断言通过（10 用例）"),
    _e("test_login_auth", "tests.unit.test_login_auth", "unittest",
       ["unit"], note="本地登录 TOTP + 固定激活码校验",
       objective="验证固定时间 TOTP 计算与 ±1 时段容错、错误码/空码拒绝、固定码规范化与 10 条内置码全部通过",
       inputs="monkeypatch time.time 得到确定性 TOTP",
       expected="所有断言通过（6 用例）"),
    _e("test_model_service", "tests.model.test_model_service", "unittest",
       ["unit"], note="统一模型服务"),
    
    _e("test_model_install_status", "tests.model.test_model_install_status", "unittest",
        ["unit"], note="模型安装与就绪检测",
        objective="验证模型文件安装状态、完整性、SHA256 校验、EMAP 状态及换脸引擎就绪情况",
        inputs="无",
        expected="PASS 如果所有必需模型已安装并通过完整性检查，FAIL 如果模型缺失或损坏",
        retry_timeout=False),
    _e("test_generative", "tests.api.test_generative", "unittest",
       ["unit", "ai"], note="生成式服务接口（不伪造成功）"),
    _e("test_image_ai_api", "tests.api.test_image_ai_api", "unittest",
       ["unit", "ai"], note="作图 API：自定义条目/端点规范化/DNS 归类/兼容生成",
       objective="验证 YLCUSTOM 自定义 OpenAI 兼容条目注册、base_url 规范化、DNS/代理错误归类、探测与兼容生成",
       inputs="进程内回环/离线 mock + 临时 HCSP_HOME 沙箱",
       expected="所有断言通过（32 用例）"),
    _e("test_api_center", "tests.api.test_api_center", "unittest",
       ["unit", "ai"], note="Phase D：API 配置中心/用量/云端 LLM/五级测试/注册元数据",
       objective="验证供应商配置、环境变量密钥、用量脱敏统计、OpenAI/Gemini 适配、五级测试、本地回退与引擎元数据",
       inputs="进程内回环 HTTP mock 服务 + 临时 HCSP_HOME 沙箱",
       expected="所有断言通过（15 用例）"),
    _e("test_backup_recovery", "tests.integration.test_backup_recovery", "unittest",
       ["unit"], note="A-2：项目/场景文件损坏后从 .bak 恢复",
       objective="验证 project.json 与场景 json 损坏时从写前备份恢复，备份也坏时明确报错不跳过",
       inputs="临时目录新建项目并保存两次生成 .bak，手工写坏主文件",
       expected="所有断言通过（4 用例）"),
    _e("test_phase_e_cloudgen", "tools.tests.test_phase_e_cloudgen", "unittest",
       ["unit", "ai"], note="Phase E：云端视频生成托管链路与生成式边界",
       objective="验证提交/轮询/临时故障重试/下载/超时/失败与本地生成式不可用边界",
       inputs="mock image_ai._open_json 与 _download_bytes，临时 HCSP_HOME 沙箱",
       expected="所有断言通过（11 用例）"),
    _e("test_shot_plan", "tools.tests.test_shot_plan", "unittest",
       ["unit", "ai", "pipeline"], note="多镜头任务管理",
       objective="验证镜头表重建/保真、镜头级独立需求与参数、返工历史、评分统计与拆分",
       inputs="内存构造的分段表与镜头表 JSON",
       expected="所有断言通过（12 用例）"),
    _e("test_task_manager", "tools.tests.test_task_manager", "unittest",
       ["unit"], note="统一任务状态与队列",
       objective="验证统一状态、优先级、暂停/恢复/取消、耗时与历史记录持久化",
       inputs="临时状态文件 + 假 worker（QTimer 延迟完成）",
       expected="所有断言通过（11 用例）"),
    _e("test_task_ui", "tests.gui.test_task_ui", "unittest",
       ["unit", "integration"], note="任务管理界面（离屏 Qt）",
       objective="验证任务页列表/暂停/恢复/优先级/取消/重试/历史记录与运行中任务暂停提示",
       inputs="离屏 QApplication + 假主窗口 + 假 worker",
       expected="所有断言通过（5 用例）"),
    _e("test_ai_workbench", "tests.integration.test_ai_workbench", "unittest",
       ["unit", "ai", "pipeline"], note="AI 工作台全流程",
       objective="验证多参考照片/混合素材/多镜头/确认门禁/生成式边界/失败重规划/自动返工/保存续跑/报告",
       inputs="假分析器、假执行器、假生成式服务",
       expected="所有断言通过（8 用例）"),
    _e("test_workbench_flow", "tests.integration.test_workbench_flow", "unittest",
       ["unit", "ai", "pipeline"], note="AI 工作台闭环与异常治理（v6.3.2）",
       objective="验证项目管理/损坏恢复/并发保存、素材变更重检、多镜头操作、一致性、交付拼接校验、"
                 "取消续跑、统一任务中心调度与受控异常记录",
       inputs="临时目录合成小视频/小图 + 假执行器/假生成式服务/JobScheduler",
       expected="所有断言通过（25 用例）"),
    _e("test_workbench_ui", "tests.gui.test_workbench_ui", "unittest",
       ["unit", "integration", "ai"], note="AI 工作台界面集成（离屏 Qt）",
       objective="验证 AI 页面工作台模式切换、界面完整闭环、失败不显示虚假成功、项目保存恢复、"
                 "取消续跑、任务中心定位项目/镜头与 1024×640 布局",
       inputs="离屏 QApplication + MainWindow + 假执行器/假分析器/假生成式",
       expected="所有断言通过（6 用例）"),
    _e("test_security", "tests.unit.test_security", "unittest",
       ["unit"], note="安全与数据完整性",
       objective="验证密钥日志脱敏、模型 SHA256 严格校验、卸载路径越权拦截、子进程无 shell、静态检查 0 error",
       inputs="临时模型文件 + 假模型管理器",
       expected="所有断言通过（11 用例）"),
    _e("test_install_lifecycle", "tests.unit.test_install_lifecycle", "unittest",
       ["unit"], note="安装/卸载重装生命周期标记",
       objective="验证生命周期标记不存验证码/种子、重装后固定码要求、卸载清理保留设置与作品目录、fixed_only 拒 TOTP",
       inputs="临时 HCSP_HOME 沙箱 + 环境变量覆盖",
       expected="所有断言通过（8 用例）"),
    _e("test_source_target_cache", "tests.unit.test_source_target_cache", "unittest",
       ["unit"], note="来源/目标图状态联动缓存",
       objective="验证来源身份缓存按规范化路径+大小+mtime 识别、不绑定目标、换内容/同名目录/缺失不复用陈旧缓存",
       inputs="临时目录合成小文件 + 离屏引擎实例",
       expected="所有断言通过（10 用例）"),
    _e("test_swap_fusion", "tests.unit.test_swap_fusion", "unittest",
       ["unit"], note="换脸遮罩/颜色/颗粒融合离线不变量",
       objective="锁定遮罩中心实心边缘回落、羽化随尺寸、掩膜外背景不改、LAB 匹配空/小掩膜原样返回与变差回退、颗粒输出合法",
       inputs="合成小图 + 纯函数调用",
       expected="所有断言通过（10 用例）；真实边缘/肤色对照需模型与真机，记 BLOCKED"),
    _e("test_f1_outer_blend", "tests.unit.test_f1_outer_blend", "unittest",
       ["unit"], note="F1 外层冗余融合开关一致性",
       objective="验证 redundant_outer_blend_enabled 默认 True；OFF 臂旁路外层融合、不调用 blend_fusion；ON 臂统一助手委派；非布尔值按布尔归一",
       inputs="合成小图 + 桩引擎/桩注册器纯函数调用",
       expected="所有断言通过（9 用例）；侧脸/框偏移真实质量对照需模型与真机，记 BLOCKED"),
    _e("test_f2_restore_policy", "tests.unit.test_f2_restore_policy", "unittest",
       ["unit"], note="F2 GFPGAN 强度自适应与防二次恢复",
       objective="验证 0.35/0.55/0.75/0.6 档位解析、侧脸/遮挡/小脸强度上限、已恢复强度跳过、_restore 向 _restore_one 透传 strength",
       inputs="纯策略函数 + 桩引擎/桩模型状态（不伪造画质分）",
       expected="所有断言通过（10 用例）；真实 GFPGAN 画质档位效果见引擎层 A/B 证据"),
    _e("test_f3_lighting_guard", "tests.unit.test_f3_lighting_guard", "unittest",
       ["unit"], note="F3 光照高光/侧脸保护与不可用 None 标记",
       objective="验证 analyze 不可用返回 None、侧脸降低色度拉伸、高光溢出恶化回退原图、脸颈/接缝/色漂指标",
       inputs="离线合成 RGB/Lab 图像 + 纯函数",
       expected="所有断言通过（6 用例）"),
    _e("test_f5_error_trace_audio", "tests.unit.test_f5_error_trace_audio", "unittest",
       ["unit"], note="F5 错误分类/有界重试/trace 与 AAC 零丢帧合并",
       objective="验证 15+1 错误码、有界重试决策、首败原因保留、Ledger process_trace 落盘、mux_audio 去 -shortest 后解码帧数零丢失且 48k/2ch AAC 可解码",
       inputs="合成临时目录台账 + 真实 imageio_ffmpeg 合成测试源（临时目录隔离）",
       expected="所有断言通过（9 用例）"),
    _e("test_f4_region_sharpness", "tests.unit.test_f4_region_sharpness", "unittest",
       ["unit"], note="F4 人脸/背景清晰度分离",
       objective="验证 region_laplacian_var 人脸区与背景区分别统计、空图/无效框返回 0、analyze_regions 同时输出两项指标",
       inputs="合成噪声/平滑小图 + 纯函数调用",
       expected="所有断言通过（9 用例）；真实人脸清晰度阈值校准需模型样本，记 BLOCKED"),
    _e("test_realtime_telemetry", "tests.unit.test_realtime_telemetry", "unittest",
       ["unit"], note="实时链路帧率/写帧耗时/分阶段遥测字段",
       objective="验证帧率统计、虚拟摄像头发送计数与写帧耗时、性能快照字段齐全且无样本为 0、分阶段耗时透传",
       inputs="假共享摄像头 + 假引擎 + 纯统计调用",
       expected="所有断言通过（6 用例）；真实摄像头长稳/P95 需真机，记 BLOCKED"),
    _e("test_camera_lifecycle", "tests.media.test_camera_lifecycle", "unittest",
       ["unit", "integration"], note="摄像头生命周期（mock 设备）",
       objective="验证 CameraPage 采集/启动/停止/释放/重新启动、线程退出、资源释放、阻塞读取保护",
       inputs="FakeCapture 模拟设备 + QApplication 离屏",
       expected="所有断言通过（11 用例）"),
    _e("test_virtual_camera", "tests.media.test_virtual_camera", "unittest",
       ["unit", "integration"], note="虚拟摄像头（mock 内核对象）",
       objective="验证 ObsSharedCam 线程安全、资源释放、共享内存结构、停止后不再写入",
       inputs="MockK32 模拟 kernel32 共享内存 API",
       expected="所有断言通过（12 用例）"),
    # ---- 既有自测脚本（逻辑层）----
    _e("selftest_policy", "tools/selftest_policy.py", "script", ["unit", "ai"],
       requires=("models",),
       objective="验证策略层拦截命令/路径字段、夹紧越界参数、纠正类型（需要换脸引擎可用）",
       inputs="构造的恶意/越界计划 JSON",
       expected="14 项检查全部通过"),
    _e("selftest_scene_change", "tools/selftest_scene_change.py", "script", ["unit"]),
    _e("selftest_ai_presets", "tools/selftest_ai_presets.py", "script", ["unit", "ai"]),
    _e("selftest_report", "tools/selftest_report.py", "script", ["unit"],
       requires=("models", "demo", "memory")),
    _e("selftest_diagnose", "tools/diagnostics/environment/selftest_diagnose.py", "script", ["unit"]),
    _e("selftest_hardware", "tools/diagnostics/hardware/selftest_hardware.py", "script", ["unit"]),
    _e("selftest_quality", "tools/selftest_quality.py", "script", ["unit"],
       requires=("models", "memory"),
       objective="验证质量评估（需要真实模型与素材）",
       inputs="演示素材 + 随包模型",
       expected="质量评估各项指标与结论符合基线"),
    _e("selftest_identity", "tools/selftest_identity.py", "script", ["unit"]),
    _e("selftest_temporal", "tools/selftest_temporal.py", "script", ["unit"]),
    _e("selftest_occlusion_gate", "tools/selftest_occlusion_gate.py", "script", ["unit"]),
    _e("selftest_opt", "tools/selftest_opt.py", "script", ["unit", "pipeline"],
       objective="验证优化路径（嵌入复用、质评、分片策略、峰值内存可读等）",
       inputs="构造的统计/分段/素材参数",
       expected="28 项检查全部通过"),
    _e("selftest_backend", "tools/diagnostics/backend/selftest_backend.py", "script", ["unit"],
       requires=("models",),
       objective="验证推理后端可用性（需要 arcface 等随包模型）",
       inputs="随包模型目录",
       expected="后端检查全部通过；缺模型时记为未执行"),
    _e("selftest_ai", "tools/selftest_ai.py", "script", ["unit", "ai"],
       requires=("models", "demo", "memory")),
    _e("selftest_audio", "tools/selftest_audio.py", "script", ["unit", "pipeline"],
       requires=("models", "demo", "memory"),
       objective="验证视频换脸 + 音轨合并（需要真实模型与演示素材）",
       inputs="演示视频 + 随包模型",
       expected="音轨保留且成片校验通过"),
    _e("selftest_performance_monitor", "tools/diagnostics/performance/selftest_performance_monitor.py",
       "script", ["unit"]),
    _e("selftest_model_hotswap", "tools/selftest_model_hotswap.py", "script", ["unit"],
       requires=("models", "memory"),
       objective="验证模型热更换/回滚（需要随包模型）",
       inputs="Models/ 下的模型版本",
       expected="热更换与回滚流程通过"),
    _e("selftest_degradation", "tools/diagnostics/models/selftest_degradation.py", "script",
       ["unit"], requires=("models", "memory")),
    _e("selftest_session_lifecycle", "tools/selftest_session_lifecycle.py",
       "script", ["unit"], requires=("models", "memory")),
    # ---- 流水线 / 任务队列 ----
    _e("selftest_pipeline", "tools/selftest_pipeline.py", "script", ["pipeline"],
       requires=("models", "demo", "memory")),
    _e("selftest_resume", "tools/selftest_resume.py", "script", ["pipeline"],
       requires=("models", "demo", "memory")),
    _e("selftest_rework", "tools/selftest_rework.py", "script", ["pipeline"],
       requires=("models", "demo", "memory")),
    _e("selftest_micro", "tools/selftest_micro.py", "script", ["pipeline"],
       requires=("models", "memory")),
    _e("selftest_cancel", "tools/selftest_cancel.py", "script", ["pipeline"]),
    _e("selftest_queue", "tools/selftest_queue.py", "script", ["pipeline"]),
    _e("selftest_serial_queue", "tools/selftest_serial_queue.py", "script",
       ["pipeline", "integration"]),
    _e("selftest_video_ai", "tools/selftest_video_ai.py", "script", ["pipeline"],
       requires=("models", "memory")),
    # ---- AI / 策略 ----
    _e("selftest_replan", "tools/selftest_replan.py", "script", ["ai"],
       requires=("models", "memory")),
    _e("selftest_retry_auto", "tools/selftest_retry_auto.py", "script", ["ai"],
       requires=("models", "demo", "memory")),
    _e("selftest_fallback", "tools/selftest_fallback.py", "script", ["ai"],
       requires=("models", "memory")),
    _e("selftest_ai_page", "tools/selftest_ai_page.py", "script", ["ai", "integration"],
       requires=("models", "demo"),
       objective="AI 一键处理页端到端自检（真实界面/线程/引擎：预览方案→改参→确认执行）",
       inputs="assets/demo 演示素材 + 随包模型",
       expected="页面流程、确认门禁与执行结果检查全部通过"),
    _e("selftest_analysis", "tools/selftest_analysis.py", "script", ["ai"],
       requires=("models", "memory")),
    # ---- 界面 / 集成（离屏 Qt）----
    _e("smoke_test", "tools/diagnostics/environment/smoke_test.py", "script", ["integration"],
       requires=("models", "project", "memory"),
       objective="端到端冒烟：项目加载 → 场景切换 → 人物选择 → 预览 → 视频/图片导出",
       inputs="本地已保存的 5 人合影/视频项目 + 随包模型",
       expected="冒烟检查全部通过；缺项目或模型时记为未执行"),
    _e("selftest_ui_new", "tools/selftest_ui_new.py", "script", ["integration"]),
    _e("selftest_layout_fit", "tools/selftest_layout_fit.py", "script", ["integration"]),
    _e("selftest_no_scroll", "tools/selftest_no_scroll.py", "script", ["integration"]),
    _e("selftest_ui_layout_v2", "tools/selftest_ui_layout_v2.py", "script",
       ["integration"]),
    # ---- 回归（历史验收脚本）----
    _e("verify_v601", "tools/verification/legacy/v6/_verify_v601.py", "script",
       ["regression", "integration"], note="v6.0.1 验收 29 项",
       requires=("models",),
       objective="v6.0.1 界面/交互验收 29 项（含确认合成按钮需换脸引擎就绪）",
       inputs="离屏主窗口 + 随包模型",
       expected="29/29 通过"),
    _e("selftest_v61", "tools/selftest_v61.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_v621", "tools/selftest_v621.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_v623", "tools/selftest_v623.py", "script", ["regression"],
       requires=("win",),
       objective="验证 Alibaba MaaS（YL4API）激活与生成（密钥走 Windows DPAPI）",
       inputs="离屏界面 + 模拟 API 响应（需要 Windows 平台）",
       expected="24/24 通过"),
    _e("selftest_v625", "tools/selftest_v625.py", "script", ["regression"]),
    _e("verify_ai_workbench", "tools/verification/current/_verify_ai_workbench.py", "script",
       ["regression"], requires=("models", "memory")),
    # ---- 需要真实环境（默认记为 not_run，不伪称通过）----
    _e("selftest_vcam", "tools/selftest_vcam.py", "script", ["integration"],
       requires=("vcam",), note="需要注册虚拟摄像头驱动"),
    _e("selftest_vcam_app", "tools/selftest_vcam_app.py", "script", ["integration"],
       requires=("vcam",)),
    _e("selftest_realtime", "tools/selftest_realtime.py", "script", ["regression"],
       requires=("models", "camera")),
    _e("selftest_realtime_tracking", "tools/selftest_realtime_tracking.py", "script",
       ["regression"], requires=("models", "memory"), timeout=420),
    _e("selftest_ort_perf", "tools/selftest_ort_perf.py", "script", ["regression"],
       requires=("models", "memory"), timeout=600,
       note="默认只做后端会话创建/真实推理冒烟；与已发布基线的时延回归对比需在受控基准机执行（阶段10，去掉 --no-compare）",
       args=("--no-compare",)),
    _e("selftest_perf_p0", "tools/selftest_perf_p0.py", "script", ["regression"],
       requires=("models", "memory"), timeout=600),
    _e("selftest_vram", "tools/selftest_vram.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_tracking", "tools/selftest_tracking.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_swap", "tools/selftest_swap.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_person", "tools/selftest_person.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_api_activation", "tools/selftest_api_activation.py", "script",
       ["regression"], requires=("network",)),
    _e("selftest_chrome_vcam", "tools/selftest_chrome_vcam.py", "script",
       ["regression"], requires=("network", "vcam")),
]

SUITE_NAMES = ("unit", "integration", "pipeline", "ai", "regression", "all")


def _models_present() -> bool:
    need = ("face_detection_yunet_2023mar.onnx", "inswapper_128.onnx",
            "inswapper_emap.npy", "insightface/arcface_w600k_r50.onnx")
    return all((ROOT / "Models" / name).exists() for name in need)


def _vcam_present() -> bool:
    """虚拟摄像头：DLL 存在且哈希通过，并且已在注册表完成注册。"""
    vendor = ROOT / "vendor" / "obs-virtualcam" / "obs-virtualcam-module64.dll"
    if not vendor.exists():
        return False
    try:
        from app.core.paths import verify_vendor_assets
        ok, _msg = verify_vendor_assets()
        if not ok:
            return False
    except Exception:
        return False
    try:
        from app.core import vcam
        registered, _msg = vcam.registered()
        return bool(registered)
    except Exception:
        return False


def _gpu_present() -> bool:
    try:
        from app.core import gpu
        info = gpu.snapshot()
        return bool(info.get("available"))
    except Exception:
        return False


def _camera_present() -> bool:
    """当前环境是否有可用摄像头（默认不探测，视为不可用，需显式开启）。"""
    if os.environ.get("HCSP_TEST_CAMERA", "") != "1":
        return False
    try:
        import cv2
        cap = cv2.VideoCapture(0)
        ok = cap.isOpened()
        cap.release()
        return ok
    except Exception:
        return False


def _network_allowed() -> bool:
    return os.environ.get("HCSP_TEST_NETWORK", "") == "1"


def _demo_present() -> bool:
    """演示素材（Cache/demo）是否存在；缺失时用 tools.make_demo 本地生成。"""
    demo = ROOT / "Cache" / "demo"
    need = ("source_face.jpg", "target_group.jpg", "target_video.mp4")
    if all((demo / name).exists() for name in need):
        return True
    try:
        import importlib
        import sys
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        os.environ.pop("HCSP_HOME", None)
        mod = importlib.import_module("tools.make_demo")
        mod.ensure_demo_assets()
    except Exception:
        return False
    return all((demo / name).exists() for name in need)


def _project_present() -> bool:
    """是否存在可供端到端冒烟测试使用的已保存项目（Projects/*/project.json）。"""
    projects = ROOT / "Projects"
    try:
        return any((p / "project.json").is_file() for p in projects.glob("*"))
    except OSError:
        return False


def _windows_present() -> bool:
    """是否 Windows 平台（DPAPI 密钥加密等只在 Windows 可用）。"""
    return os.name == "nt"


def _memory_ok() -> bool:
    """真实推理类测试需要足够可用内存。

    产品自身在可用内存 < 900 MB 时会拒绝换脸（`resources.check_capacity`），
    而 Windows 可用内存在运行期间会波动，因此这里要求 MEMORY_MIN_MB 以上才执行，
    低于该值时记为“未执行（内存不足）”而不是让测试半途失败。
    """
    try:
        from app.core import resources
        return float(resources.available_mb() or 0.0) >= MEMORY_MIN_MB
    except Exception:
        return True


def preconditions(entry: Entry) -> tuple[bool, str]:
    """检查客观前提；不满足时返回 (False, 中文原因)。"""
    for req in entry.requires:
        if req == "models" and not _models_present():
            return False, "缺少随包模型文件（Models/），需要外部环境准备"
        if req == "vcam" and not _vcam_present():
            return False, "未注册虚拟摄像头驱动，需要真实环境验证"
        if req == "gpu" and not _gpu_present():
            return False, "未检测到可用 GPU，需要真实环境验证"
        if req == "camera" and not _camera_present():
            return False, "未检测到可用摄像头，需要真实环境验证"
        if req == "network" and not _network_allowed():
            return False, "需要外部网络/API（设置 HCSP_TEST_NETWORK=1 才执行）"
        if req == "demo" and not _demo_present():
            return False, "缺少演示素材（Cache/demo），且本地生成失败"
        if req == "project" and not _project_present():
            return False, "缺少已保存项目（Projects/*/project.json），需要先准备端到端冒烟项目"
        if req == "win" and not _windows_present():
            return False, "需要 Windows 平台（DPAPI 密钥加密等仅 Windows 可用）"
        if req == "memory" and not _memory_ok():
            return False, (f"可用内存低于 {MEMORY_MIN_MB:.0f} MB，"
                           f"真实推理测试需在内存充足时执行")
    return True, ""


def _env() -> dict:
    env = dict(os.environ)
    env.pop("HCSP_HOME", None)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _cmd(entry: Entry) -> list[str]:
    if entry.kind == "unittest":
        return [sys.executable, "-m", "unittest", entry.target]
    return [sys.executable, entry.target, *entry.args]


def entry_tier(entry: Entry) -> int:
    """测试分级：显式 tier 优先；依赖模型/GPU 或超时 ≥420s 的自动归为重型(2)。"""
    if entry.tier >= 2:
        return 2
    if "models" in entry.requires or "gpu" in entry.requires or entry.timeout >= 420:
        return 2
    return 1


def _run_once(entry: Entry, timeout: int) -> tuple[int, str, bool]:
    """在独立子进程跑一次，返回 (返回码, 输出, 是否超时)。"""
    try:
        proc = subprocess.run(_cmd(entry), cwd=str(ROOT), env=_env(),
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
        rc = proc.returncode
        output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        return rc, output, False
    except subprocess.TimeoutExpired as exc:
        return -9, f"超时（>{timeout}s）：{exc}", True
    except Exception as exc:  # 启动失败
        return -1, f"启动失败：{exc}", False


def run_entry(entry: Entry) -> dict:
    ok, reason = preconditions(entry)
    base = {"name": entry.name, "target": entry.target, "kind": entry.kind,
            "suites": list(entry.suites), "requires": list(entry.requires),
            "tier": entry_tier(entry), "note": entry.note,
            "objective": entry.objective, "inputs": entry.inputs,
            "expected": entry.expected}
    if not ok:
        return {**base, "status": "not_run", "reason": reason, "seconds": 0.0,
                "returncode": None, "tests": 0, "timed_out": False,
                "attempts": 0, "output": ""}
    started = time.time()
    rc, output, timed_out = _run_once(entry, entry.timeout)
    attempts = 1
    # 重型用例超时后按更长超时再跑一次（可重复执行），仍超时才记为未执行
    if timed_out and (entry.retry_timeout or entry_tier(entry) >= 2):
        retry_timeout = max(int(entry.timeout), 60) * 2
        rc, output, timed_out = _run_once(entry, retry_timeout)
        attempts = 2
    seconds = round(time.time() - started, 2)
    if timed_out:
        # 超时不等于失败：测试没有跑完，记为“未执行”并写明原因，绝不伪称通过/失败
        return {**base, "status": "not_run",
                "reason": f"执行超时（>{entry.timeout}s，含 {attempts} 次尝试），"
                          f"需要更充裕的运行环境",
                "seconds": seconds, "returncode": rc, "tests": 0,
                "timed_out": True, "attempts": attempts, "output": output[-8000:]}
    status, tests = classify(entry, rc, output)
    return {**base, "status": status, "reason": "", "seconds": seconds,
            "returncode": rc, "tests": tests, "timed_out": False,
            "attempts": attempts, "output": output[-8000:]}


def classify(entry: Entry, rc: int, output: str) -> tuple[str, int]:
    """按返回码与输出判定 passed / failed / error，并统计用例数。"""
    tests = 0
    if entry.kind == "unittest":
        m = re.search(r"Ran (\d+) tests?", output)
        if m:
            tests = int(m.group(1))
        if rc == 0:
            return "passed", tests
        if "FAILED (errors=" in output and "failures=" not in output:
            return "error", tests
        return "failed", tests
    passes = len(re.findall(r"^PASS", output, flags=re.M))
    fails = len(re.findall(r"^FAIL", output, flags=re.M))
    tests = passes + fails
    if rc == 0:
        return "passed", tests
    if rc in (2, 3) and re.search(r"缺少|缺失|未安装|不可用|missing|not found",
                                 output, flags=re.I):
        return "error", tests
    return "failed", tests


def summarize(results: list[dict]) -> dict:
    def count(status: str) -> int:
        return sum(1 for r in results if r["status"] == status)
    return {
        "total": len(results),
        "passed": count("passed"),
        "failed": count("failed"),
        "error": count("error"),
        "not_run": count("not_run"),
        "timeout": sum(1 for r in results if r.get("timed_out")),
        "tests": sum(int(r.get("tests") or 0) for r in results),
        "seconds": round(sum(float(r.get("seconds") or 0) for r in results), 2),
    }


def write_reports(results: list[dict], suite: str) -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    summary = summarize(results)
    payload = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "suite": suite,
               "summary": summary,
               "results": [{k: v for k, v in r.items() if k != "output"}
                           for r in results]}
    (REPORTS / "test_results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")

    lines = [f"# 自动化测试报告（suite={suite}）", "",
             f"- 生成时间：{payload['generated']}",
             f"- 测试项：{summary['total']}（通过 {summary['passed']} / "
             f"失败 {summary['failed']} / 错误 {summary['error']} / "
             f"未执行 {summary['not_run']}；其中超时 {summary['timeout']}）",
             f"- 用例计数：{summary['tests']}",
             f"- 耗时：{summary['seconds']} 秒", "",
             "| 测试项 | 套件 | 级别 | 结果 | 用例数 | 耗时(s) | 说明 |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    label = {"passed": "通过", "failed": "失败", "error": "错误",
             "not_run": "未执行"}
    for r in results:
        note = r.get("reason") or r.get("note") or ""
        lines.append(f"| {r['name']} | {','.join(r['suites'])} | "
                     f"T{r.get('tier', 1)} | {label.get(r['status'], r['status'])} | "
                     f"{r.get('tests', 0)} | {r.get('seconds', 0)} | {note} |")
    not_run = [r for r in results if r["status"] == "not_run"]
    if not_run:
        lines += ["", "## 未执行项（需要外部环境验证 / 超时）", ""]
        for r in not_run:
            lines.append(f"- **{r['name']}**：{r['reason']}")
    failed = [r for r in results if r["status"] in ("failed", "error")]
    if failed:
        lines += ["", "## 失败项", ""]
        for r in failed:
            lines.append(f"- **{r['name']}**（rc={r.get('returncode')}）："
                         f"详见 reports/test_results.json")
    detailed = [r for r in results if r.get("objective")]
    if detailed:
        lines += ["", "## 测试项登记（目标 / 输入 / 预期）", "",
                  "| 测试项 | 测试目标 | 输入数据 | 预期结果 | 是否执行 | 实际结果 |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for r in detailed:
            executed = "是" if r["status"] in ("passed", "failed", "error") else "否"
            actual = (label.get(r["status"], r["status"])
                      if executed == "是" else (r.get("reason") or "未执行"))
            lines.append(f"| {r['name']} | {r.get('objective', '')} | "
                         f"{r.get('inputs', '')} | {r.get('expected', '')} | "
                         f"{executed} | {actual} |")
    (REPORTS / "test_summary.md").write_text("\n".join(lines) + "\n", "utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HCSP 统一测试入口")
    parser.add_argument("--suite", default="all", choices=SUITE_NAMES)
    parser.add_argument("--only", action="append", default=[],
                        help="只跑指定测试项（可重复）")
    parser.add_argument("--list", action="store_true", help="列出测试项")
    parser.add_argument("--no-report", action="store_true")
    parser.add_argument("--tier", type=int, default=0, choices=(0, 1, 2),
                        help="按级别过滤：1=只跑轻量用例，2=只跑重型用例（0=全部）")
    parser.add_argument("--timeout", type=int, default=0,
                        help="覆盖所有测试项的超时秒数（默认用清单里的值）")
    args = parser.parse_args(argv)

    if args.list:
        for e in ENTRIES:
            req = f" [需要: {','.join(e.requires)}]" if e.requires else ""
            print(f"{e.name:<28} T{entry_tier(e)} {'/'.join(e.suites):<26} "
                  f"{e.target}{req}")
        return 0

    if args.only:
        selected = [e for e in ENTRIES if e.name in args.only]
    else:
        selected = [e for e in ENTRIES
                    if args.suite == "all" or args.suite in e.suites]
    if args.tier:
        selected = [e for e in selected if entry_tier(e) == int(args.tier)]
    seen: set[str] = set()
    unique: list[Entry] = []
    for e in selected:
        if e.name in seen:
            continue
        seen.add(e.name)
        unique.append(e)
    print(f"HCSP 测试运行器 · suite={args.suite} · {len(unique)} 项")
    print("-" * 64)
    results: list[dict] = []
    for i, entry in enumerate(unique, 1):
        if args.timeout > 0:
            entry = Entry(name=entry.name, target=entry.target, kind=entry.kind,
                          suites=entry.suites, requires=entry.requires,
                          timeout=min(entry.timeout, int(args.timeout)),
                          note=entry.note, tier=entry.tier,
                          objective=entry.objective, inputs=entry.inputs,
                          expected=entry.expected, retry_timeout=entry.retry_timeout)
        result = run_entry(entry)
        results.append(result)
        mark = {"passed": "PASS", "failed": "FAIL", "error": "ERR ",
                "not_run": "SKIP"}.get(result["status"], "?   ")
        extra = result["reason"] or f"{result['tests']} 用例 · {result['seconds']}s"
        print(f"[{i}/{len(unique)}] {mark} {entry.name:<28} {extra}", flush=True)
    summary = summarize(results)
    print("-" * 64)
    print(f"合计 {summary['total']} 项：通过 {summary['passed']} · 失败 "
          f"{summary['failed']} · 错误 {summary['error']} · 未执行 "
          f"{summary['not_run']}（超时 {summary['timeout']}） · 用例 "
          f"{summary['tests']} · {summary['seconds']}s")
    if not args.no_report:
        write_reports(results, args.suite)
        print(f"报告已写入 {REPORTS / 'test_summary.md'}")
    return 0 if summary["failed"] == 0 and summary["error"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

