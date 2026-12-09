# 三种推理接口的 token 计量字段对照与 Updream 改进建议

**2026-12-09 更新** · Updream 三个接口均能分别报告缓存读取量和写入量。建议优先修复两处流式兼容问题：Chat 关闭用量回传后仍发送累计值，Responses 达到输出上限时仍发出完成事件。下文保留 11 月实测，随后列出九家外部服务与 Updream 的对比、12 月复测及验收条件。

2026-11-26 实测。四个服务都能返回输入、输出和缓存命中量。缓存写入的差异最大：Kimi K3 和 Updream 的三个接口都观测到了非零写入；DeepSeek 直连和火山网关在 Chat、Responses 中省略写入字段，在 Messages 中返回写入字段，样本值为 0。

## 11 月 26 日 · 三种接口的字段与实测值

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

![Updream 热缓存样本的三条读取路径。Chat 和 Responses 直接读取总输入 647，Messages 将普通输入 7、命中 640 和写入 0 相加，得到同样的 647。](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/token-usage/2026-11-26/input-accounting.png)

图中使用 Updream 重发样本。首次请求同样是 647 个输入 token，但组成变为普通输入 **7**、读取 **0**、写入 **640**。Chat 和 Responses 的总输入已经包含这三部分；Messages 的 `input_tokens` 只包含普通输入。读取和写入都有独立计量时，普通输入 = 总输入 − 读取 − 写入。对于只报告读取量的接口，总输入 − 读取只能得到**未命中量**，不能据此推算实际写入量。

Updream Chat 的两个写入字段是别名。Updream Responses 还返回 `I.input_tokens_per_turn`、`I.cached_tokens_per_turn` 和 `I.cache_write_tokens_per_turn`；这些是逐轮明细，不能再加到汇总值中。本次验证了单轮响应。流式对账时，Chat 读取正常结束前的最终用量块，Responses 读取终止事件里的 `response.usage` 并核对 `response.status`，Messages 以最终 `message_delta.usage` 的累计值为准。缺失最终用量的断流请求应单独核对。把同一次请求的多个累计事件相加会重复计算。

## 11 月 26 日 · 取样范围与入口

- **DeepSeek** 使用直连模型 `deepseek-flash`。Chat 的命中别名只计一次；Messages 样本的普通输入 135 加上命中 512，等于总输入 647。[Chat 字段](https://api-docs.deepseek.com/api/create-chat-completion/) · [Responses 字段](https://api-docs.deepseek.com/api/create-response/) · [Messages 用量口径](https://api-docs.deepseek.com/guides/anthropic_api/)
- **火山** 使用已配置网关的 `volcengine/deepseek-v4.1-flash` 和 `doubao-seed-2.1-pro`。成功的完整 POST 路径依次为 `/v1/chat/completions`、`/v1/responses`、`/compatible/v1/messages`。同主机直接 POST `/responses` 对这两个模型返回 404。两个模型的字段结构相同，豆包样本重发时命中仍为 0。表中 Messages 来自返回 `type="message"` 的 Anthropic 入口。[方舟缓存字段](https://docs.volcengine.com/docs/ark/context-cache?lang=zh) · [方舟 Messages](https://docs.volcengine.com/docs/ark/messages-api?lang=en)
- **Kimi** 取直连 `kimi-k3`，Messages 路径为 `/anthropic/v1/messages`。一次省略 `cache_control` 的响应报告了 512 个 5 分钟写入 token，后续显式设置 5 分钟 TTL 的样本报告读取 512、写入 0。官方说明省略该参数时只读缓存，此处保留实测差异；样本未与账单核对。[Kimi 缓存读写与 TTL 说明](https://www.kimi.com/academy/best-practices-for-context-caching)
- **Updream** 取在线服务 `default/updream-dsv41flash-prod` 的 `deepseek-v41-flash-1017-w8a8`，通过 Router 调用三种同步推理接口，另行核对流式用量。独立 Batch 部署未纳入。全文比较响应报告的 token 用量，未核对扣款金额。

## 12 月 9 日 · 九家外部服务与 Updream 对比

OpenAI、Anthropic、阿里云百炼、Gemini、Bedrock 和 Mistral 六家依据官方文档整理。DeepSeek、火山和 Kimi 沿用 11 月的接口实测，Updream 使用 12 月复测。**文档未列出**只说明所引接口文档没有单列该计数，**未返回**和 **0** 则描述实际响应。厂商名链接指向对应文档。

| 服务与代表接口 | 输入 / 输出字段 | 缓存命中 | 缓存写入 | 对账时需注意 |
|---|---|---|---|---|
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events/) · Chat | `prompt_tokens` / `completion_tokens` | `P.cached_tokens` | 文档未列出 | 开启 `include_usage` 后仅最终用量块提供整次统计，断流可能收不到该块 |
| [Anthropic](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) · Messages | `input_tokens` / `output_tokens` | `cache_read_input_tokens` | `cache_creation_input_tokens` | 总输入要加回读写量。5 分钟、1 小时写入量分别列在 `cache_creation` 下 |
| [DeepSeek](https://api-docs.deepseek.com/api/create-chat-completion/) · Chat | `prompt_tokens` / `completion_tokens` | `P.cached_tokens`、`prompt_cache_hit_tokens` | 未返回 | 两个命中字段等值，另有 `prompt_cache_miss_tokens` |
| [火山方舟](https://docs.volcengine.com/docs/ark/chat-api?lang=zh) · 网关 Chat | `prompt_tokens` / `completion_tokens` | `P.cached_tokens` | 未返回 | 方舟文档另列音频缓存和搜索次数，具体字段取决于所用功能 |
| [Kimi K3](https://www.kimi.com/academy/best-practices-for-context-caching) · Chat | `prompt_tokens` / `completion_tokens` | `P.cached_tokens` | `P.cache_write_tokens` | 普通输入、读取、写入三者互斥。响应头可区分写入有效期 |
| [阿里云百炼](https://help.aliyun.com/zh/model-studio/explicit-cache-qwen4) · 兼容 Chat | `prompt_tokens` / `completion_tokens` | `P.cached_tokens` | 部分模型有 `P.cache_write_tokens`、`P.cache_creation_input_tokens` | 支持情况取决于模型和接入渠道。部分模型提供 `P.cache_creation` 分档明细 |
| [Google Gemini](https://ai.google.dev/api/generate-content) · GenerateContent | `promptTokenCount` / `candidatesTokenCount` | `cachedContentTokenCount` | 生成响应文档未列出 | 字段位于 `usageMetadata`。总量还涉及 `thoughtsTokenCount` 和 `toolUsePromptTokenCount` |
| [AWS Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html) · Converse | `inputTokens` / `outputTokens` | `cacheReadInputTokens` | `cacheWriteInputTokens` | `cacheDetails` 按有效期拆分写入量 |
| [Mistral](https://docs.mistral.ai/inference/conversations/advanced/prompt-caching) · Chat | `prompt_tokens` / `completion_tokens` | `P.cached_tokens` | 所引缓存文档未列出 | `prompt_cache_key` 可提高命中机会，实际读取量取返回值 |
| **Updream** · Chat | `prompt_tokens` / `completion_tokens` | `P.cached_tokens` | `P.cache_write_tokens`、`P.created_cache_tokens` | 两个写入字段只计一次。Responses 另有逐轮数组，Messages 采用普通输入口径 |

## 12 月 9 日 · Updream 线上复测

对同一在线服务分别发送非流式请求，再以相同前缀发起流式请求。每个接口使用独立前缀，输出上限为 16 个 token。普通输入按总输入减去读取和写入量核算，Messages 可直接读取普通输入。

| 接口 | 总输入 | 普通输入 | 首次读取 / 写入 | 重发读取 / 写入 | 输出 |
|---|---:|---:|---:|---:|---:|
| Chat Completions | 458 | 74 | 0 / 384 | 384 / 0 | 16 |
| Responses | 461 | 77 | 0 / 384 | 384 / 0 | 16 |
| Messages | 458 | 74 | 0 / 384 | 384 / 0 | 16 |

三组数据均满足 **总输入 = 普通输入 + 缓存读取 + 缓存写入**。Chat 和 Responses 均返回推理明细，本次 Messages 未返回。Responses 的逐轮数组只验证了单轮，工具调用产生多轮推理时的汇总仍需验证。

### P0 · 修复两处已复现的流式协议差异

**Chat Completions** 在关闭用量回传时仍发送累计统计。下表统计单次请求中 `usage` 非空的事件数，实际数量会随输出分块变化。[OpenAI 流式规范](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events/)

| 请求的 stream_options | 实测非空事件数 | OpenAI 兼容模式验收值 |
|---|---:|---:|
| 省略 | 10 | 0 |
| `include_usage=false` | 10 | 0 |
| `include_usage=true` | 9 | 1 |
| `include_usage=true, continuous_usage_stats=false` | 6 | 1 |

建议 Router 按客户端参数控制输出。开启统计时，在 `[DONE]` 前只发送一个 `choices=[]` 的非空用量块。若保留连续统计扩展，应由调用方显式开启。样本中 458 个输入 token 重复出现在 10 个事件里，逐块求和会误记成 4,580。实际扣费需另查网关账单。

**Responses** 在达到 `max_output_tokens=16` 时，非流式响应的状态为 `incomplete`。流式响应的 SSE 事件名和 JSON 的 `type` 都是 `response.completed`，而内部 `response.status` 为 `incomplete`，`incomplete_details.reason` 为 `max_output_tokens`。按事件名统计会把这条截断请求计为正常完成。[OpenAI 终止事件规范](https://developers.openai.com/api/reference/resources/responses/streaming-events/)

验收时分别覆盖正常完成、达到输出上限和失败。SSE 事件名、JSON 的 `type` 和响应状态应对应 `response.completed`、`response.incomplete`、`response.failed`。达到上限的样本仍需保留实际生成的 16 个输出 token。修复前，消费端应同时检查内部状态和截断原因。

### 后续补齐项与验收条件

**三个入口都要覆盖非流式 JSON 和流式 SSE。** 先把同一次推理的用量核对清楚，再按各协议的字段含义返回。下文是建议的适配方案和待执行的验收用例。标为“新增”或“扩展”的字段属于设计建议，不能据此判断线上已经支持。P0 对应上文复现的两处问题，P1 解决对账和兼容性，P2、P3 随底层能力开放。

#### 1. 三个接口怎样表示同一笔用量

假设一次请求总输入 10,000，命中 6,000，写入 3,000，普通输入 1,000。输出 500，其中推理占 200。下表的路径都从 `usage` 开始，`P` 和 `I` 沿用前文定义。

| 计量项 | Chat Completions | Responses | Messages |
|---|---|---|---|
| 总输入 10,000 | `prompt_tokens` | `input_tokens` | 由普通输入、命中、写入三项相加还原 |
| 命中 6,000 | `P.cached_tokens`，建议新增等值的 `prompt_cache_hit_tokens` | `I.cached_tokens` | `cache_read_input_tokens` |
| 写入 3,000 | `P.cache_write_tokens`，兼容别名 `P.created_cache_tokens` | `I.cache_write_tokens` | `cache_creation_input_tokens` |
| 未命中 4,000 | 建议新增 `prompt_cache_miss_tokens`，等于总输入减命中 | `input_tokens − I.cached_tokens` | `input_tokens + cache_creation_input_tokens` |
| 普通输入 1,000 | `prompt_tokens − P.cached_tokens − P.cache_write_tokens` | `input_tokens − I.cached_tokens − I.cache_write_tokens` | 直接取 `input_tokens` |
| 输出 500 | `completion_tokens` | `output_tokens` | `output_tokens` |
| 推理 200，已含在输出中 | `completion_tokens_details.reasoning_tokens` | `output_tokens_details.reasoning_tokens` | 建议扩展 `output_tokens_details.thinking_tokens` |
| 总量 10,500 | `total_tokens` | `total_tokens` | 总输入加 `output_tokens`，由采集端计算 |

**验收重点**：同一份计量记录通过三个协议序列化后，均应还原为普通输入 1,000、命中 6,000、写入 3,000、输出 500。未命中量包含写入量。若写入独立定价，只对 1,000 个普通输入收取普通输入费。别名、推理明细和逐轮数组都不能再累加到总量。

#### 2. P0 · JSON、SSE 和结束状态

| 接口 | 非流式 JSON | 流式 SSE | 通过条件 |
|---|---|---|---|
| Chat Completions | 取顶层 `usage`，核对 `choices[].finish_reason` | 省略或关闭 `include_usage` 时无非空用量块。开启后，在 `[DONE]` 前发送一次 `choices=[]` 的最终用量块 | 覆盖上文四组参数。普通文本自然结束为 `stop`，达到输出上限为 `length`。关闭客户端用量回传时，服务端仍能对账 |
| Responses | 取顶层 `usage`、`status` 和 `incomplete_details` | 从终止事件的 `response.usage` 取值。核对 SSE 事件名、JSON `type` 和 `response.status` | 正常、截断、失败分别对应 `response.completed`、`response.incomplete`、`response.failed`。截断原因是 `max_output_tokens` 时保留实际输出量。失败且无有效用量时标记待核对 |
| Messages | 取顶层 `usage` 和 `stop_reason` | 从 `message_start.message.usage` 建立初值，按字段用 `message_delta.usage` 的最新累计值覆盖。保留后续事件省略的输入明细，在 `message_stop` 确认正常收尾 | 自然结束、达到上限、请求工具分别核对 `end_turn`、`max_tokens`、`tool_use`。若起始事件有输入、末次更新仅有输出，仍须完整还原四项用量 |

Messages 的增量事件携带累计计数。若输出依次为 0、5、16，最终输出应为 16。若同一输入计数出现在起始和结束事件，输入也只记一次。[Anthropic 流式说明](https://platform.claude.com/docs/en/build-with-claude/streaming) · [OpenAI Chat 流式说明](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events/) · [OpenAI Responses 事件](https://developers.openai.com/api/reference/resources/responses/streaming-events/)

#### 3. P1 · 请求追踪、计量来源与异常对账

| 补齐项 | Chat Completions | Responses | Messages | 验收条件 |
|---|---|---|---|---|
| 请求追踪 | 保留 `x-request-id`，关联正文或流中的 `id` | 保留 `x-request-id`，关联 `response.id` | 新增 `request-id` 响应头，关联正文 `id` 或 `message_start.message.id` | 三种协议的 JSON 和 SSE 均能从响应头查到 Router、P/D 子请求及结算记录。请求 ID 和响应对象 ID 分开保存 |
| 命中与未命中 | 新增两个 DeepSeek 兼容字段，命中别名与 `P.cached_tokens` 一致 | 以 `I.cached_tokens` 和总输入推导未命中 | 以普通输入加创建量推导未命中 | 命中加未命中等于总输入。任一必要值缺失时保留未知，避免把未知命中算作全额未命中 |
| 写入来源 | 写入两个别名来自同一计数。只有旧别名时允许回读 | 保留首轮写入和后续各轮写入，核对数组总和 | `input_tokens` 扣除读写各一次。若上游已提供普通输入，直接采用 | 首轮输入和缓存以 Prefill 统计为准，生成输出以 Decode 统计为准。别名冲突或读写之和超过总输入时，标记异常并暂停自动结算 |
| 多轮与工具续接 | 客户端回填工具结果发起新请求，按该次请求的实际输入计量 | 按引擎子请求标识更新每轮累计值，再汇总。首轮校正不得覆盖后续轮次 | `tool_use` 结束当前请求，后续携带 `tool_result` 的请求单独记录 | 同一轮多次更新只保留最终值。多次独立请求可按会话汇总，同时保留每次请求的明细 |
| 断流与重试 | 缺最终用量块时区分主动关闭统计和意外断流 | 缺终止事件或仅有中间事件时查服务端记录 | 收到 `error` 或缺 `message_stop` 时保留最近累计值供核查 | 记录生成状态和计量完整性。相同结算事件重放只入账一次。重试产生独立推理时保留每次尝试，按业务幂等规则核对 |

**两轮 Responses 验收样例**：设 `input_tokens_per_turn=[1000,1200]`、`cached_tokens_per_turn=[0,800]`、`cache_write_tokens_per_turn=[896,256]`、`output_tokens_per_turn=[40,60]`。汇总应得到输入 2,200、读取 800、写入 1,152、普通输入 248、输出 100、总量 2,300。第二轮输出从 20 更新到 60，整次输出仍为 100。任一轮写入未知时，总写入也应保留未知。输入、读取、写入和输出数组应按同一轮次顺序对齐。

**异常样例**：在相同计费记录上分别回放两次最终事件、删掉写入字段、显式传入写入 0、构造命中加写入大于输入四种情况。预期依次为只入账一次、写入未知、确认零写入、阻止异常值进入结算。断流后如能从服务端取得可信最终统计，可补记一次并保留关联证据。仅凭文本内容相同不能判定请求重复。[Anthropic 请求追踪](https://platform.claude.com/docs/en/api/overview)

#### 4. P2 / P3 · 按实际能力扩展明细

| 优先级与能力 | Chat Completions | Responses | Messages | 验收条件 |
|---|---|---|---|---|
| P2 缓存有效期 | 建议在 `P.cache_creation` 下分档 | 建议在 `I.cache_creation` 下分档，先汇总各轮实际创建量 | 建议采用 `cache_creation.ephemeral_5m_input_tokens` 和 `cache_creation.ephemeral_1h_input_tokens` | 仅有 5 分钟、1 小时两档时，分档之和等于总写入。无分档依据时保留未知，禁止将全部写入默认归入高价档 |
| P2 推理用量 | 核对 `completion_tokens_details.reasoning_tokens` | 核对 `output_tokens_details.reasoning_tokens` 与跨轮输出 | 引擎可提供准确计数时再扩展 `output_tokens_details.thinking_tokens` | 覆盖关闭思考、开启思考、思考中截断。已确认关闭且用量已知时为 0，无法测量时保留未知。推理量超过输出总量时触发核查 |
| P2 工具调用 | 区分模型生成的 `tool_calls` 与服务端实际执行 | 保留 `output_tokens_details.tool_output_tokens` 及逐轮明细，另计托管工具执行次数 | 区分客户端 `tool_use` 和服务端工具，按实际能力返回 `server_tool_use` 明细 | 只生成一次客户端函数调用时，托管工具执行次数为 0。一次真实托管搜索产生多个流式事件时，按执行记录只记一次。工具 token 与调用次数分别核对 |
| P3 多模态 | 支持音频时可提供 `P.audio_tokens` 和音频命中明细 | 按输入、输出分别在 `input_tokens_details`、`output_tokens_details` 内扩展 | 保持普通输入、读取、创建三项口径，另行约定分模态扩展 | 使用纯文本、图文混合、音频重复前缀验收。分模态命中不能超过对应模态输入。仅在分类互斥且覆盖全部输入时校验分项之和等于总量 |

12 月 9 日的 Messages 请求传入 `cache_control.ttl="1h"`，响应报告创建 384 个 token，未给出 TTL 分档。**实际保留时长仍待验证。** 建议在可控环境中为三个接口分别准备独立前缀，记录实际写入档位、创建时刻和过期时刻，在有效期内与过期后各验证一次。若读取会续期，用不同前缀分别测试两个时间点，并排除路由切换、提前淘汰的影响。仅有请求参数或 HTTP 200 无法证明 1 小时保留已生效。[Kimi 有效期说明](https://www.kimi.com/academy/best-practices-for-context-caching) · [Bedrock 缓存明细](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html)

#### 5. 三个接口共用的回归用例

先将下列固定计量数据分别传入三种协议的 JSON 和 SSE 输出逻辑，再把返回值还原为统一的四项用量。表中每行总输入均为 1,000，输出均为 50。数字用于测试字段映射，线上缓存块大小与模板可能改变实际命中量。

| 场景 | 命中 | 写入 | 普通输入 | Chat / Responses 总输入 | Messages 的 `input_tokens` | 验收重点 |
|---|---:|---:|---:|---:|---:|---|
| 无读写 | 0 | 0 | 1,000 | 1,000 | 1,000 | 显式零值能被保留 |
| 首次写入 | 0 | 896 | 104 | 1,000 | 104 | 写入只计一次 |
| 重复命中 | 896 | 0 | 104 | 1,000 | 104 | 命中部分不再计入写入 |
| 部分命中并新增写入 | 640 | 256 | 104 | 1,000 | 104 | 未命中为 360，其中普通输入仅 104 |

以上四组数据覆盖 **3 个接口 × 2 种返回方式 × 4 个场景，共 24 个基础用例**。Chat 流式基础用例开启 `include_usage`。每个用例核对输入、输出、读取、写入和总量 1,050。另行覆盖开关、截断、断流、别名冲突、缺失字段和多轮更新。验收记录应包含请求标识、接口、传输方式、终止状态、服务端最终统计与客户端解析结果。

### 同一笔用量的三种 JSON 返回示例

以下三个片段均为建议方案，展示同一笔计量数据。Chat 的命中与未命中别名、Messages 的推理明细属于拟新增字段。示例省略与用量无关的正文及可选扩展。

**Chat Completions**

```json
{
  "usage": {
    "prompt_tokens": 10000,
    "completion_tokens": 500,
    "total_tokens": 10500,
    "prompt_cache_hit_tokens": 6000,
    "prompt_cache_miss_tokens": 4000,
    "prompt_tokens_details": {
      "cached_tokens": 6000,
      "cache_write_tokens": 3000,
      "created_cache_tokens": 3000
    },
    "completion_tokens_details": {
      "reasoning_tokens": 200
    }
  }
}
```

**Responses**

```json
{
  "usage": {
    "input_tokens": 10000,
    "input_tokens_details": {
      "cached_tokens": 6000,
      "cache_write_tokens": 3000,
      "input_tokens_per_turn": [10000],
      "cached_tokens_per_turn": [6000],
      "cache_write_tokens_per_turn": [3000]
    },
    "output_tokens": 500,
    "output_tokens_details": {
      "reasoning_tokens": 200,
      "output_tokens_per_turn": [500]
    },
    "total_tokens": 10500
  }
}
```

**Messages**

```json
{
  "usage": {
    "input_tokens": 1000,
    "cache_read_input_tokens": 6000,
    "cache_creation_input_tokens": 3000,
    "output_tokens": 500,
    "output_tokens_details": {
      "thinking_tokens": 200
    }
  }
}
```
