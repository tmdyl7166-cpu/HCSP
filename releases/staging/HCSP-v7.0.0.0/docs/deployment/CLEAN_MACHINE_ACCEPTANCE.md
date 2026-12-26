# 新机器物理测试须知（夜灵 AI Face Studio v6.2.3）

> v6.2.3 要点：新增作图 AI 接口 **YL4API = alibaba（Alibaba MaaS，`https://maas-api.antdigital.com/v1`，`GET /models` + `Authorization: Bearer`，404/405 回退 `/chat/completions`）**；「做图 AI 选择列表」变 7 个选项（4 API 排成 2×2 网格 + 3 本地），模型中心 4 行并常驻「密钥必须与所点『激活』的接口类型匹配」提示；修复“API 密钥填进去以后无法激活”；版本号 6.2.3 / 文件版本 6.2.3.0；其余功能与 v6.2.2 相同。
>
> v6.2.2 要点仍适用：AR 自动合成左栏「身份源照片选择窗口」「目标图片/视频选择窗口」选图后画布与窗口内容区同宽铺满（1440×900 舒适密度下 96×144 → 314×237）、左栏无滚动条。
>
> v6.2.1 要点（本版沿用）：默认开启自动修复模型选择与身份回退并做一次性配置迁移（`settings_schema=621`）；调度器按 ΔE 分段与素材条件触发解析/光照；视频任务接入智能调度；实时按眼镜/遮挡/发际线条件触发解析、按色差触发光照；修复模型可按任务覆盖 CodeFormer/GFPGAN；ORT 线程按物理核数（上限 6）；低内存自动释放引擎会话；设置页与状态栏补齐。可选模型（MediaPipe / BiSeNet / SAM 2 / Real-ESRGAN / CodeFormer）不随包，缺失时降级路径可直接使用。
>
> v6.1.0 要点仍适用：新增人脸解析遮罩、LAB 颜色与光照匹配、MediaPipe/五点几何姿态分析、智能工具调度、多维质量报告（8 维评分 + A/B/C/D + 建议）、Real-ESRGAN 超分与 SAM 2 分割的可选接入（模型缺失自动降级并标注）、修复强度默认值修复；实时跟踪增加短暂保持/周期重检恢复与“实时质量预览”状态行。  
>
> v6.0.1 要点仍适用：AR 自动合成**选好素材只自动识别人物，需点「确认合成」**才开始合成（不再选完即跑）；所有选图后的预览控件**本身是 720×1080（2:3）画布**；API 作图 AI 按官方文档**真实验证密钥**后才激活（Vidu `Authorization: Token` + `GET {Base}/subjects`、Gemini `x-goog-api-key` + `GET /models`、GPT `Bearer` + `GET /models`，404 回退 `/chat/completions`），失败不保存，可在「接口设置…」改 Base URL / 模型 / 代理；AI 页宽屏三栏（输入 | 2:3 画布 | 做图 AI + 方案反馈）。
>
> v6.0.0 要点仍适用：基础分析 AI 用 llama.cpp（Qwen3-VL-2B 首次启动自动下载到 `Models/llama/`，无网络时程序仍可启动并提示「基础分析 AI 未就绪」）；作图 AI 6 个选项（v6.2.3 起为 7 个）在「AI 自动合成工作台 → 做图 AI 选择列表」配置；`Models/generation/` 为本地 YL 模型 1/2/3 的下载目录（不随包）。

> 本 ZIP 为 **源码 + 全部离线模型** 的干净包（约 1.0 GB），用于在全新 Windows 机器上做真机验收。
> 包内已包含：`app/`、`tools/`、`installer/`、`packaging/`、`docs/`、`vendor/`（OBS 虚拟摄像头 DLL）、`Models/`（4 个模型 + 配套 emap/OpenCV 检测文件，共约 1.0 GB）、`assets/`、`.github/`、本地 git 仓库（`.git/`）与根目录脚本。
> 未包含（属于运行期/本机私有数据）：`.venv/`、`Cache/`（仅保留 `Cache/demo` 三个夹具）、`Logs/`、`Settings/`、`Projects/`、`Backups/`、`Outputs/`、`build/`、`dist/`、`__pycache__/`、`*.pyc`。

## 一、准备环境（10 分钟）

1. 解压到**较短的全英文路径**，推荐 `D:\HCSP`（避免中文路径影响 ffmpeg / 虚拟摄像头注册）。

2. 装 Python 3.12（64 位）：
   - 双击 `setup.bat` 会自动检测，缺 Python 时尝试用 `winget` 安装 `Python.Python.3.12`；
   - 也可手工安装，**务必勾选 “Add python.exe to PATH”**。

3. 双击 `setup.bat`：创建 `.venv` 并按 `requirements.txt` 安装依赖（PySide6 / opencv / numpy / onnxruntime / imageio-ffmpeg / pygrabber / onnx）。首次约 3–8 分钟，需要联网。

   **新机器没有网络时**：先在任意有网机器上执行
   ```powershell
   pip download -r requirements.txt -d wheels
   ```
   把 `wheels\` 一起拷到新机器，再执行
   ```powershell
   .venv\Scripts\python.exe -m pip install --no-index --find-links wheels -r requirements.txt
   ```

4. 校验随包资源（无需联网）：
   ```powershell
   .venv\Scripts\python.exe -m tools.verify_bundled_assets
   .venv\Scripts\python.exe -m tools.env_check
   ```
   期望：模型 4/4 哈希一致、虚拟摄像头 DLL 校验通过、依赖齐全。

5. 双击 `run.bat` 启动（排错用 `run_console.bat`，窗口文字即日志）。

## 二、首次启动的授权

`Settings\` 未随包（避免把本机授权与配置带出去），首次启动会进入授权流程：

- 按 `docs\安装与授权.md` 的步骤激活；
- 连续输错 5 次会 **锁定 5 分钟**（`GATE_LOCKED`，与 `GATE_INVALID` 不同，等待即可恢复）；
- 未激活状态下，打包版 `--shot` 需要显式设置 `HCSP_ALLOW_UNLICENSED_SHOT=1` 才放行（源码运行不受此限）。

## 三、真机重点复跑项

按 `docs\发布落地操作手册_v5.2.1.md` 的 B8 / D 段执行，源码环境可直接跑：

```powershell
# 已在本机实测通过（可直接复跑）
.venv\Scripts\python.exe tools\selftest_degradation.py    # 12/12
.venv\Scripts\python.exe tools\selftest_fallback.py       # 8/8
.venv\Scripts\python.exe tools\selftest_report.py         # 15/15（约 3 分钟，用到 Cache\demo\target_video.mp4）
.venv\Scripts\python.exe tools\selftest_replan.py         # 20/20
.venv\Scripts\python.exe tools\selftest_queue.py          # 17/17
.venv\Scripts\python.exe tools\selftest_quality.py        # 5/5（1080p×100 帧，约 2 分钟）
.venv\Scripts\python.exe tools\selftest_ai.py             # 全链路换脸（本机 5 脸 / 相似度 0.887 / 18.5 s）
```

需要在**真机/外设**上补的项（源码环境无法覆盖）：

- `selftest_micro` / `selftest_rework` / `selftest_retry_auto`：先跑 `tools\selftest_resume.py` 生成 `Cache\resume_test` 夹具，或按手册 B8 “自建夹具”；
- 物理摄像头实时换脸（`selftest_realtime`、`selftest_vcam_app`）、OBS/Zoom/浏览器读虚拟摄像头（`selftest_chrome_vcam`）；
- CUDA / GPU 帧率、长时间稳定性、干净虚拟机安装器全流程、代码签名。

## 四、常见问题

| 现象 | 处理 |
|---|---|
| `setup.bat` 装依赖失败 | 手动切清华源：`-i https://pypi.tuna.tsinghua.edu.cn/simple`；或按“无网络”方式用 `wheels\` 离线装 |
| 启动报缺少模型 | 确认 `Models\` 下 4 个文件都在（`gfpgan_1.4.onnx` 340 MB、`inswapper_128.onnx` 555 MB、`arcface_w600k_r50.onnx` 174 MB、`face_detection_yunet_2023mar.onnx` 0.2 MB），再跑 `verify_bundled_assets` |
| 虚拟摄像头列表里没有设备 | 以管理员运行 `tools\install_virtualcam.bat`（会先校验 `vendor\obs-virtualcam\sha256.txt`），装完重启相关应用 |
| 视频输出无声 / 提示未检测到 ffmpeg | 依赖 `imageio-ffmpeg` 自带静态 ffmpeg，重装该包即可；系统 PATH 里的 ffmpeg 仅兜底 |
| 质量评估判定“降级” | 属预期：GFPGAN 修复失败时保留换脸结果并在报告写“降级说明”，不会让整个任务失败 |

## 五、版本与校验

- 运行时版本：`6.2.3`（`app\core\paths.py::APP_VERSION`），三个 Windows 版本资源同为 `6.2.3.0`；`packaging/build_release.py::verify_versions()` 构建前强制校验；
- 当前交付包（2026-12-21 01:28:39，v6.2.3 / M51）：`dist/夜灵 AI Face Studio 安装程序.exe` **1,190,861,984 B（1135.7 MB）**，SHA256 `a9143299e3d727f4fdf34a873e959d872d08a43a229156204e995252819d47f0`（与 `dist/SHA256.txt` 一致）；
- 本包 SHA256 见同目录 `*.sha256.txt`；`Models\versions.json` 内四个 `sha256` 与文件一一对应；
- v6.2.3 专项验证：`packaging\build_release.py --preflight-only`（版本一致 6.2.3 / 6.2.3.0）、`stamp_model_hashes --check` exit 0、`verify_bundled_assets` 29/29、`.venv\Scripts\python.exe -m tools.selftest_v623`（24/24）、`selftest_api_activation`（31/31）、`selftest_v621`（16/16，版本用例动态比对 `APP_VERSION`）、`selftest_v61`（17/17）、`selftest_ui_new`（71/71）、`selftest_layout_fit`（181/181）、`selftest_no_scroll`（142/142）、`_verify_w3_release`（5/5，文件版本 6.2.3.0）、`_verify_v600`（79/80：唯一 FAIL `ai 不横向裁切（1120×720）` 为 v6.2.0 布局的既有离屏时序项，见 [../archive/v6/v6.2.2_optimization_record.md](../archive/v6/v6.2.2_optimization_record.md) §6.1）；冻结主程序 `--shot` exit 0（38.7 s、1152×626、83,420 B）。v6.2.2 沿用项：`selftest_degradation`（12/12）、`selftest_realtime_tracking`（12/12）、`selftest_gfpgan_gate`（4/4）、`selftest_identity`（7/7）。
