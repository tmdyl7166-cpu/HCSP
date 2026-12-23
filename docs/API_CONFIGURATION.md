# API 配置说明 (API_CONFIGURATION.md)

**版本**：v6.3.2.1  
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

## 六、关联文档

- [前后端接口文档.md](api/前后端接口文档.md)：接口详细定义
- [app/core/api_providers.py](../app/core/api_providers.py)：API 提供商实现
- [app/core/secret_store.py](../app/core/secret_store.py)：密钥加密存储
