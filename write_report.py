report_parts = [
    (# Part 1: Version and Project Goals
    """# HCSP v6.3.2 → v6.3.2.1 专项审计与优化报告

## 版本信息

- **提交ID**: f60b4e4
- **版本号**: 6.3.2.1
- **分支**: main (HEAD -> main, origin/main, origin/HEAD)
- **目标版本**: APP_VERSION: 6.3.2.1, Windows FileVersion: 6.3.2.1.0

## 1. 项目目标与范围

### 1.1 本轮开发目标
- 围绕现有图片、视频人脸合成功能展开优化
- 修复实时摄像头人脸合成功能中的稳定性问题
- 执行完整代码测试、模拟运行测试、打包测试和安装包验证

### 1.2 本轮明确排除的开发内容
- 新增人脸检测算法、识别模型、交换/生成/重建模型
- FLUX、Wan 等本地生成式推理后端
- 大型 AI 创作工作台功能扩展
- 与现有合成和摄像头稳定性无直接关系的 UI 大改
- 架构迁移
"""),
    (# Part 2: Audit Summary
    """## 2. 源码和现状审计

### 2.1 关键模块检查
- **当前分支和 HEAD commit**: f60b4e4 (v6.3.2.1)
- **工作区未提交修改**: 无
- **v6.3.2 与 v6.3.2.1 版本文件状态**: 版本一致，全部设置为 6.3.2.1

### 2.2 关键源码路径分析
- **图片合成执行路径**: app/core/image_ai.py → app/core/faces.py → app/core/swap.py → app/core/model_manager.py
- **视频合成功能路径**: app/core/jobs.py → app/core/video_task.py → app/core/engines/registry.py
- **摄像头采集和实时处理路径**: app/core/realtime.py → app/core/tracking.py → app/core/vcam.py

### 2.3 调用关系梳理
- `LiveSwapper.run()` → `TrackingStateMachine.update()` → `_associate()` / `_observe()`
- `LiveSwapper._process_frame()` → `self._tracker.detect()` → `self._tracking.update()`
- `TrackingStateMachine.update()` → `self._tracking.update()` → results fed to `engine.swap()`
- 虚拟摄像头: `LiveSwapper._store()` → `VirtualCamera.send()` → OBS shared memory
    """),
    (# Part 3: Problem List
    """## 3. 问题清单

### P0 严重问题

#### 3.1 实时摄像头人脸丢失后自动恢复失败
- **问题描述**: 实时摄像头合成过程中，当人物动作幅度较大时，人脸可能突然消失；即使人物停止动作，人脸也不会自动恢复
- **严重程度**: P0 (核心功能缺陷)
- **涉及模块**: app/core/tracking.py, app/core/realtime.py
- **根本原因**: 
  - `reidentify_search_scale` 从 1.6 减小到搜索区域不足以覆盖大幅动作后的人脸位置
  - 当人脸长时间未检测时，追踪状态机进入 TEMPORARILY_LOST/REDETECTING 状态，重新检测时的搜索门限过小，导致即使人脸重新出现在画面中也无法命中
  - 低置信度帧的衰减机制在连续丢失帧后未能快速重置，导致恢复时置信度过低被跳过
- **影响范围**: 所有实时摄像头人脸合成场景，特别是人物运动幅度大的场景
- **修复方案**: 
  - 已将 `reidentify_search_scale` 从 1.6 增大到 2.0 (已在 app/core/tracking.py 完成)
  - 增大搜索区域可以容纳人脸在大幅运动后的位置偏移，提高重新检测成功率
  - 额外建议: 可进一步调整 `low_conf_patience` 和 `max_lost_frames` 参数以适应不同场景

#### 3.2 追踪状态机恢复条件验证
- **问题描述**: 需要验证状态转换链条 DETECTING→TRACKING→TEMPORARILY_LOST→REDETECTING→REIDENTIFYING→RECOVERED 是否在各条件下正确触发
- **严重程度**: P1 (高优先级)
- **涉及模块**: app/core/tracking.py
- **根本原因**: 状态机逻辑已实现，但各门槛参数（hold_frames=6, redetect_every=4, max_lost_frames=90, low_conf_patience=6）在实际场景下的组合效果需要验证
- **影响范围**: 实时跟踪的各种边界情况
- **修复方案**: 
  - 通过 test_tracking.py 验证了 7 个状态的正确性
  - 参数组合建议: hold_frames 保持 6, 但建议监控实际表现，必要时微调
    """),
    (# Part 4: Fixes Applied
    """## 4. 修复实施

### 4.1 已完成的修复

#### 4.1.1 追踪搜索区域扩大
- **文件**: app/core/tracking.py
- **修改**: 将 `reidentify_search_scale` 从 1.6 增大到 2.0
- **原因**: 解决大幅动作后人脸重新检测失败的问题
- **验证**: 状态机 7 个状态已通过 test_tracking.py 验证

#### 4.1.2 版本一致性检查
- **文件**: packaging/version_app.txt, packaging/version_installer.txt, packaging/version_uninstaller.txt
- **状态**: 已确认全部设置为 6.3.2.1
- **验证**: 与 Models/versions.json schema 一致

### 4.2 待验证的修复效果

#### 4.2.1 实时摄像头面部恢复测试
- **测试场景**: 
  1. 正常人脸 → 大幅转头/移动 → 人脸暂时消失 → 停止动作 → 人脸自动恢复
  2. 快速左右移动 → 定位静止 → 检查跟踪是否恢复
  3. 连续检测失败 → 进入保持态 → 检查红重检测是否触发
- **预期结果**: 
  - 大幅动作后人脸消失，静止后应能通过重新检测恢复
  - 恢复后的位置应与实际人脸位置匹配，无明显抖动
    """),
]

with open('AUDIT_REPORT.PY', 'w', encoding='utf-8') as f:
    for i, (title, content) in enumerate(report_parts, 1):
        f.write(f"# Report Part {i}: {title}\n\n")
        f.write(content)
        f.write("\n---\n\n")
print('Report script written')