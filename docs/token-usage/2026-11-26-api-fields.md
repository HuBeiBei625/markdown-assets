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

![Updream 热缓存样本的三条读取路径。Chat 和 Responses 直接读取总输入 647，Messages 将普通输入 7、命中 640 和写入 0 相加，得到同样的 647。](https://gitee.com/daaabei/markdown-assets/raw/master/assets/token-usage/2026-11-26/input-accounting.png)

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

以下是改进建议。P1 面向对账和已有协议兼容，P2、P3 按产品实际提供的能力实施。

| 优先级 | 改进项 | 现状与验收条件 |
|---|---|---|
| P1 | 请求追踪 | Chat、Responses 返回 `x-request-id`。Messages 有正文 `id`，样本未返回请求追踪头。建议补齐 `request-id`，让客户端凭该值查到同一次 Router 请求和结算记录。[Anthropic 请求 ID](https://platform.claude.com/docs/en/api/overview) |
| P1 | DeepSeek Chat 字段兼容 | 可新增 `prompt_cache_hit_tokens` 和 `prompt_cache_miss_tokens`。前者等于 `P.cached_tokens`，两者之和等于 `prompt_tokens`。命中量未知时保留未知状态 |
| P1 | 缓存写入定义 | 明确写入统计的依据、有效期、重复写入与收费规则。两个写入别名值应一致，只记一次。区分缺失、零值和非零值 |
| P1 | 断流、重试与多轮对账 | 验证断流、重试和重复消费，同一计费记录只入账一次。终止统计缺失时标记待核对。用至少两轮推理核对逐轮输入、读写和输出之和，防止同一轮累计值被重复相加 |
| P2 | 按缓存有效期拆分写入 | Messages 传入 `cache_control.ttl="1h"` 后返回创建量 384，但缺少分档明细。先验证实际保留时长与计价规则，再提供 5 分钟和 1 小时分档，分档之和应等于总创建量 |
| P2 | Messages 推理明细 | 引擎能准确提供时，可增加 `output_tokens_details.thinking_tokens` 扩展。已计入输出的推理量不得重复收费 |
| P2 | 工具调用 | Responses 已返回 `output_tokens_details.tool_output_tokens`。如支持托管搜索或抓取，再按实际执行次数分别计量，避免把生成工具调用参数算作工具执行 |
| P3 | 多模态明细 | 接入图像或音频模型时，按模态报告输入和缓存命中量，核对各分项与总量的包含关系 |

### 建议的 Chat 字段兼容示例

以下为设计示例，新增的命中与未命中字段尚未在 Updream 样本中返回。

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

若采用独立写入定价，4,000 个未命中 token 中有 3,000 个写入缓存，普通输入为 1,000。结算时分别计普通输入 1,000、读取 6,000、写入 3,000、输出 500。推理量 200 已含在输出中，合计 10,500 个 token。
