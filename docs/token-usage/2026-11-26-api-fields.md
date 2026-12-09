# Updream 计费接口补齐清单

2026-12-09 复测 · 三个接口均已返回缓存命中量和写入量。**优先修复 Chat 重复回传用量、Responses 截断误报完成。**

| 优先级 | 补齐项 | Chat Completions | Responses | Messages | 验收标准 |
|---|---|---|---|---|---|
| **P0** | **流式用量重复** | 关闭统计仍收到 10 次用量，需修复开关 | 已在终止事件返回 | 已返回累计值 | Chat 关闭或省略开关时返回 0 次非空用量，开启时仅末尾 1 次 |
| **P0** | **截断误报完成** | 核对 `length` | 截断时改发 `response.incomplete` | 核对 `max_tokens` | 达到输出上限时，流式和非流式均标为截断，保留实际输出量 |
| P1 | 请求追踪 | 已有 `x-request-id` | 已有 `x-request-id` | 补 `request-id` 响应头 | 凭请求 ID 可查到同一次推理和结算记录 |
| P1 | 缓存未命中量 | 补 `prompt_cache_hit_tokens` 和 `prompt_cache_miss_tokens` | 总输入减命中 | 普通输入加写入 | 命中 + 未命中 = 总输入，写入只计一次 |
| P1 | 异常对账 | 核对断流缺失的最终用量 | 核对多轮累计值 | 合并起始和末次用量 | 同一事件重放只入账一次，缺失用量保留未知 |
| P2 | 写入有效期 | 补输入分档明细 | 补各轮分档汇总 | 补 `cache_creation` 明细 | 先验证 5 分钟和 1 小时有效期，再核对分档之和等于总写入 |
| P2 | 推理用量 | 已有 `reasoning_tokens` | 已有 `reasoning_tokens` | 可补 `thinking_tokens` | 推理量已含在输出中，只计一次 |

[查看厂商对比、实测数据与完整验收样例](https://gitee.com/daaabei/markdown-assets/blob/98706d7855b5236eeda04b2c498f2229f4b914f6/docs/token-usage/2026-11-26-api-fields.md)
