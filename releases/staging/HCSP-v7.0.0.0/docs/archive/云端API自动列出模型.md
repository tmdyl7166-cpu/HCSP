# 云端 API 自动列出可选模型

> 目标：用户只要把 **API 地址** 和 **API Key** 填对，程序就自己把该接口能用的模型列出来（推荐项排最前），
> 不需要再靠记忆手敲 `gpt-4o-mini` 之类的模型名；手敲也仍然允许。

## 1. 交互流程

模型中心 → 语言模型 → 云端模型：

1. 选服务商（OpenAI / DeepSeek / 通义千问兼容 / 自定义），地址和默认模型会自动带出；
2. 填 API Key（可点「显示」核对，保存后 DPAPI 加密、界面只显示脱敏）；
3. 点「测试连接」：
   - 验证通过 → 自动在后台读取 `{地址}/models`，把可选模型填进「模型」下拉框（带 `★推荐` 标记，推荐项在前）；
   - 验证失败 → 中文原因直接写在提示条上，模型框仍可手动输入；
4. 也可以随时点「获取模型列表」手动刷新；
5. 下拉框是**可编辑**的：代理/中转站改了模型名时，直接敲进去也能保存。

打开窗口时，如果之前已经存过 Key 并且是云端模式，会在后台静默取一次列表（失败不打扰）。

## 2. "验证通过"的判定改了

以前：`/models` 能读到但里面没有你填的模型名 → 判定"连接失败"。用户必须先知道模型名，体验很别扭。

现在（`app/ai/ollama_client.py: test_connection`）：

| 情形 | 结果 | 提示 |
| --- | --- | --- |
| `/models` 可读，模型名命中 | 通过 | 连接成功，接口返回 N 个模型，已找到 X |
| `/models` 可读，模型名没填 | 通过 | 连接成功，接口返回 N 个模型，推荐：A、B、C |
| `/models` 可读，模型名不在列表里 | 通过 | 连接成功…当前填写的 X 不在列表里，可选：A、B、C |
| `/models` 返回 404（部分代理） | 回落到一次最小对话请求 | 连接成功，模型回复：OK |
| `/models` 404 且没填模型名 | 失败 | 接口没有返回模型列表，请手动填写模型名 |
| Key 错误（401/403） | 失败 | 密钥被拒绝（HTTP 401），请检查 API Key 是否正确 |

关键点：`/models` 能读到本身就证明"地址 + 密钥"是对的，模型名交给列表去选。

## 3. 推荐项怎么排

`ollama_client.recommend_models(names, preferred)`，最多 6 个，规则可解释：

1. 当前服务商的默认模型（例如 OpenAI 的 `gpt-4o-mini`）排第一；
2. 名字带 `chat / instruct / mini / turbo / flash / plus / max / reasoner` 等对话向特征的优先；
3. 其余按名字长度升序（基础型号通常更短）；
4. 过滤 `embedding / rerank / tts / whisper / audio / moderation / dall-e / ocr / sdxl / flux` 等非对话模型——
   它们仍然保留在列表里，只是排到推荐项后面，不会被悄悄丢掉。

## 4. 实现位置

| 文件 | 改动 |
| --- | --- |
| `app/ai/ollama_client.py` | 新增 `recommend_models()`、`fetch_models(base, key, preferred)`；`list_models()` 增加 `key` 参数；`test_connection()` 改为"地址+密钥为准" |
| `app/ui/model_center.py` | 模型输入由 `QLineEdit` 改为可编辑 `QComboBox` + 「获取模型列表」按钮；新增 `_ModelsWorker`（QThread）、`_list_cloud()`、`_apply_cloud_models()`；测试通过后自动拉取 |

细节：

- 拉列表用**界面上填写的**地址和 Key（`fetch_models` 显式传参），不读也不写全局配置；
  只有点「保存配置」时才落盘，避免"随便点一下就把配置改了"。
- `★推荐` 只是下拉里的**显示文本**，条目数据（`itemData`）和编辑框内容始终是纯模型名，
  保存到 `ai_cloud_model` 的一定是 `gpt-4o-mini` 这类真名字。
- 后台线程不挂到对话框上，并用模块级 `_LIVE_WORKERS` 持有引用：关窗口时不会出现
  "QThread: Destroyed while thread is still running"；对话框销毁后信号自动断连。
- 列表读取失败只更新提示条（不弹窗）——它在"测试连接成功"之后自动触发，不该再打断用户。

## 5. 自检

```powershell
cd d:\HC\HCSP
.\.venv\Scripts\python.exe -m tools.selftest_cloud_models
```

覆盖 30 项：推荐排序、`fetch_models` 的成功/401/404/连不上、`test_connection` 的 6 种分支、
下拉填充与 ★推荐 标记、保存值无装饰、测试通过后自动列出、密钥错误仍可手输、开窗自动读取。

测试用本机 `http.server` 起伪 OpenAI 兼容服务（随机端口，`/v1/models` 与 `/v1/chat/completions`），
并把 `HCSP_HOME` 指向临时目录，不联网、不动用户真实配置。

> 实测（2026-12，本机伪服务）：30/30 PASS。真实厂商接口（OpenAI / DeepSeek / 通义）未用真 Key 跑过，
> 它们都实现了 `GET /v1/models`，但返回字段若与 OpenAI 不同（例如缺 `data[].id`）会走到"手动填写"提示。