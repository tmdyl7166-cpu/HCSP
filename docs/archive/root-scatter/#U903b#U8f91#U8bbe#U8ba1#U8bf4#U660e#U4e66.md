# HCSP 最终产品级运行架构、工具调用体系与完整执行逻辑设计说明书

> **文档状态**：现行｜**角色**：运行架构、工具调用体系与完整执行逻辑的权威定义（根目录三文档之一）
> **迁移记录**：2026-12-24 由 `docs/architecture/SYSTEM_DESIGN.md` 迁至根目录（OP-0008）
> **分工**：《README.md》讲怎么跑起来，《最终落地声明.md》讲什么样算合格，本文讲系统怎么运行
> **口径**：文中「建议采用 / 应 / 最终」属设计目标，未逐条对照代码核实的，一律不算已实现；实现状态以 `app/` 代码与测试输出为准
> **适用平台**：Windows 10 / 11 x64，CPU-only 优先


项目最终定位：HCSP — AI Human Synthesis & Creative Studio

HCSP 最终应该成为一个完整的 AI 影像制作、合成、增强和自动化创作平台，而不是简单的人脸交换软件，也不是把多个 AI 模型放在同一个桌面界面里的工具集合。

我建议最终采用：

统一应用架构 + 统一任务调度 + 统一工具注册中心 + 统一模型管理 + 统一 API 管理 + 统一项目数据管理 + 统一质量验证体系。

最重要的设计原则是：
AI 负责理解需求、分析素材、规划流程和提出工具调用建议；HCSP 自己的执行引擎负责实际运行；质量检查引擎负责验证成果；任务管理系统负责追踪整个过程。AI 不能直接决定某个任务已经成功。

下面的架构以 HCSP 现有源码中的 app/engines/、app/core/、app/ai/、app/pipeline/、app/ui/ 为基础，结合 1.zip 中 YelingFaceStudio 的任务队列、视觉引擎、视频处理和实时处理设计。

有一个重要区别：
- 现有基础：已经存在相应代码模块和部分执行链。
- 最终完善目标：需要补齐接口统一、模块联动、异常恢复和完整验收。
- 新增扩展：需要新增适配器、配置和真实测试后，才能标记为正式可用。
以下不是对当前全部功能已经完成的宣称，而是建议采用的最终产品工程蓝图。
一、最终整体运行架构
1.1 总体架构
整个 HCSP 最终划分为十二个相互配合的系统层。
第一层：用户界面 UI

首页 · 项目 · 图片 · 视频 · 摄像头 · AI 工作台 · 模型 · API · 成果

第二层：应用业务服务层

图片服务 · 视频服务 · 实时服务 · 项目服务 · 模型服务 · 成果服务

第三层：AI 规划与任务编排层

需求理解 · 素材分析 · 规划器 · 策略校验 · 工作流执行器 · 任务调度器

第四层：统一工具注册与调用中心

工具注册 · 参数校验 · 能力检查 · 模型选择 · 调用记录 · 结果标准化

第五层：视觉 AI 引擎

检测、特征、交换、融合、增强、跟踪、质量检查


第六层：生成式 AI 引擎

LLM、图像生成、视频生成、多模态分析


第七层：媒体处理引擎

FFmpeg、OpenCV、帧管理、编码、音轨封装


第八层：实时处理引擎

摄像头、实时检测、跟踪、合成、虚拟摄像头



第九层：模型运行与资源管理

ONNX Runtime · PyTorch · llama.cpp · 模型生命周期 · CPU/GPU · 内存管理

第十层：统一质量检测与成果验证

身份验证 · 视觉质量 · 视频连续性 · 文件完整性 · 输出验收

第十一层：项目、任务、素材和成果管理

SQLite · 项目文件 · 模型清单 · 任务记录 · 检查点 · 输出文件 · 报告

第十二层：运行监控与系统管理

日志 · 故障诊断 · 配置 · 安全 · 性能 · 部署 · 版本更新


所有功能都应该遵循这一架构。

例如，用户从图片页面执行人脸合成，与用户在 AI 工作台通过文字要求执行图片合成，最后都应该进入同一个图片执行服务，而不是两套独立的换脸代码。
1.2 每一层的职责
系统层	核心职责	不应该承担的工作
UI	收集用户操作、显示结果	直接执行模型推理
应用服务	管理功能入口和业务流程	直接处理复杂 AI 策略
AI 编排	拆解需求、编排工作流	自己生成假结果
工具注册	提供统一工具接口	直接决定用户任务
视觉引擎	实际图像和人脸处理	管理整个项目
生成式引擎	调用生成式服务	冒充本地处理
媒体引擎	音视频解码和封装	决定合成质量
实时引擎	摄像头实时执行	承担长视频任务
模型管理	安装、加载、卸载模型	只根据文件存在判定可用
质量系统	验证处理结果	仅根据模型返回值判断成功
数据管理	保存项目和成果	使用假记录
系统管理	监控和诊断	隐瞒实际运行错误
二、最终应该形成的工具调用关系
这是整个项目最重要的设计。

HCSP 必须有一个统一工具注册中心（Tool Registry / Engine Registry）。

目前 HCSP 已经存在：
- app/engines/base.py
- app/engines/registry.py
- app/ai/toolcall.py
- app/ai/policy.py
其中 EngineSpec 已经包含工具标识、能力类型、模型、硬件、内存、并发、超时、取消和恢复能力等描述。

因此，不建议重新创建一套完全独立的工具系统。

正确方案是：以现有 Registry 为基础，将不同业务模块的能力统一注册进去。
2.1 最终工具分类
建议注册中心划分为以下九类。
A. 人脸视觉处理工具
工具 ID	实际功能	输入	输出
detect_faces	人脸检测	图片或视频帧	人脸框、关键点
embed_identity	人脸身份特征提取	人脸图像	特征向量、质量数据
swap_faces	人脸交换	来源特征、目标人脸	换脸图像
track_faces	人脸跟踪	连续视频帧	人脸轨迹
restore_faces	人脸修复	合成图像	修复结果
blend_fusion	人脸融合	原图、交换图像、遮罩	融合结果
evaluate_quality	合成质量检查	原图、来源脸、结果	质量报告
replace_background	背景替换	原图、背景参数	新背景图像
这些工具与 HCSP 当前注册表中的主要引擎基本对应。

最终还应当为对齐、遮挡处理、光照匹配、关键点平滑等能力提供统一接口，但应优先复用已经存在于 app/core/ 和 app/engines/ 的实现，不要重复编写同一算法。
B. 图片处理工具
工具 ID	功能
image.load	导入图片
image.decode	图片解码
image.resize	图片尺寸调整
image.align	人脸对齐
image.mask	人脸遮罩生成
image.color_match	肤色和颜色匹配
image.light_match	光照匹配
image.enhance	图片增强
image.upscale	图片超分辨率
image.export	图片导出
image.verify	图片文件真实性检查
C. 视频处理工具
工具 ID	功能
media.probe	获取视频和音轨信息
media.decode	视频解码
media.extract_frames	抽帧
media.segment	镜头分段
media.encode	视频编码
media.mux_audio	合并音轨
media.concat	分段视频拼接
media.verify	视频完整性检查
media.resume	视频断点续跑
D. 实时处理工具
工具 ID	功能
camera.enumerate	获取摄像头设备
camera.open	打开摄像头
camera.capture	实时采集
camera.track	实时人脸跟踪
camera.swap	实时人脸交换
camera.output	输出合成画面
camera.stats	FPS、延迟、资源统计
camera.close	关闭摄像头
vcam.start	启动虚拟摄像头
vcam.send_frame	推送处理帧
vcam.stop	关闭虚拟摄像头
E. AI 规划与智能分析工具
工具 ID	功能
llm.understand	理解用户需求
llm.plan	制定任务计划
vision.inspect	分析素材
vision.compare	对比处理前后效果
workflow.generate	生成可执行工作流
workflow.validate	校验计划
workflow.replan	失败后重新规划
workflow.resume	恢复中断任务
F. 生成式 AI 工具
工具 ID	功能
generation.image	文本生成图片
generation.image_reference	参考图片生成
generation.image_edit	图片编辑
generation.video	文本生成视频
generation.video_reference	图片生成视频
generation.poll	查询生成进度
generation.download	下载生成结果
generation.verify	验证生成成果
这里必须区分传统 AI 人脸交换与生成式图片、视频生成。

例如，Inswapper 完成了人脸交换，不能因此被记成 FLUX 完成了图片生成。
G. 模型管理工具
工具 ID	功能
model.catalog	获取模型目录
model.download	下载模型
model.verify	校验模型完整性
model.install	安装模型
model.load	加载模型
model.infer_test	实际推理测试
model.unload	卸载模型
model.rollback	回滚模型版本
model.remove	删除模型文件
H. 质量和成果工具
工具 ID	功能
quality.identity	身份一致性检查
quality.face_geometry	五官结构检查
quality.blend	融合边缘检查
quality.exposure	光照检查
quality.temporal	视频时序检查
quality.file_integrity	输出文件检查
artifact.register	登记成果
artifact.preview	预览成果
artifact.export	导出成果
I. 项目管理工具
工具 ID	功能
project.create	创建项目
project.open	打开项目
project.save	保存项目
project.backup	备份项目
project.archive	归档项目
project.restore	恢复项目
task.submit	提交任务
task.cancel	取消任务
task.retry	重试任务
task.resume	恢复任务
2.2 工具之间的调用关系
#chatgpt-mermaid-_r_4ve_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_4ve_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_4ve_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_4ve_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_4ve_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4ve_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_4ve_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_4ve_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_4ve_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_4ve_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_4ve_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_4ve_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4ve_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4ve_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_4ve_ p{margin:0;}#chatgpt-mermaid-_r_4ve_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4ve_ .cluster-label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4ve_ .cluster-label span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4ve_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-_r_4ve_ .label text,#chatgpt-mermaid-_r_4ve_ span{fill:rgb(13, 13, 13);color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4ve_ .node rect,#chatgpt-mermaid-_r_4ve_ .node circle,#chatgpt-mermaid-_r_4ve_ .node ellipse,#chatgpt-mermaid-_r_4ve_ .node polygon,#chatgpt-mermaid-_r_4ve_ .node path{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_4ve_ .rough-node .label text,#chatgpt-mermaid-_r_4ve_ .node .label text,#chatgpt-mermaid-_r_4ve_ .image-shape .label,#chatgpt-mermaid-_r_4ve_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-_r_4ve_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-_r_4ve_ .rough-node .label,#chatgpt-mermaid-_r_4ve_ .node .label,#chatgpt-mermaid-_r_4ve_ .image-shape .label,#chatgpt-mermaid-_r_4ve_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-_r_4ve_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-_r_4ve_ .root .anchor path{fill:rgb(143, 143, 143)!important;stroke-width:0;stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4ve_ .arrowheadPath{fill:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4ve_ .edgePath .path{stroke:rgb(143, 143, 143);stroke-width:1px;}#chatgpt-mermaid-_r_4ve_ .flowchart-link{stroke:rgb(143, 143, 143);fill:none;}#chatgpt-mermaid-_r_4ve_ .edgeLabel{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_4ve_ .edgeLabel p{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_4ve_ .edgeLabel rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_4ve_ .labelBkg{background-color:rgba(252, 252, 252, 0.5);}#chatgpt-mermaid-_r_4ve_ .cluster rect{fill:rgb(243, 243, 243);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_4ve_ .cluster text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4ve_ .cluster span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4ve_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(243, 243, 243);border:1px solid rgba(0, 0, 0, 0.1);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-_r_4ve_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4ve_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-_r_4ve_ .icon-shape,#chatgpt-mermaid-_r_4ve_ .image-shape{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_4ve_ .icon-shape p,#chatgpt-mermaid-_r_4ve_ .image-shape p{background-color:rgb(252, 252, 252);padding:2px;}#chatgpt-mermaid-_r_4ve_ .icon-shape .label rect,#chatgpt-mermaid-_r_4ve_ .image-shape .label rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_4ve_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-_r_4ve_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-_r_4ve_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_4ve_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_4ve_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_4ve_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_4ve_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4ve_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_4ve_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_4ve_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_4ve_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4ve_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_4ve_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_4ve_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4ve_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_4ve_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_4ve_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4ve_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_4ve_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4ve_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_4ve_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_4ve_ .node tspan[font-weight="normal"],#chatgpt-mermaid-_r_4ve_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-_r_4ve_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-width:1px;}#chatgpt-mermaid-_r_4ve_ .node rect,#chatgpt-mermaid-_r_4ve_ .node circle,#chatgpt-mermaid-_r_4ve_ .node ellipse,#chatgpt-mermaid-_r_4ve_ .node polygon,#chatgpt-mermaid-_r_4ve_ .node path{fill:rgb(229, 243, 255);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_4ve_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-_r_4ve_ .mermaid-decision .label-container{fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-dasharray:2,2;}#chatgpt-mermaid-_r_4ve_ .edgePaths .flowchart-link{stroke:rgb(143, 143, 143);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-_r_4ve_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4ve_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}HCSP 用户界面应用服务层统一工作流执行器AI 规划器 / 规则规划器工具白名单与参数策略任务调度中心统一工具注册中心人脸处理引擎图片处理引擎视频媒体引擎实时处理引擎生成式 AI 适配器模型管理服务模型运行时FFmpeg / OpenCV云端 API 服务本地 LLM / 云端 LLM质量检测中心成果管理项目数据与文件存储





2.3 每个工具必须具备统一能力描述
建议将现有 EngineSpec 进一步完善成标准工具描述。

例如：
{
  "id": "swap_faces",
  "name": "人脸交换",
  "category": "face",
  "capability": "face_swap",
  "provider": "local",
  "model_id": "inswapper",
  "inputs": [
    "source_identity",
    "target_image",
    "target_face"
  ],
  "outputs": [
    "processed_image",
    "processing_report"
  ],
  "hardware": "cpu",
  "requires_api_key": false,
  "memory_mb": 900,
  "concurrency": 1,
  "cancellable": true,
  "recoverable": true,
  "timeout_seconds": 0,
  "license_required": true,
  "available": false,
  "reason": "模型尚未通过推理验证"
}


这里的 available 和 reason 必须由程序实际检查产生。

工具注册中心应该在启动时建立实际能力清单，而不是根据配置文件推测哪些功能可用。

最终要求：更换一个人脸模型，不应该导致图片页面、视频页面和 AI 工作台全部重新编写。

它们都应该通过同一个工具注册中心调用模型。
三、实际运行架构：软件启动以后，各模块怎样工作
3.1 推荐运行进程
我建议 HCSP 最终采用桌面主进程加受控工作线程、必要的独立子进程架构。
运行单元	运行方式	职责
HCSP 主程序	主进程	窗口、导航、用户操作
Application Service	主进程	业务服务调用
Task Scheduler	主进程中的服务	统一任务管理
Image Worker	工作线程	图片处理
Video Worker	工作线程或受控子进程	视频处理
Camera Worker	独立工作线程	实时采集和处理
AI Planner	工作线程	调用本地或云端 LLM
LLM Server	可选独立进程	本地大模型推理
FFmpeg	独立子进程	视频解码、编码、音视频封装
Model Runtime	按需在进程中运行	ONNX、PyTorch 推理
External API Client	工作线程/异步请求	调用云端模型
Virtual Camera	独立输出模块	向其他软件发送画面
不建议把所有功能都做成单独的 Windows 服务。

很多功能并不需要独立进程，过度拆分只会增加通信、打包、部署和资源管理的复杂度。
3.2 启动架构
软件启动以后必须经过统一初始化过程。
#chatgpt-mermaid-_r_4vq_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_4vq_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_4vq_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_4vq_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_4vq_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vq_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_4vq_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_4vq_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_4vq_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_4vq_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_4vq_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_4vq_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4vq_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4vq_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_4vq_ p{margin:0;}#chatgpt-mermaid-_r_4vq_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vq_ .cluster-label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vq_ .cluster-label span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vq_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-_r_4vq_ .label text,#chatgpt-mermaid-_r_4vq_ span{fill:rgb(13, 13, 13);color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vq_ .node rect,#chatgpt-mermaid-_r_4vq_ .node circle,#chatgpt-mermaid-_r_4vq_ .node ellipse,#chatgpt-mermaid-_r_4vq_ .node polygon,#chatgpt-mermaid-_r_4vq_ .node path{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_4vq_ .rough-node .label text,#chatgpt-mermaid-_r_4vq_ .node .label text,#chatgpt-mermaid-_r_4vq_ .image-shape .label,#chatgpt-mermaid-_r_4vq_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-_r_4vq_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-_r_4vq_ .rough-node .label,#chatgpt-mermaid-_r_4vq_ .node .label,#chatgpt-mermaid-_r_4vq_ .image-shape .label,#chatgpt-mermaid-_r_4vq_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-_r_4vq_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-_r_4vq_ .root .anchor path{fill:rgb(143, 143, 143)!important;stroke-width:0;stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4vq_ .arrowheadPath{fill:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4vq_ .edgePath .path{stroke:rgb(143, 143, 143);stroke-width:1px;}#chatgpt-mermaid-_r_4vq_ .flowchart-link{stroke:rgb(143, 143, 143);fill:none;}#chatgpt-mermaid-_r_4vq_ .edgeLabel{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_4vq_ .edgeLabel p{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_4vq_ .edgeLabel rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_4vq_ .labelBkg{background-color:rgba(252, 252, 252, 0.5);}#chatgpt-mermaid-_r_4vq_ .cluster rect{fill:rgb(243, 243, 243);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_4vq_ .cluster text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vq_ .cluster span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vq_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(243, 243, 243);border:1px solid rgba(0, 0, 0, 0.1);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-_r_4vq_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vq_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-_r_4vq_ .icon-shape,#chatgpt-mermaid-_r_4vq_ .image-shape{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_4vq_ .icon-shape p,#chatgpt-mermaid-_r_4vq_ .image-shape p{background-color:rgb(252, 252, 252);padding:2px;}#chatgpt-mermaid-_r_4vq_ .icon-shape .label rect,#chatgpt-mermaid-_r_4vq_ .image-shape .label rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_4vq_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-_r_4vq_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-_r_4vq_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_4vq_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_4vq_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_4vq_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_4vq_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4vq_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_4vq_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_4vq_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_4vq_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4vq_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_4vq_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_4vq_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4vq_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_4vq_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_4vq_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4vq_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_4vq_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4vq_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_4vq_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_4vq_ .node tspan[font-weight="normal"],#chatgpt-mermaid-_r_4vq_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-_r_4vq_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-width:1px;}#chatgpt-mermaid-_r_4vq_ .node rect,#chatgpt-mermaid-_r_4vq_ .node circle,#chatgpt-mermaid-_r_4vq_ .node ellipse,#chatgpt-mermaid-_r_4vq_ .node polygon,#chatgpt-mermaid-_r_4vq_ .node path{fill:rgb(229, 243, 255);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_4vq_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-_r_4vq_ .mermaid-decision .label-container{fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-dasharray:2,2;}#chatgpt-mermaid-_r_4vq_ .edgePaths .flowchart-link{stroke:rgb(143, 143, 143);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-_r_4vq_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4vq_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}启动 HCSP加载程序配置初始化数据目录初始化数据库检查运行环境检查 Python / Qt / ONNX检查 CPU / GPU / RAM检查 FFmpeg扫描本地模型建立工具注册表检查 API 配置检查摄像头和虚拟摄像头生成真实系统状态进入主界面按用户任务按需加载模型





启动时应该检查什么
运行环境：
- 操作系统版本。
- Python 运行环境或打包程序运行库。
- Qt 组件。
- OpenCV。
- ONNX Runtime。
- PyTorch（可选）。
- FFmpeg。
模型状态：
- 模型目录是否存在。
- 模型文件是否完整。
- SHA256 是否匹配可信清单。
- 模型是否能够加载。
- 当前推理后端是否可用。
- 是否已经执行实际推理测试。
外部服务状态：
- API 配置是否存在。
- API 密钥是否存在。
- 地址是否可访问。
- 模型是否支持指定能力。
需要注意：启动时可以检查系统和配置，但不应该把所有大型模型同时加载到内存中。建议采用按需加载、任务结束后按资源压力释放的方式。
四、统一任务执行流程
这是图片、视频、摄像头、AI 工作台和生成式 AI 都必须遵循的共同流程。
4.1 最终统一流程
#chatgpt-mermaid-_r_4vr_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_4vr_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_4vr_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_4vr_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_4vr_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vr_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_4vr_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_4vr_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_4vr_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_4vr_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_4vr_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_4vr_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4vr_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4vr_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_4vr_ p{margin:0;}#chatgpt-mermaid-_r_4vr_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vr_ .cluster-label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vr_ .cluster-label span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vr_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-_r_4vr_ .label text,#chatgpt-mermaid-_r_4vr_ span{fill:rgb(13, 13, 13);color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vr_ .node rect,#chatgpt-mermaid-_r_4vr_ .node circle,#chatgpt-mermaid-_r_4vr_ .node ellipse,#chatgpt-mermaid-_r_4vr_ .node polygon,#chatgpt-mermaid-_r_4vr_ .node path{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_4vr_ .rough-node .label text,#chatgpt-mermaid-_r_4vr_ .node .label text,#chatgpt-mermaid-_r_4vr_ .image-shape .label,#chatgpt-mermaid-_r_4vr_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-_r_4vr_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-_r_4vr_ .rough-node .label,#chatgpt-mermaid-_r_4vr_ .node .label,#chatgpt-mermaid-_r_4vr_ .image-shape .label,#chatgpt-mermaid-_r_4vr_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-_r_4vr_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-_r_4vr_ .root .anchor path{fill:rgb(143, 143, 143)!important;stroke-width:0;stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4vr_ .arrowheadPath{fill:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4vr_ .edgePath .path{stroke:rgb(143, 143, 143);stroke-width:1px;}#chatgpt-mermaid-_r_4vr_ .flowchart-link{stroke:rgb(143, 143, 143);fill:none;}#chatgpt-mermaid-_r_4vr_ .edgeLabel{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_4vr_ .edgeLabel p{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_4vr_ .edgeLabel rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_4vr_ .labelBkg{background-color:rgba(252, 252, 252, 0.5);}#chatgpt-mermaid-_r_4vr_ .cluster rect{fill:rgb(243, 243, 243);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_4vr_ .cluster text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vr_ .cluster span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vr_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(243, 243, 243);border:1px solid rgba(0, 0, 0, 0.1);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-_r_4vr_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_4vr_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-_r_4vr_ .icon-shape,#chatgpt-mermaid-_r_4vr_ .image-shape{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_4vr_ .icon-shape p,#chatgpt-mermaid-_r_4vr_ .image-shape p{background-color:rgb(252, 252, 252);padding:2px;}#chatgpt-mermaid-_r_4vr_ .icon-shape .label rect,#chatgpt-mermaid-_r_4vr_ .image-shape .label rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_4vr_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-_r_4vr_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-_r_4vr_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_4vr_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_4vr_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_4vr_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_4vr_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4vr_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_4vr_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_4vr_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_4vr_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4vr_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_4vr_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_4vr_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4vr_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_4vr_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_4vr_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4vr_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_4vr_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_4vr_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_4vr_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_4vr_ .node tspan[font-weight="normal"],#chatgpt-mermaid-_r_4vr_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-_r_4vr_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-width:1px;}#chatgpt-mermaid-_r_4vr_ .node rect,#chatgpt-mermaid-_r_4vr_ .node circle,#chatgpt-mermaid-_r_4vr_ .node ellipse,#chatgpt-mermaid-_r_4vr_ .node polygon,#chatgpt-mermaid-_r_4vr_ .node path{fill:rgb(229, 243, 255);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_4vr_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-_r_4vr_ .mermaid-decision .label-container{fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-dasharray:2,2;}#chatgpt-mermaid-_r_4vr_ .edgePaths .flowchart-link{stroke:rgb(143, 143, 143);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-_r_4vr_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_4vr_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}用户发起任务创建任务记录输入素材检查识别任务类型素材分析生成处理计划策略与参数验证依赖是否满足阻塞任务并说明原因显示计划和预估资源用户确认进入统一任务队列检查资源与模型状态执行工作流步骤记录真实进度和检查点结果质量检查质量是否通过文件完整性与输出验收是否允许返工生成定向修复方案标记质量不合格最终文件验证标记交付失败登记成果和保存项目任务完成否是是否是否否是





4.2 任务状态机
建议所有模块使用统一的状态定义。
状态	含义
created	任务刚建立
validating	正在验证输入
analyzing	素材分析
planning	AI 规划
waiting_confirmation	等待用户确认
blocked	缺少依赖或配置
queued	已进入队列
preparing	正在准备模型和资源
running	正在执行
checkpointing	正在保存检查点
quality_checking	质量检查
reworking	定向返工
exporting	正在导出
succeeded	全部验收通过
failed	执行失败
cancelled	已取消
interrupted	程序中断
waiting_resource	资源不足，等待资源
其中最重要的是：

任务运行成功与最终交付成功不是同一件事。

例如，视频逐帧处理可能全部完成，但音轨封装失败，最终文件无法正常播放。

这种情况应该是 failed 或待修复状态，而不能显示 succeeded。
4.3 任务完成的必要条件
只有全部条件满足，才能进入最终成功状态：
1. 所有必要处理步骤实际执行。
2. 所使用的模型实际完成推理。
3. 没有未解决的强制质量问题。
4. 输出文件实际存在。
5. 文件可以正常读取或解码。
6. 文件格式、大小、分辨率符合要求。
7. 视频需要检查帧率、时长和音轨。
8. 项目和成果记录成功保存。
9. 对应报告成功生成。
10. 任务状态正确持久化。
五、各项核心功能的完整执行链
5.1 图片合成中心







14




图片合成是整个 HCSP 最重要的基础能力。

建议采用以下执行链。
#chatgpt-mermaid-_r_50j_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_50j_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_50j_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_50j_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_50j_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_50j_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_50j_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_50j_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_50j_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_50j_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_50j_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_50j_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_50j_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_50j_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_50j_ p{margin:0;}#chatgpt-mermaid-_r_50j_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_50j_ .cluster-label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_50j_ .cluster-label span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_50j_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-_r_50j_ .label text,#chatgpt-mermaid-_r_50j_ span{fill:rgb(13, 13, 13);color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_50j_ .node rect,#chatgpt-mermaid-_r_50j_ .node circle,#chatgpt-mermaid-_r_50j_ .node ellipse,#chatgpt-mermaid-_r_50j_ .node polygon,#chatgpt-mermaid-_r_50j_ .node path{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_50j_ .rough-node .label text,#chatgpt-mermaid-_r_50j_ .node .label text,#chatgpt-mermaid-_r_50j_ .image-shape .label,#chatgpt-mermaid-_r_50j_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-_r_50j_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-_r_50j_ .rough-node .label,#chatgpt-mermaid-_r_50j_ .node .label,#chatgpt-mermaid-_r_50j_ .image-shape .label,#chatgpt-mermaid-_r_50j_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-_r_50j_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-_r_50j_ .root .anchor path{fill:rgb(143, 143, 143)!important;stroke-width:0;stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_50j_ .arrowheadPath{fill:rgb(143, 143, 143);}#chatgpt-mermaid-_r_50j_ .edgePath .path{stroke:rgb(143, 143, 143);stroke-width:1px;}#chatgpt-mermaid-_r_50j_ .flowchart-link{stroke:rgb(143, 143, 143);fill:none;}#chatgpt-mermaid-_r_50j_ .edgeLabel{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_50j_ .edgeLabel p{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_50j_ .edgeLabel rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_50j_ .labelBkg{background-color:rgba(252, 252, 252, 0.5);}#chatgpt-mermaid-_r_50j_ .cluster rect{fill:rgb(243, 243, 243);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_50j_ .cluster text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_50j_ .cluster span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_50j_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(243, 243, 243);border:1px solid rgba(0, 0, 0, 0.1);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-_r_50j_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_50j_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-_r_50j_ .icon-shape,#chatgpt-mermaid-_r_50j_ .image-shape{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_50j_ .icon-shape p,#chatgpt-mermaid-_r_50j_ .image-shape p{background-color:rgb(252, 252, 252);padding:2px;}#chatgpt-mermaid-_r_50j_ .icon-shape .label rect,#chatgpt-mermaid-_r_50j_ .image-shape .label rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_50j_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-_r_50j_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-_r_50j_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_50j_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_50j_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_50j_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_50j_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_50j_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_50j_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_50j_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_50j_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_50j_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_50j_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_50j_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_50j_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_50j_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_50j_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_50j_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_50j_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_50j_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_50j_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_50j_ .node tspan[font-weight="normal"],#chatgpt-mermaid-_r_50j_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-_r_50j_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-width:1px;}#chatgpt-mermaid-_r_50j_ .node rect,#chatgpt-mermaid-_r_50j_ .node circle,#chatgpt-mermaid-_r_50j_ .node ellipse,#chatgpt-mermaid-_r_50j_ .node polygon,#chatgpt-mermaid-_r_50j_ .node path{fill:rgb(229, 243, 255);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_50j_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-_r_50j_ .mermaid-decision .label-container{fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-dasharray:2,2;}#chatgpt-mermaid-_r_50j_ .edgePaths .flowchart-link{stroke:rgb(143, 143, 143);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-_r_50j_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_50j_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}导入来源照片来源图片解码检测来源人脸选择正确来源人脸提取身份特征来源脸质量检查导入目标照片目标图片解码检测全部目标人脸用户指定目标人物目标人脸对齐人脸交换引擎生成人脸交换结果人脸遮罩边缘保护与融合肤色和光照匹配可选人脸修复身份及视觉质量检查是否合格定向调整参数输出最终图片重新读取图片验证保存成果及处理报告否是





每个阶段的具体要求
第一阶段：来源素材分析
- 检测来源人脸数量。
- 识别脸部位置和关键点。
- 计算身份特征。
- 检查模糊、曝光和遮挡。
- 对多张来源图片进行身份一致性分析。
第二阶段：目标人脸检测
- 检测目标图片全部人脸。
- 生成独立的人脸编号。
- 显示人脸框、关键点和质量。
- 支持用户指定人物。
- 支持重新检测和手动调整。
第三阶段：模型交换

实际运行：

ArcFace → 身份特征 → Inswapper → 目标人脸交换结果

不能因为模型文件存在，就认为推理成功。

第四阶段：融合处理

建议使用：
- 人脸遮罩。
- 发际线和轮廓保护。
- 遮罩羽化。
- 颜色匹配。
- LAB 色彩空间校正。
- 光照和阴影匹配。
- 必要时进行 OpenCV seamlessClone 等融合处理。
第五阶段：增强

可选：
- GFPGAN。
- CodeFormer。
- Real-ESRGAN。
- 自适应锐化和降噪。
AI 增强缺失时应该明确显示实际降级算法，不应该把普通锐化标记成 AI 人脸修复。

第六阶段：最终效果验证

至少检查：
质量项目	验收要求
身份	保留来源身份特征
五官	没有明显比例错位
轮廓	不能明显出现椭圆边缘
发际线	尽量自然
下巴	过渡协调
肤色	不出现明显色块
光照	不出现亮度断层
细节	避免过度磨皮
背景	不应被错误改变
输出	可以重新读取并显示
最终输出不能覆盖原始目标图片。

建议每次处理建立独立版本：
Project/
  sources/
  targets/
  face_data/
  previews/
  outputs/
    image_001/
      v001/
      v002/
      v003/
  reports/


5.2 视频合成中心




13






视频合成不能简单理解成逐帧调用图片合成。

必须具有独立的帧管理、时间戳、跟踪、连续性、断点续跑和音视频封装能力。
完整执行链
#chatgpt-mermaid-_r_51v_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_51v_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_51v_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_51v_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_51v_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_51v_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_51v_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_51v_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_51v_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_51v_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_51v_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_51v_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_51v_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_51v_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_51v_ p{margin:0;}#chatgpt-mermaid-_r_51v_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_51v_ .cluster-label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_51v_ .cluster-label span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_51v_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-_r_51v_ .label text,#chatgpt-mermaid-_r_51v_ span{fill:rgb(13, 13, 13);color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_51v_ .node rect,#chatgpt-mermaid-_r_51v_ .node circle,#chatgpt-mermaid-_r_51v_ .node ellipse,#chatgpt-mermaid-_r_51v_ .node polygon,#chatgpt-mermaid-_r_51v_ .node path{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_51v_ .rough-node .label text,#chatgpt-mermaid-_r_51v_ .node .label text,#chatgpt-mermaid-_r_51v_ .image-shape .label,#chatgpt-mermaid-_r_51v_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-_r_51v_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-_r_51v_ .rough-node .label,#chatgpt-mermaid-_r_51v_ .node .label,#chatgpt-mermaid-_r_51v_ .image-shape .label,#chatgpt-mermaid-_r_51v_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-_r_51v_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-_r_51v_ .root .anchor path{fill:rgb(143, 143, 143)!important;stroke-width:0;stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_51v_ .arrowheadPath{fill:rgb(143, 143, 143);}#chatgpt-mermaid-_r_51v_ .edgePath .path{stroke:rgb(143, 143, 143);stroke-width:1px;}#chatgpt-mermaid-_r_51v_ .flowchart-link{stroke:rgb(143, 143, 143);fill:none;}#chatgpt-mermaid-_r_51v_ .edgeLabel{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_51v_ .edgeLabel p{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_51v_ .edgeLabel rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_51v_ .labelBkg{background-color:rgba(252, 252, 252, 0.5);}#chatgpt-mermaid-_r_51v_ .cluster rect{fill:rgb(243, 243, 243);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_51v_ .cluster text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_51v_ .cluster span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_51v_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(243, 243, 243);border:1px solid rgba(0, 0, 0, 0.1);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-_r_51v_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_51v_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-_r_51v_ .icon-shape,#chatgpt-mermaid-_r_51v_ .image-shape{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_51v_ .icon-shape p,#chatgpt-mermaid-_r_51v_ .image-shape p{background-color:rgb(252, 252, 252);padding:2px;}#chatgpt-mermaid-_r_51v_ .icon-shape .label rect,#chatgpt-mermaid-_r_51v_ .image-shape .label rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_51v_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-_r_51v_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-_r_51v_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_51v_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_51v_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_51v_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_51v_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_51v_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_51v_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_51v_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_51v_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_51v_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_51v_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_51v_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_51v_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_51v_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_51v_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_51v_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_51v_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_51v_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_51v_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_51v_ .node tspan[font-weight="normal"],#chatgpt-mermaid-_r_51v_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-_r_51v_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-width:1px;}#chatgpt-mermaid-_r_51v_ .node rect,#chatgpt-mermaid-_r_51v_ .node circle,#chatgpt-mermaid-_r_51v_ .node ellipse,#chatgpt-mermaid-_r_51v_ .node polygon,#chatgpt-mermaid-_r_51v_ .node path{fill:rgb(229, 243, 255);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_51v_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-_r_51v_ .mermaid-decision .label-container{fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-dasharray:2,2;}#chatgpt-mermaid-_r_51v_ .edgePaths .flowchart-link{stroke:rgb(143, 143, 143);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-_r_51v_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_51v_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}导入视频FFprobe 媒体信息分析检查音轨和编码计算视频时间轴识别镜头切换建立处理片段按需读取视频帧关键帧检测人脸跟踪和身份关联目标是否确认重新检测或保留原始帧人脸交换融合与增强时序平滑帧质量验证分段编码保存检查点分段合并恢复原始音轨最终视频编码视频重新解码验证音画同步检查保存最终成果否是





特别需要注意的技术问题
1. 关键帧检测与跟踪

建议采用：
- 关键帧全量检测。
- 非关键帧光流跟踪。
- 人脸轨迹关联。
- 身份特征辅助重新识别。
- 目标丢失状态管理。
- 场景切换后重新建立轨迹。
不能每一帧都独立寻找最大人脸并进行交换，否则容易出现人脸跳变和错误身份关联。

2. 时序稳定

建议继续使用和完善：
- app/core/tracking.py
- app/core/temporal_smoothing.py
- app/core/scene_change.py
- app/core/occlusion.py
重点管理：
- 人脸位置。
- 人脸尺寸。
- 关键点移动。
- 遮罩变化。
- 肤色变化。
- 短暂遮挡。
- 重新出现。
3. 跟踪状态机
状态	具体执行逻辑
SEARCHING	搜索目标人脸
CONFIRMED	确认目标身份
TRACKING	正常跟踪
TEMPORARY_LOST	短暂丢失，保留历史状态
REDETECTING	扩大搜索范围
REIDENTIFIED	重新确认身份
RECOVERED	恢复正常处理
FAILED	超过恢复限制，停止错误处理
当程序不确定某张脸是不是目标时，应该停止对该张脸进行交换，而不是强行使用以前的坐标。

4. 断点续跑

每个视频任务需要保存：
- 原始输入文件签名。
- 输出目标路径。
- 处理参数。
- 模型版本。
- 分段编号。
- 已完成帧范围。
- 各分段校验结果。
- 当前处理状态。
- 失败原因。
输入文件或关键参数发生变化时，旧检查点不得直接作为有效续跑依据。

5. 音视频封装

建议让 FFmpeg 专门负责：
- 读取媒体信息。
- 视频解码。
- 音轨抽取。
- 分段拼接。
- 音轨合并。
- 输出编码。
- 完整性验证。
在编码条件允许时，可以对原始音轨采用 stream copy，减少不必要的音质损失；需要重新采样或改变格式时再转码。FFmpeg 官方文档明确区分了 stream copy 与重新编码两种方式。
ffmpeg.org+1

最终验收
不只是检查输出 MP4 是否存在，还必须：
- 重新打开。
- 实际解码抽检。
- 检查总帧数。
- 检查时长。
- 检查帧率。
- 检查音轨。
- 检查音画同步。
- 检查黑屏和异常帧。
- 检查分段拼接边界。
- 播放最终视频。
5.3 实时摄像头合成




12






实时摄像头必须与长视频处理分开。

长视频强调完整性，实时摄像头强调低延迟和持续运行。
实际执行链
摄像头设备
    ↓
Camera Capture
    ↓
有界帧缓冲
    ↓
人脸检测
    ↓
目标身份识别
    ↓
实时人脸跟踪
    ↓
人脸交换引擎
    ↓
遮罩融合
    ↓
时序平滑
    ↓
输出显示
    ↓
虚拟摄像头
    ↓
OBS / 浏览器 / 其他应用


实时处理采用三线程设计
线程	功能
Camera Capture	不断采集摄像头画面
AI Processing	执行检测、跟踪、交换
Output Renderer	显示和输出处理结果
其中应该采用有界队列。

CPU-only 环境处理速度不足时，应优先丢弃过期帧，而不是无限堆积视频帧。
实时状态显示
建议显示：
指标	含义
Input FPS	摄像头采集帧率
Inference FPS	实际 AI 推理帧率
Output FPS	实际输出帧率
Latency	输入到输出延迟
Queue Size	当前待处理帧数
Face Count	检测到的人脸数
Tracking	当前跟踪状态
Model	正在使用的模型
CPU	CPU 占用
Memory	内存占用
不能将重复上一帧显示成新推理结果。
虚拟摄像头
可继续采用 HCSP 当前的：
- app/core/vcam.py
- app/core/realtime.py
输出驱动与摄像头采集应当相互独立。

如果虚拟摄像头组件不可用，普通实时预览仍然可以正常使用，但虚拟摄像头功能必须显示不可用原因。
5.4 AI 自动合成工作台




14






这是整个 HCSP 最值得做深的功能。

最终它应该成为完整的 AI 任务编排器。

它既不是普通聊天机器人，也不是一个直接让 AI 执行所有代码的 Agent。
工作台应该怎样工作
用户输入：
使用来源照片作为授权身份参考，对我上传的视频进行人脸合成，尽量保留目标人物的原有动作、表情、背景和音轨，最终输出高清视频。

AI 工作台必须经历以下步骤：

第一步：解析要求

识别：
- 任务类型：视频合成。
- 来源素材：图片。
- 目标素材：视频。
- 合成类型：传统人脸交换。
- 质量要求：身份、融合、连续性。
- 输出要求：MP4。
- 音轨要求：保留原音轨。
第二步：素材分析

调用：
media.probe
detect_faces
embed_identity
vision.inspect


获取真实素材信息。

第三步：生成执行计划

例如：
{
  "task_type": "video_swap",
  "capability": "swap_faces",
  "steps": [
    "analyze_source",
    "analyze_target",
    "select_target_identity",
    "check_models",
    "track_faces",
    "swap_faces",
    "blend_fusion",
    "temporal_smoothing",
    "restore_faces",
    "quality_check",
    "encode_video",
    "mux_audio",
    "verify_output"
  ],
  "output": {
    "format": "mp4",
    "preserve_audio": true
  }
}


这是一个结构示例，最终必须由 HCSP 的正式计划 Schema 校验。

第四步：计划验证

不能让 LLM 直接运行自己生成的任意工具名称。

必须检查：
- 工具是否存在。
- 模型是否可用。
- 参数是否合法。
- 输入素材是否真实存在。
- 模型是否支持 CPU。
- 内存是否满足要求。
- API 是否有权限。
- 是否存在需要用户确认的步骤。
第五步：执行

将计划提交至统一任务队列。

每一步必须使用注册中心的真实执行器。

第六步：质量检查

调用质量系统。

不符合要求时，可以针对具体缺陷重新调整参数和处理步骤。

第七步：交付

保存：
- 最终图片或视频。
- 中间版本。
- 处理报告。
- 任务执行记录。
- 所使用模型与参数。
- 质量检测结果。
工作台必须区分三类能力
类型	实际执行者
AI 理解和规划	DeepSeek、Gemini、本地 LLM
本地媒体处理	OpenCV、ONNX、FFmpeg
云端生成	图像生成、视频生成 API
例如，用户要求生成一段新视频时，工作台不能调用普通视频换脸任务，然后把结果标记为文生视频。

规划成功不代表任务完成，工具执行成功也不代表最终成果验收成功。

HCSP 当前 app/ai/workbench.py、workbench_runner.py、planner.py、policy.py 和 toolcall.py 已经具备这一架构的部分基础，应该优先完善它们之间的数据和状态统一。
六、AI 模型中心的完整运行逻辑
模型中心必须成为整个项目的模型生命周期管理系统。
6.1 模型状态不能只有已安装和未安装
建议使用以下状态：
状态	判定标准
not_downloaded	文件不存在
downloading	下载中
downloaded	下载完成，但未校验
verified	哈希检查通过
installed	已正确安装
loading	正在加载
loaded	推理引擎加载成功
testing	正在执行实际测试
ready	测试推理通过
failed	下载、安装或加载失败
unloaded	已卸载
只有 ready 才应该标记为可用于正式任务。
6.2 模型分工
模型或引擎	最终作用	重要说明
YuNet	人脸检测	轻量人脸检测
ArcFace	人脸身份特征	输出身份特征向量
Inswapper	人脸交换	核心交换模型
GFPGAN	人脸修复	可选增强
CodeFormer	人脸修复	可选增强
Real-ESRGAN	超分辨率	可选增强
SAM2	精细分割	作为可选能力
LLM	任务理解	不负责实际像素级合成
FLUX	图片生成	生成式扩展
Wan	视频生成	生成式扩展
其中不同模型的许可证、权重来源和使用条件必须分别记录，不能因为 Python 代码使用某种开源许可证，就认为权重也可以自由商用。
6.3 模型实际加载流程
获取模型清单
   ↓
检查模型下载地址
   ↓
下载模型
   ↓
计算 SHA256
   ↓
验证模型来源
   ↓
移动至正式模型目录
   ↓
加载 ONNX / PyTorch
   ↓
检查输入输出规格
   ↓
选择 CPU / GPU Provider
   ↓
执行真实测试推理
   ↓
检查输出张量
   ↓
标记 READY


下载完成、安装完成、加载成功、推理成功是四个不同的环节。
七、API 配置应该怎么设计
这一部分建议作为 HCSP 独立的重要子系统。

目前 HCSP 已经具有：
- app/core/api_providers.py
- app/core/api_usage.py
- app/ai/cloud_llm.py
- app/ai/generative.py
- app/core/secret_store.py
- app/core/auth_config.py
因此，最终不要再创建第二套互不关联的 API 配置中心。

应该将现有 API 配置统一扩展成一个真正的 Provider Manager。
7.1 API 提供商应该怎样分类
建议分成五大类。
1. 任务规划与文字理解


DeepSeek

自然语言理解、工作流规划、任务结构化

API 平台 · 官方文档




Google Gemini

图像理解、复杂素材分析、多模态辅助判断

官方 API 文档


2. 本地大语言模型


llama.cpp

离线规划、离线文字分析、结构化输出

项目仓库


3. 图像生成 API


FLUX

文生图、参考图片和场景素材生成

项目资料


4. 视频生成 API


Wan

文生视频、图生视频、镜头生成

项目仓库


5. 其他外部生成服务

支持 Vidu、阿里云模型服务和其他提供异步图片/视频任务接口的平台，但必须分别开发协议适配器，不能假设所有服务都兼容同一个 API。

上述只是最终可支持的服务范围。具体版本、可用模型 ID 和计费以各服务商当前提供的接口为准。
7.2 API 统一配置中心
每一个 Provider 至少应该包括以下信息：
配置字段	作用
provider_id	唯一服务商标识
display_name	界面显示名称
enabled	是否启用
provider_type	LLM、Vision、Image、Video
protocol	接口协议
base_url	API 服务地址
api_key_ref	密钥引用
model_id	实际调用模型
timeout	请求超时
connect_timeout	连接超时
max_retries	最大重试次数
concurrency	最大并发
rate_limit	请求频率限制
default_roles	可以承担的默认任务角色
max_budget	费用预算限制
status	实际服务状态
last_tested_at	最近测试时间
必须额外支持的配置
- 连接测试。
- 鉴权测试。
- 模型测试。
- 实际文字推理测试。
- 图片理解测试。
- 图片生成测试。
- 视频生成任务测试。
- 请求历史。
- 错误日志。
- 费用统计。
- 限流保护。
- 服务商切换。
- 失败备用服务。
- 密钥轮换。
7.3 不同 API 不能全部使用同一种接口
这是 API 设计里面非常重要的一点。
服务	建议协议
DeepSeek	OpenAI Chat Completions 兼容协议
Gemini	原生 Gemini API / Interactions API 适配器
llama.cpp	OpenAI 兼容 Chat Completions
云端图像生成	独立 Image Generation Adapter
云端视频生成	独立异步 Video Job Adapter
自定义模型服务	根据实际服务协议开发
DeepSeek 官方当前文档提供 OpenAI 兼容接入方式，基础地址为 https://api.deepseek.com；具体模型名称应从服务商当前文档获取，不能继续把旧模型 ID 永久写死。
DeepSeek API Docs+1


Google 当前推荐新开发的复杂多模态及 Agent 工作流考虑 Interactions API，同时 GenerateContent API 仍然受到支持。因此建议 HCSP 保留原生 API 适配能力，不要只设计一个通用 OpenAI 接口就认为所有 Gemini 能力都能覆盖。
docs.cloud.google.com+1


llama.cpp 的服务端支持 /v1/chat/completions，并支持流式输出和一定范围的结构化输出能力，但仍需要匹配模型的 Chat Template，并实测工具调用兼容性。
GitHub

7.4 推荐的 Provider 配置结构
以下为最终逻辑配置模板，需要由现有 api_providers.py 统一管理并适配实际存储，不是声称当前程序已经直接读取这份 YAML。
api:
  schema_version: 1

  providers:

    deepseek:
      enabled: false
      type: llm
      protocol: openai_chat_completions

      base_url: https://api.deepseek.com
      model: ${DEEPSEEK_MODEL}
      api_key_env: HCSP_API_KEY_DEEPSEEK

      timeout_seconds: 120
      connect_timeout_seconds: 15
      max_retries: 2
      concurrency: 2

    gemini:
      enabled: false
      type: multimodal
      protocol: gemini_native

      base_url: ""
      model: ${GEMINI_MODEL}
      api_key_env: HCSP_API_KEY_GEMINI

      timeout_seconds: 120
      max_retries: 2
      concurrency: 1

    local_llm:
      enabled: true
      type: llm
      protocol: openai_chat_completions

      base_url: http://127.0.0.1:8080/v1
      model: ${LOCAL_LLM_MODEL}
      api_key_env: HCSP_LOCAL_LLM_API_KEY

      timeout_seconds: 180
      max_retries: 0
      concurrency: 1

    image_provider:
      enabled: false
      type: image_generation
      protocol: provider_specific

      base_url: ""
      model: ""
      api_key_env: HCSP_IMAGE_API_KEY

      timeout_seconds: 300
      max_retries: 1
      concurrency: 1

    video_provider:
      enabled: false
      type: video_generation
      protocol: asynchronous_job

      base_url: ""
      model: ""
      api_key_env: HCSP_VIDEO_API_KEY

      submit_timeout_seconds: 60
      job_timeout_seconds: 1800
      poll_interval_seconds: 10
      max_retries: 1
      concurrency: 1

  default_roles:

    task_planning:
      primary: local_llm
      fallback: deepseek

    image_understanding:
      primary: gemini

    image_generation:
      primary: image_provider

    video_generation:
      primary: video_provider


需要强调：
- 没有 API Key 的服务应显示未配置，而不是显示连接成功。
- 本地 LLM 是否可用取决于实际服务进程。
- 云端生成服务是否可用取决于真实的任务提交、查询和下载链路。
- 视频生成应采用异步任务模式，不能长时间阻塞桌面主线程。
7.5 API 密钥管理
推荐密钥优先顺序：
1. 系统安全凭据库。
2. Windows DPAPI 加密存储。
3. 部署时注入的环境变量。
4. 不保存密钥，只在使用时由用户输入。
绝不应该把明文 API Key 写入：
- Git 仓库。
- README。
- 测试报告。
- 程序日志。
- 项目成果报告。
- ZIP 中的真实配置。
HCSP 当前已有环境变量优先、DPAPI 加密存储的思路，应当保留并统一管理。
7.6 API 连接测试必须分成六个等级
API 真实性验证
1. 配置检测
   
   检查 URL、模型 ID、协议和必要参数。
2. 网络检测
   
   实际访问 API 服务地址，检查网络和 TLS。
3. 身份认证
   
   确认 API Key 是否有效。
4. 模型检测
   
   确认模型存在且具备调用权限。
5. 真实推理
   
   实际发送输入，获取模型响应。
6. 能力检测
   
   对应测试结构化输出、图片处理、图片生成或视频任务等真正需要的功能。

最终 API 管理页面应该分别显示：

配置完整 / 网络正常 / 鉴权成功 / 模型可用 / 推理通过 / 功能测试通过

不能全部折叠成一个绿色的连接成功。
八、AI 规划器和 Agent 应该如何控制工具
这是避免 AI 工作台出现错误调用、无限重试以及不正确执行的关键。
8.1 AI 只能负责规划
实际流程：
用户需求
   ↓
LLM 理解
   ↓
生成结构化计划
   ↓
HCSP Planner
   ↓
Policy 参数校验
   ↓
检查工具白名单
   ↓
检查能力和依赖
   ↓
用户确认
   ↓
任务调度器
   ↓
真实工具执行


LLM 不能直接：
- 执行任意 Python 代码。
- 执行 Shell 命令。
- 运行任意 EXE。
- 修改任意系统文件。
- 下载没有登记的模型。
- 直接控制数据库。
- 访问没有授权的文件。
- 修改未经确认的核心配置。
8.2 工具调用必须有白名单
举例：
ALLOWED_TOOLS = {    "detect_faces",    "embed_identity",    "swap_faces",    "blend_fusion",    "restore_faces",    "track_faces",    "evaluate_quality",    "replace_background",}


这只是核心能力的示意名单，具体调用还应受任务类型、用户权限和工具能力状态约束。

HCSP 当前 app/ai/toolcall.py 已有工具白名单和参数策略设计，应该继续完善。
8.3 失败以后不能无限重试
建议：
- 模型加载错误：停止任务，报告模型问题。
- API 鉴权失败：不反复请求，要求修正配置。
- 参数错误：返回规划器重新生成合法参数。
- 人脸质量不达标：尝试有限次数的针对性修复。
- 内存不足：释放资源或等待用户降低处理规格。
- 文件编码失败：定位具体编码器问题。
- 网络中断：按请求类型和幂等性决定是否重试。
自动返工应该有：
- 最大轮次。
- 最大时间预算。
- 最大额外资源消耗。
- 无改善停止条件。
- 用户手动中止入口。
九、统一质量检测系统
我建议把质量检测作为独立引擎，而不是散布在图片、视频和 AI 工作台的代码中。

HCSP 已经具有：
- app/core/quality_assessment.py
- app/core/quality_expression.py
- app/pipeline/quality_loop.py
- app/core/illumination_match.py
- app/core/occlusion.py
这些模块应该统一成为一个质量服务。
9.1 图片质量
项目	检查内容
身份一致性	ArcFace 特征相似度
五官结构	关键点及位置关系
脸部完整性	缺失、变形、异常结构
融合边缘	轮廓、边缘断层
颜色一致性	肤色与目标区域
光照一致性	亮度和阴影
清晰度	模糊和锐化程度
原始画面	背景和非目标区域保护
9.2 视频质量
在图片质量基础上增加：
- 人脸轨迹稳定性。
- 身份跳变。
- 人脸大小变化。
- 关键点连续性。
- 遮罩闪烁。
- 短暂丢失恢复。
- 场景切换处理。
- 编码异常帧。
- 音画同步。
9.3 质量分数设计
建议将质量分为独立项目，不能简单使用一个总分掩盖严重缺陷。

例如：
质量维度	建议权重
身份一致性	25%
五官结构	20%
融合自然程度	20%
光照与肤色	10%
细节清晰度	10%
姿态与表情保持	10%
背景完整性	5%
以上属于建议的内部初始权重，需要通过固定测试素材集校准。

特别重要的是设置不可通过的硬性门槛：
- 严重身份错误：不合格。
- 严重五官变形：不合格。
- 明显遮罩穿帮：不合格。
- 输出文件损坏：不合格。
- 视频严重身份跳变：不合格。
即使总分很高，只要存在这些严重缺陷，也不能交付。

建议继续保留你此前确定的 85/100 左右质量目标，但必须使用固定测试集进行重复测试，不能把某一次主观判断当成算法已经达标。
十、项目、任务、素材与成果统一管理
整个 HCSP 应使用一套数据系统。

建议 SQLite 作为本地核心数据库，大型图片、视频和模型文件仍然保存在文件系统，不要将大型媒体直接塞进普通数据库字段。
10.1 主要数据实体
数据表	管理内容
projects	项目
scenes	场景与处理方案
materials	输入图片和视频
faces	检测人脸信息
models	模型清单
model_versions	模型版本与哈希
providers	API 服务商
tasks	任务记录
task_steps	每一步执行状态
checkpoints	断点和恢复状态
tool_calls	实际工具调用
quality_reports	质量检测报告
artifacts	最终成果
settings	系统配置
audit_logs	审计日志
api_usage	API 使用量和费用
10.2 项目文件结构
HCSP_DATA/
│
├── config/
│   ├── settings.json
│   ├── api_providers.json
│   └── preferences.json
│
├── models/
│   ├── detection/
│   ├── recognition/
│   ├── swap/
│   ├── restore/
│   ├── enhance/
│   └── generation/
│
├── projects/
│   └── project_xxx/
│       ├── project.json
│       ├── materials/
│       ├── source_faces/
│       ├── target_media/
│       ├── previews/
│       ├── intermediate/
│       ├── checkpoints/
│       ├── outputs/
│       └── reports/
│
├── tasks/
│   ├── queue.json
│   ├── task_history.json
│   └── interrupted/
│
├── cache/
│
├── logs/
│   ├── application.log
│   ├── task.log
│   ├── model.log
│   ├── api.log
│   └── error.log
│
└── database/
    └── hcsp.db


这是一份建议的逻辑目录结构，实施时应继续使用 HCSP 已有的路径管理和项目格式，完成迁移后再决定是否调整物理布局。
十一、用户界面最终布局











17




我建议采用左侧导航栏 + 中央工作区 + 右侧属性面板 + 底部任务栏的统一设计。
11.1 主界面结构
HCSP Studio
本地引擎正常


工作空间

⌂ 项目概览

▧ 图片合成

▣ 视频合成

◉ 实时摄像头

✧ AI 自动工作台

资源管理

▤ AI 模型中心

▣ API 管理

▧ 项目管理

▣ 成果管理

⚙ 系统设置

项目概览
已安装模型实际统计


运行任务实时数据


CPU 使用率实时数据


存储空间实际统计



最近项目
显示真实项目、最后操作时间和成果。
系统运行状态
模型、API、FFmpeg、运行后端和任务状态。


统一任务栏：等待 0 · 运行 0 · 失败 0

系统状态

以上为建议布局示意，数据必须来自实际系统状态。
11.2 页面功能布局
页面	左侧内容	中央区域	右侧面板
项目概览	项目分类	运行概况和最近项目	系统健康状态
图片合成	来源图片、目标图片	合成预览	人脸、模型、参数
视频合成	视频素材和镜头	视频预览、时间轴	跟踪、编码、质量
摄像头	设备选择	实时预览	性能和模型状态
AI 工作台	项目和素材	对话、计划和任务步骤	执行参数和结果
模型中心	模型分类	模型卡片	下载、加载、测试
API 管理	服务商列表	配置及测试	日志和使用量
成果管理	项目和目录	成果缩略图	文件和质量报告
设置	设置分类	当前设置表单	设置说明
页面交互的统一要求
所有页面都统一采用：
1. 输入素材。
2. 配置参数。
3. 检查所需模型。
4. 预览和确认。
5. 执行任务。
6. 显示真实进度。
7. 显示执行结果。
8. 显示质量报告。
9. 保存或导出。
所有操作按钮必须调用实际的业务服务。

未配置的能力应该显示明确的原因，而不能显示一个点击无反应的按钮。

十二、Windows CPU-only 最终部署方案
你的主要部署环境是没有 NVIDIA 显卡的 Windows 虚拟机，所以我建议 HCSP 将 CPU 作为正式的基础运行模式。
12.1 推荐运行组件
组件	推荐用途	是否基础必需
Windows 10/11 x64	桌面运行环境	是
Python 3.12	源码运行环境	源码模式需要
PySide6	桌面 UI	是
OpenCV	图片及视频处理	是
ONNX Runtime CPU	模型推理	是
InsightFace / ArcFace 模型	身份提取	核心合成需要
YuNet	人脸检测	核心合成需要
Inswapper	人脸交换	核心合成需要
FFmpeg	音视频处理	视频完整能力需要
PyTorch CPU	部分增强模型	视模型要求
llama.cpp	本地 LLM	可选
CodeFormer	人脸增强	可选
GFPGAN	人脸增强	可选
Real-ESRGAN	超分辨率	可选
云端 API	AI 规划和生成	可选
12.2 运行等级
我建议把 HCSP 的运行能力划分为三个等级：
基础本地模式
必须具备

图片检测、图片合成、基础融合、项目管理、模型管理、离线视频处理基础能力。
完整本地增强模式
可选安装

本地 LLM、人脸增强、超分辨率、分割、实时处理和虚拟摄像头。
云端增强模式
可选服务

DeepSeek、Gemini、FLUX 托管服务、Wan 托管服务及其他图像视频生成 API。

尤其不要把 FLUX 和 Wan 设定为软件基础启动条件。

在 CPU-only 虚拟机上，本地运行大型生成模型可能非常缓慢，甚至无法满足内存要求。因此应作为独立扩展能力。
12.3 CPU 资源调度
建议初期正式运行保持：
- 图片任务：最多一个主任务。
- 视频任务：最多一个主任务。
- 实时摄像头：独立运行，但需要资源检查。
- LLM：单独资源预算。
- 网络 API：按服务商并发限制运行。
图片、视频、模型推理不能同时无限制增加线程。

HCSP 当前 app/core/job_scheduler.py 采用严格单任务串行调度，是一个适合 CPU-only 基础版本的设计起点。

以后只有经过真实内存与性能基准测试，才能决定是否开放多个本地重计算任务并发。
12.4 内存管理
必须实现：
1. 模型按需加载。
2. 模型会话复用。
3. 任务结束释放临时资源。
4. 视频分段处理。
5. 有界帧缓存。
6. 大图片按需缩放和分块。
7. 内存不足时暂停新任务。
8. 取消任务后释放资源。
9. 程序关闭时停止后台工作线程。
10. 防止模型重复加载。
十三、系统设置和管理中心
建议设置中心按照实际功能分区，而不是简单地堆积设置项。
分类	管理内容
基础设置	语言、主题、窗口、启动行为
路径设置	项目目录、输出目录、模型目录
模型设置	默认模型、后端、线程数、缓存
API 设置	服务商、密钥、模型、超时、重试
图片设置	输出质量、分辨率、增强
视频设置	编码器、帧率、分段、音轨
实时设置	摄像头、处理分辨率、队列、虚拟摄像头
AI 设置	任务规划模型、视觉模型、自动返工
资源设置	CPU、内存、显存、任务并发
数据设置	缓存、项目备份、数据库维护
日志设置	日志等级、路径、保留时间
隐私设置	本地处理、云端发送提示、密钥管理
软件管理	版本、更新、安装、卸载
特别注意：设置必须连接真实业务模块。

例如用户把增强强度修改为 0.5，下一次运行的修复引擎必须收到 0.5，而不是只改变界面控件。

十四、建议的最终项目执行结构
在 HCSP 现有源码基础上，我建议最终保持清晰的模块职责。

HCSP/
│
├── app/
│   │
│   ├── main.py
│   │
│   ├── application/
│   │   ├── bootstrap.py
│   │   ├── service_container.py
│   │   ├── image_service.py
│   │   ├── video_service.py
│   │   ├── realtime_service.py
│   │   ├── project_service.py
│   │   └── artifact_service.py
│   │
│   ├── core/
│   │   ├── settings.py
│   │   ├── paths.py
│   │   ├── project.py
│   │   ├── jobs.py
│   │   ├── job_scheduler.py
│   │   ├── task_state.py
│   │   ├── model_manager.py
│   │   ├── model_service.py
│   │   ├── api_providers.py
│   │   ├── secret_store.py
│   │   ├── resources.py
│   │   ├── media.py
│   │   ├── video_write.py
│   │   ├── tracking.py
│   │   ├── temporal_smoothing.py
│   │   ├── quality_assessment.py
│   │   └── result_log.py
│   │
│   ├── engines/
│   │   ├── base.py
│   │   ├── registry.py
│   │   ├── external.py
│   │   ├── face/
│   │   ├── image/
│   │   ├── video/
│   │   ├── realtime/
│   │   └── generation/
│   │
│   ├── ai/
│   │   ├── planner.py
│   │   ├── policy.py
│   │   ├── toolcall.py
│   │   ├── assistant.py
│   │   ├── agent.py
│   │   ├── cloud_llm.py
│   │   ├── generative.py
│   │   ├── workbench.py
│   │   └── workbench_runner.py
│   │
│   ├── pipeline/
│   │   ├── image_task.py
│   │   ├── video_task.py
│   │   ├── quality_loop.py
│   │   ├── shot_plan.py
│   │   ├── ledger.py
│   │   └── workflow_runner.py
│   │
│   └── ui/
│       ├── main_window.py
│       ├── overview.py
│       ├── image_page.py
│       ├── video_page.py
│       ├── camera_page.py
│       ├── workbench_panel.py
│       ├── model_center.py
│       ├── api_center.py
│       ├── project_center.py
│       ├── result_center.py
│       └── settings_page.py
│
├── Models/
├── assets/
├── installer/
├── packaging/
│
├── tools/
│   ├── fetch_models.py
│   ├── verify_models.py
│   ├── env_check.py
│   └── verification/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── gui/
│   ├── media/
│   ├── model/
│   ├── api/
│   └── acceptance/
│
├── docs/
│   ├── ARCHITECTURE.md
│   ├── TOOL_REGISTRY.md
│   ├── EXECUTION_FLOW.md
│   ├── API_CONFIGURATION.md
│   ├── MODEL_MANAGEMENT.md
│   ├── WINDOWS_DEPLOYMENT.md
│   ├── TEST_PLAN.md
│   ├── ACCEPTANCE.md
│   └── TROUBLESHOOTING.md
│
├── docs/operations/PROJECT_STATUS.md
├── requirements.txt
├── requirements-build.txt
├── .env.example
├── run.bat
├── setup.bat
├── 最终落地声明.md
├── 逻辑设计说明书.md
└── README.md

这是建议的最终职责布局，不要求机械地新增所有目录。现有文件应先检查是否已经承担相同职责，能够复用的应保留原位置或以兼容方式调整，避免第二套模型管理、任务调度和配置中心。
十五、最终部署和运行方案
我建议将 HCSP 的运行过程固定成以下形式。
15.1 第一次安装
下载安装包
   ↓
检查 Windows 版本
   ↓
检查运行库
   ↓
安装 HCSP
   ↓
初始化用户数据目录
   ↓
初始化数据库
   ↓
检查基础依赖
   ↓
显示缺少的基础模型
   ↓
进入模型中心
   ↓
安装必需模型
   ↓
执行模型验证
   ↓
进入软件主界面


15.2 每次正常启动
HCSP 启动
   ↓
加载系统设置
   ↓
检查本地运行环境
   ↓
加载项目数据库
   ↓
恢复未完成任务状态
   ↓
扫描模型与工具注册表
   ↓
检查 API 服务状态
   ↓
初始化任务调度
   ↓
加载首页


对于上次崩溃遗留的任务，不能直接标记成功，也不能默认从错误位置恢复，必须先检查输入签名、处理参数和检查点。
15.3 用户正常使用
创建项目
   ↓
导入素材
   ↓
选择制作功能
   ↓
AI 分析与规划（可选）
   ↓
选择处理方案
   ↓
检查模型
   ↓
确认参数
   ↓
进入任务调度
   ↓
开始真实处理
   ↓
执行质量检查
   ↓
不合格则有限返工
   ↓
通过后导出
   ↓
重新读取文件验证
   ↓
保存项目和成果


15.4 关闭程序
关闭软件必须执行：
1. 停止接收新任务。
2. 提示当前运行任务状态。
3. 等待正在运行的工作线程安全退出，或执行协作式取消。
4. 保存任务检查点。
5. 关闭摄像头。
6. 关闭虚拟摄像头。
7. 释放视频解码器和编码器。
8. 卸载不再需要的模型会话。
9. 关闭 API 请求。
10. 提交数据库事务。
11. 写入关闭日志。
12. 正常退出。
不得出现关闭主窗口后后台摄像头仍然运行、FFmpeg 残留或者任务记录一直停留在运行状态的问题。
十六、最终功能落地优先级与验收方案
我不建议先把 FLUX、Wan、更多 API 和其他大型模型全部接进去。

正确顺序是先建立完整可靠的运行闭环，再扩大能力。
P0：基础运行正确性
最高优先级

- 所有模块调用关系正确。
- Registry 工具真实可用。
- 图片合成完整。
- 统一任务队列可靠。
- 模型加载和推理真实验证。
- CPU 运行稳定。
- 文件保存和结果验证正确。
  P1：视频与实时能力
  核心功能完善
- 视频逐帧处理。
- 跟踪和身份重新确认。
- 时序平滑。
- 音轨恢复。
- 断点续跑。
- 摄像头稳定运行。
- 虚拟摄像头真实输出。
  P2：AI 工作台和 API
  智能化完善
- DeepSeek 和 Gemini 适配器。
- 本地 LLM。
- 统一 API 配置中心。
- 结构化任务规划。
- 白名单工具调用。
- 定向质量返工。
- 项目持久化和恢复。
  P3：生成式 AI 和增强
  扩展功能
- FLUX 托管接口或本地扩展。
- Wan 托管接口或本地扩展。
- 图片生成与编辑。
- 视频生成。
- CodeFormer。
- Real-ESRGAN。
- 高级分割与画面增强。

16.1 必须执行的测试
测试编号	功能	核心测试内容
SYS-001	程序启动	干净环境启动
SYS-002	配置	默认配置和缺失配置
MOD-001	模型下载	完整性和哈希
MOD-002	模型推理	真实输入、真实输出
IMG-001	人脸检测	单人、多人、不同姿态
IMG-002	身份特征	特征提取和相似度
IMG-003	图片交换	实际交换和目标选择
IMG-004	图片融合	轮廓和肤色
IMG-005	图片导出	写入、重新读取
VID-001	视频解码	视频格式和帧读取
VID-002	视频跟踪	身份关联
VID-003	视频恢复	丢失后重新识别
VID-004	视频导出	编码和音轨
CAM-001	摄像头	打开、运行、关闭
CAM-002	虚拟摄像头	OBS 和外部应用识别
AI-001	任务规划	正确生成结构化方案
AI-002	工具调用	合法工具调用
AI-003	错误规划	不合法参数拦截
API-001	API 连接	网络和鉴权
API-002	API 推理	真实返回
API-003	API 失败	限流和超时处理
TASK-001	取消任务	资源释放
TASK-002	恢复任务	检查点
TASK-003	并发控制	资源保护
DATA-001	项目管理	保存与打开
DATA-002	成果管理	文件存在和完整性
UI-001	界面交互	按钮与真实执行器
DEP-001	正式部署	干净 Windows 安装
每项必须记录真实的测试环境和输入数据，特别区分：
- 单元测试通过。
- 使用替身引擎的集成测试通过。
- 真实模型推理通过。
- 真实 API 调用通过。
- 实际 Windows 用户环境通过。
这五种结果不能互相代替。
十七、最终产品应该呈现怎样的完整能力
我建议将 HCSP 最终定义成一个具有六大创作中心的产品。
HCSP Studio
AI Human Synthesis & Creative Studio

完整的 AI 人脸合成与智能影像创作桌面平台



图片合成中心
检测、身份提取、交换、融合、修复、质检、导出。


视频合成中心
逐帧处理、跟踪、稳定、音轨恢复、视频导出。


实时摄像头中心
设备管理、实时跟踪、实时交换、虚拟摄像头。


AI 自动工作台
自然语言规划、自动执行、任务追踪、质量返工。


AI 模型中心
下载、验证、安装、推理、版本和资源管理。


项目与成果中心
项目、素材、任务、成果、历史和报告管理。

所有模块共享同一个运行体系

任务调度 · 工具注册 · 模型管理 · API 管理 · 资源管理 · 质量验收 · 项目存储

最终用户使用效果
用户不需要研究模型参数，也不需要通过命令行逐个运行不同工具。

用户只需要：
1. 创建一个项目。
2. 导入图片或视频。
3. 选择对应工作中心。
4. 选择需要处理的对象。
5. 设定效果和输出要求。
6. 点击开始执行。
7. 查看真实处理进度。
8. 查看最终效果和质量报告。
9. 调整结果或重新处理。
10. 保存并导出最终作品。
软件内部完成所有模型加载、工具调用、媒体处理、资源调度、异常恢复和质量验证。
十八、最终最重要的架构结论
我认为 HCSP 应当坚持以下十条工程原则：
序号	最终原则
1	所有 UI 页面调用统一的业务服务，不直接调用底层模型
2	所有处理能力通过统一 Registry 注册，不重复实现引擎
3	所有图片、视频、实时和 AI 任务使用统一任务状态体系
4	所有本地模型通过统一模型管理和运行时管理
5	所有云端 API 使用统一 Provider Manager 和独立协议适配器
6	所有 AI 计划经过 Policy 校验后才能执行
7	所有处理结果必须经过独立质量和文件完整性验证
8	所有任务支持真实进度、取消、失败记录和必要的恢复
9	所有项目、素材、模型和成果具有可追溯记录
10	所有功能根据真实能力显示可用、受阻或未实现，不制造成功状态
我的最终建议是：HCSP 不应该再发展出多套互相平行的任务系统、模型管理系统、API 管理系统和人脸合成引擎。应当以 HCSP 的现有引擎注册中心、工作台、任务调度、模型管理、视频处理和成果系统作为唯一核心，参考 YelingFaceStudio 的视觉处理、任务执行和实时处理能力，逐步补齐统一接口。

最终应该实现这样一个关系：
一个核心，六个工作中心，统一运行体系
图片合成

视频合成

实时摄像头

AI 自动工作台

AI 模型中心

项目与成果中心


统一任务调度与工具注册中心
统一参数、调用、状态、错误、进度和资源控制
统一 AI 引擎、API、模型运行时和媒体处理

统一质量验收、项目存储和成果交付


这才是 HCSP 最终应该形成的完整运行体系。

最优开发顺序不是增加更多模型，而是先保证一条完整的主链路：输入素材 → 真实分析 → 正确规划 → 合法工具调用 → 实际推理 → 质量验证 → 结果保存 → 用户交付。

只有这条链路可靠以后，增加更多 AI 模型、API、增强算法和创作能力，才能真正提升整个产品，而不是让软件变得越来越复杂。

官方接口资料可持续核对：DeepSeek API、Gemini API、llama.cpp、FFmpeg。具体模型版本和服务协议应以实际接入时的官方文档为准。