# API 配置说明 (API_CONFIGURATION.md)

**版本**：v7.0.0.2  
**基线**：逻辑设计说明书.md §七

## 一、概述

HCSP 的 API 配置统一管理在 `app/core/api_providers.py`、`app/core/api_usage.py`、`app/core/secret_store.py`、`app/core/auth_config.py`。不创建第二套互不关联的 API 配置中心。

## 二、API 提供商分类

| 类别 | 提供商 | 协议 | 用途 |
|------|--------|------|------|
| 任务规划与文字理解 | DeepSeek | OpenAI Chat Completions 兼容 | 自然语言理解、工作流规划 |
| 任务规划与文字理解 | Google Gemini | 原生 Gemini API | 图像理解、复杂素材分析 |
| 本地大语言模型 | llama.cpp | OpenAI 兼容 Chat Completions | 离线规划、离线文字分析 |
| 图像生成 API | FLUX / 其他 | 独立 Image Generation Adapter | 文生图、参考图片生成 |
| 视频生成 API | Wan / 其他 | 独立异步 Video Job Adapter | 文生视频、图生视频 |

## 三、Provider 配置字段

每个 Provider 至少包括以下字段：

| 字段 | 作用 |
|------|------|
| `provider_id` | 唯一服务商标识 |
| `display_name` | 界面显示名称 |
| `enabled` | 是否启用 |
| `provider_type` | LLM / Vision / Image / Video |
| `protocol` | 接口协议 |
| `base_url` | API 服务地址 |
| `api_key_ref` | 密钥引用（环境变量名，不存明文） |
| `model_id` | 实际调用模型 |
| `timeout` | 请求超时 |
| `max_retries` | 最大重试次数 |
| `concurrency` | 最大并发 |
| `rate_limit` | 请求频率限制 |
| `status` | 实际服务状态 |

## 四、API 密钥管理

密钥优先顺序：
1. 系统安全凭据库
2. Windows DPAPI 加密存储
3. 部署时注入的环境变量
4. 不保存密钥，只在使用时由用户输入

**绝不**把明文 API Key 写入 Git 仓库、README、测试报告、程序日志、项目成果报告、ZIP 中的真实配置。

## 五、API 连接测试六个等级

| 等级 | 名称 | 内容 |
|------|------|------|
| 1 | 配置检测 | 检查 URL、模型 ID、协议和必要参数 |
| 2 | 网络检测 | 实际访问 API 服务地址，检查网络和 TLS |
| 3 | 身份认证 | 确认 API Key 是否有效 |
| 4 | 模型检测 | 确认模型存在且具备调用权限 |
| 5 | 真实推理 | 实际发送输入，获取模型响应 |
| 6 | 能力检测 | 对应测试结构化输出、图片处理、图片生成或视频任务 |

## 六、自定义 OpenAI 兼容接口（v7.0.0.2）

供应商表内置一个「自定义 API」条目（内部 key `YLCUSTOM`，provider `openai_custom`），用于接入任意 OpenAI 兼容的图片生成服务。

### 6.1 配置项

在作图 AI 选择「自定义 API」后，点「接口…」填写：

| 配置项 | 说明 |
|--------|------|
| Base URL | 服务根地址，例如 `https://api.example.com/v1`；末尾斜杠与重复 `/v1` 会自动规范化折叠 |
| 模型名 | 该账号可用的图片生成模型 ID |
| API 密钥 | Bearer 令牌，DPAPI 加密保存，界面只显示掩码，不回显完整密钥 |
| 网络代理 | 可选；留空跟随系统代理 |

### 6.2 协议约定（OpenAI 兼容）

- 鉴权：`Authorization: Bearer <API_KEY>`
- 只读探针：`GET {Base URL}/models`；网关不提供 `/models` 时回退最小 `POST /chat/completions`
- 图片生成：`POST {Base URL}/images/generations`，解析 `data[0].b64_json / b64 / url`

### 6.3 错误归类

| 场景 | 归类 | 界面提示要点 |
|------|------|------|
| HTTP 401 / 403 | 密钥无效或无权限 | 核对密钥来源、是否过期/禁用 |
| HTTP 404 | 端点不存在 | 核对 Base URL 与文档路径 |
| HTTP 429 | 频率受限 | 稍后重试 |
| HTTP 5xx | 服务端不可用 | 稍后重试或查看服务商状态 |
| 超时 | 网络/代理 | 检查网络、系统代理或代理地址 |
| DNS 解析失败 | 域名解析 | 核对主机名拼写与 DNS/代理 |
| TLS 校验失败 | 证书 | 检查系统时间/证书或代理 |
| 代理连接失败 | 代理 | 检查代理地址可用性 |

### 6.4 边界

- 非 OpenAI 兼容协议（如原生异步任务、自定义鉴权头）不通过本条目硬套，应另接明确的 Provider Adapter；
- 密钥不进入日志、不放进 URL 查询参数、不明文落盘、界面不回显；
- 未取得真实服务商连通性与出图结果前，生成能力不标记为通过验收。

## 七、关联文档

- [前后端接口文档.md](api/前后端接口文档.md)：接口详细定义
- [app/core/api_providers.py](../app/core/api_providers.py)：API 提供商实现
- [app/core/secret_store.py](../app/core/secret_store.py)：密钥加密存储
