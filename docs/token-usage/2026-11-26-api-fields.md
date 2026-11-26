# 三种推理接口的 token 计量字段对照

2026-11-26 实测。四个服务都能返回输入、输出和缓存命中量。缓存写入的差异最大：Kimi K3 和 Updream 的三个接口都观测到了非零写入；DeepSeek 直连和火山网关在 Chat、Responses 中省略写入字段，在 Messages 中返回写入字段，样本值为 0。

## 字段与实测值

所有字段均以响应的 `usage` 为根。为控制表宽，**P** 表示 `prompt_tokens_details`，**I** 表示 `input_tokens_details`。**未返回**表示样本没有这个键，**0** 表示键存在且数值为零。`a → b` 表示同一请求首次发送和重发时的实测值；各服务和接口分别取样，不能用这些数值横向比较命中率。火山格内给出的数值取自其 DeepSeek 路由。

| 接口 | 服务 | 输入字段及口径 | 输出字段 | 缓存命中字段 | 缓存写入字段 |
|---|---|---|---|---|---|
| Chat Completions | DeepSeek | `prompt_tokens`（总输入）；另有 `prompt_cache_miss_tokens` | `completion_tokens` | `P.cached_tokens` = `prompt_cache_hit_tokens`，0 → 1,024 | **未返回** |
| Chat Completions | 火山 | `prompt_tokens`（总输入） | `completion_tokens` | `P.cached_tokens`，0 → 640 | **未返回** |
| Chat Completions | Kimi K3 | `prompt_tokens`（总输入） | `completion_tokens` | 首轮**未返回**；重发时 `P.cached_tokens` 和 `cached_tokens` 均为 1,278 | `P.cache_write_tokens`，1,278 → **0** |
| Chat Completions | Updream | `prompt_tokens`（总输入） | `completion_tokens` | `P.cached_tokens`，0 → 640 | `P.cache_write_tokens` = `P.created_cache_tokens`，640 → **0** |
| Responses | DeepSeek | `input_tokens`（总输入） | `output_tokens` | `I.cached_tokens`，0 → 512 | **未返回** |
| Responses | 火山 | `input_tokens`（总输入） | `output_tokens` | `I.cached_tokens`，0 → 640 | **未返回** |
| Responses | Kimi K3 | `input_tokens`（总输入） | `output_tokens` | `I.cached_tokens`，0 → 512 | `I.cache_write_tokens`，512 → **0** |
| Responses | Updream | `input_tokens`（总输入） | `output_tokens` | `I.cached_tokens`，0 → 640 | `I.cache_write_tokens`，640 → **0** |
| Messages | DeepSeek | `input_tokens`（普通输入） | `output_tokens` | `cache_read_input_tokens`，0 → 512 | `cache_creation_input_tokens`，**0 → 0** |
| Messages | 火山 | `input_tokens`（普通输入） | `output_tokens` | `cache_read_input_tokens`，0 → 640 | `cache_creation_input_tokens`，**0 → 0** |
| Messages | Kimi K3 | `input_tokens`（普通输入）；另有 `prompt_tokens`（总输入） | `output_tokens`；另有等值的 `completion_tokens` | `cache_read_input_tokens`，另有等值的 `cached_tokens`；观测到 0 和 512 | `cache_creation_input_tokens`，观测到 512 和 **0**；另有 `cache_creation.ephemeral_5m_input_tokens`、`cache_creation.ephemeral_1h_input_tokens` 分档明细 |
| Messages | Updream | `input_tokens`（普通输入） | `output_tokens` | `cache_read_input_tokens`，0 → 640 | `cache_creation_input_tokens`，640 → **0** |

## 同一笔输入怎样对账

![Updream 热缓存样本的三条读取路径。Chat 和 Responses 直接读取总输入 647，Messages 将普通输入 7、命中 640 和写入 0 相加，得到同样的 647。](https://gitee.com/daaabei/markdown-assets/raw/master/assets/token-usage/2026-11-26/input-accounting.png)

图中使用 Updream 重发样本。首次请求同样是 647 个输入 token，但组成变为普通输入 **7**、读取 **0**、写入 **640**。Chat 和 Responses 的总输入已经包含这三部分；Messages 的 `input_tokens` 只包含普通输入。读取和写入都有独立计量时，普通输入 = 总输入 − 读取 − 写入。对于只报告读取量的接口，总输入 − 读取只能得到**未命中量**，不能据此推算实际写入量。

Updream Chat 的两个写入字段是别名。Updream Responses 还返回 `I.input_tokens_per_turn`、`I.cached_tokens_per_turn` 和 `I.cache_write_tokens_per_turn`；这些是逐轮明细，不能再加到汇总值中。本次验证了单轮响应。流式样本中，Chat 取最后一个有效 `usage`，Responses 取 `response.completed` 事件中的 `response.usage`，Messages 取最终 `message_delta.usage`。把同一次请求的多个累计事件相加会重复计算。

## 取样范围与入口

- **DeepSeek** 使用直连模型 `deepseek-flash`。Chat 的命中别名只计一次；Messages 样本的普通输入 135 加上命中 512，等于总输入 647。[Chat 字段](https://api-docs.deepseek.com/api/create-chat-completion/) · [Responses 字段](https://api-docs.deepseek.com/api/create-response/) · [Messages 用量口径](https://api-docs.deepseek.com/guides/anthropic_api/)
- **火山** 使用已配置网关的 `volcengine/deepseek-v4.1-flash` 和 `doubao-seed-2.1-pro`。成功的完整 POST 路径依次为 `/v1/chat/completions`、`/v1/responses`、`/compatible/v1/messages`。同主机直接 POST `/responses` 对这两个模型返回 404。两个模型的字段结构相同，豆包样本重发时命中仍为 0。表中 Messages 来自返回 `type="message"` 的 Anthropic 入口。[方舟缓存字段](https://docs.volcengine.com/docs/ark/context-cache?lang=zh) · [方舟 Messages](https://docs.volcengine.com/docs/ark/messages-api?lang=en)
- **Kimi** 取直连 `kimi-k3`，Messages 路径为 `/anthropic/v1/messages`。一次省略 `cache_control` 的响应报告了 512 个 5 分钟写入 token，后续显式设置 5 分钟 TTL 的样本报告读取 512、写入 0。官方说明省略该参数时只读缓存，此处保留实测差异；样本未与账单核对。[Kimi 缓存读写与 TTL 说明](https://www.kimi.com/academy/best-practices-for-context-caching)
- **Updream** 取在线服务 `default/updream-dsv41flash-prod` 的 `deepseek-v41-flash-1017-w8a8`，通过 Router 调用三种同步推理接口，另行核对流式用量。独立 Batch 部署未纳入。全文比较响应报告的 token 用量，未核对扣款金额。
