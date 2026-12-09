# Updream 推理接口与 token 计费对比

2026-12-09 · Updream 三个接口都能分别统计缓存命中和写入。当前优先修复两处流式问题：Chat 关闭用量回传后仍发送累计值，Responses 输出截断时仍发出完成事件。

## 1. 接口对比

同一笔请求在三个接口中的输入字段含义不同。以下是 Updream 在线服务的返回口径，字段均从 `usage` 开始读取。

| 对比项 | Chat Completions | Responses | Messages |
|---|---|---|---|
| 请求路径 | `/v1/chat/completions` | `/v1/responses` | `/v1/messages` |
| 输入 | `prompt_tokens`，含缓存读写 | `input_tokens`，含缓存读写 | `input_tokens`，仅普通输入 |
| 输出 | `completion_tokens` | `output_tokens` | `output_tokens` |
| 缓存命中 | `prompt_tokens_details.cached_tokens` | `input_tokens_details.cached_tokens` | `cache_read_input_tokens` |
| 缓存写入 | `prompt_tokens_details.cache_write_tokens` | `input_tokens_details.cache_write_tokens` | `cache_creation_input_tokens` |
| 流式用量取值 | 取结束前的最终用量块 | 取终止事件的 `response.usage`，核对内部状态 | 以 `message_start` 为初值，按字段用 `message_delta` 最新累计值覆盖 |

**厂商对照 · 缓存命中与写入**

表中字段均从 `usage` 开始读取。每格按 **命中 / 写入** 排列，单位为 token。两项各取实测最大值，可能来自不同请求。**空白**表示未实测，**未返回**表示响应缺少该字段，**0** 表示字段存在且样本值均为零。

| 厂商 / 模型 | Chat Completions | Responses | Messages |
|---|---|---|---|
| **命中字段（左值）** | `prompt_tokens_details.cached_tokens` | `input_tokens_details.cached_tokens` | `cache_read_input_tokens` |
| **写入字段（右值）** | `prompt_tokens_details.cache_write_tokens` | `input_tokens_details.cache_write_tokens` | `cache_creation_input_tokens` |
| **Updream** | 384 / 384 | 384 / 384 | 384 / 384 |
| [DeepSeek](https://api-docs.deepseek.com/api/create-chat-completion/) · Flash | 1,024 / 未返回 | 512 / 未返回 | 512 / 0 |
| [火山方舟](https://docs.volcengine.com/docs/ark/context-cache?lang=zh) · DeepSeek V4.1 Flash | 640 / 未返回 | 640 / 未返回 | 640 / 0 |
| 火山方舟 · 豆包 Seed 2.1 Pro | 0 / 未返回 | 0 / 未返回 | 0 / 0 |
| [Kimi K3](https://www.kimi.com/academy/best-practices-for-context-caching) | 1,278 / 1,278 | 512 / 512 | 512 / 512 |
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events/) |  |  |  |
| [Anthropic](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) |  |  |  |
| [Google Gemini](https://ai.google.dev/api/generate-content) |  |  |  |
| [阿里云百炼](https://help.aliyun.com/zh/model-studio/explicit-cache-qwen4) |  |  |  |
| [AWS Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html) |  |  |  |
| [Mistral](https://docs.mistral.ai/inference/conversations/advanced/prompt-caching) |  |  |  |

**厂商额外字段**（均相对 `usage`）

- **Updream Chat** 同时返回 `prompt_tokens_details.created_cache_tokens`，与表中写入量相同，只计一次。
- **DeepSeek Chat** 还用 `prompt_cache_hit_tokens` 表示命中。`prompt_cache_miss_tokens` 表示未命中，不能用它推算写入量。
- **Kimi K3** 的 Chat 和 Messages 样本还出现了顶层 `cached_tokens`，与对应命中量相同。Messages 的 `cache_creation.ephemeral_5m_input_tokens` 和 `cache_creation.ephemeral_1h_input_tokens` 是写入量的分档明细。

Updream 取 12 月 9 日复测，外部服务取 11 月 26 日实测。火山 Messages 使用 `/compatible/v1/messages`。各组输入长度不同，数值仅用于确认字段是否返回及是否出现非零值，不能据此比较命中率。

## 2. 字段分析

**同名的 `input_tokens` 可能相差一个缓存前缀。** 11 月 26 日 Updream 重发样本中，Chat 和 Responses 直接返回 647 个总输入 token，Messages 返回 7 个普通输入、640 个命中、0 个写入。三者的总输入都是 647。

![同一笔 647 个输入 token 在三种接口中的取值方式](https://gitee.com/daaabei/markdown-assets/raw/master/assets/token-usage/2026-11-26/input-accounting.png)

| 对账问题 | 处理规则 |
|---|---|
| 普通输入和未命中有什么区别？ | **普通输入 = 总输入 − 命中 − 写入**。未命中 = 普通输入 + 写入。若写入单独收费，应从未命中量中扣除写入量后再计算普通输入费。 |
| 字段没返回能否按 0 处理？ | **未返回**表示这份响应没有提供该计数，**0** 表示明确报告零个 token。只有命中量时能计算未命中量，无法推算独立写入量。 |
| 哪些明细容易重复计算？ | Updream Chat 的 `created_cache_tokens` 与 `cache_write_tokens` 是同一笔写入。Responses 的 `*_per_turn` 数组用于核对汇总。已计入输出的推理 token 只统计一次。 |

## 3. 补齐建议

**P0 先修复已复现的问题，P1 补齐对账能力，P2 按实际产品能力扩展。** 表中“已有”表示维持现有行为并做回归验证。

| 优先级 / 补齐项 | Chat Completions | Responses | Messages | 验收标准 |
|---|---|---|---|---|
| **P0 流式用量** | 修复 `include_usage=false` 仍返回 10 次用量的问题 | 已有终止事件用量 | 已有累计用量 | Chat 省略或关闭开关时，非空用量块为 0 个，开启时仅末尾 1 个 |
| **P0 截断状态** | 核对 `length` | 截断时将 `response.completed` 改为 `response.incomplete` | 核对 `max_tokens` | 同一截断场景下，JSON 与 SSE 状态一致，保留实际生成量 |
| **P1 请求追踪** | 已有 `x-request-id` | 已有 `x-request-id` | 补 `request-id` 响应头 | 凭请求 ID 能查到对应推理和结算记录 |
| **P1 缓存对账** | 补 `prompt_cache_hit_tokens` 和 `prompt_cache_miss_tokens` | 按总输入减命中计算未命中 | 按普通输入加写入计算未命中 | 同一份计量数据经三个接口还原后，普通输入、命中、写入和输出分别一致 |
| **P1 异常结算** | 断流缺末块时核对服务端统计 | 同一轮用最新累计值覆盖 | 合并起始与末次用量 | 同一结算事件重放只入账一次，缺失用量标记待核对 |
| **P2 写入有效期** | 按有效期拆分写入 | 汇总逐轮分档值 | 补 `cache_creation` 分档 | 先验证 5 分钟和 1 小时实际保留时长，再核对分档之和等于总写入 |
| **P2 推理明细** | 已有 `reasoning_tokens` | 已有 `reasoning_tokens` | 可补 `output_tokens_details.thinking_tokens` | 推理明细有来源，已包含的输出只计一次 |

[完整调研、原始实测表与验收样例](https://gitee.com/daaabei/markdown-assets/blob/master/docs/token-usage/2026-11-26-api-fields.md)
