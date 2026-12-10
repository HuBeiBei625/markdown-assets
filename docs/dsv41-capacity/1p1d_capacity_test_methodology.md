# DeepSeek V4.1 Flash｜混长请求下的 1P1D 容量实验方案

**一套 1P1D 每秒能稳定接多少请求？长请求突发时，普通请求受多大影响，多久能恢复？**

![容量实验五步流程，按输入、处理、输出说明如何从历史归档测到容量边界](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/dsv41-capacity/capacity-workflow.svg)

**8 个流量档位 × 4 组实验，共 32 个基础组合。** 用完整归档统计流量，用繁忙小时确定 L4，每轮按 60 分钟安排背景请求。下文每秒 2 条、持续 5 分钟的例子只演示发压和统计方法。

## 1. 用完整记录期确定流量基线

统计 2026 年 10 月 27 日 20:07:06 至 11 月 10 日 17:15:44（北京时间）历史归档中的全部可见记录。去重并排除已识别的测试流量后，得到以下三组数据。

| 统计范围 | 请求数 | 用途 |
|---|---:|---|
| 全部客户请求 | 568,207 | 确认流量构成，剔除 462,964 条非流式请求 |
| 全部流式请求 | **105,243** | 占客户请求的 18.52%。保留失败和断连，统计到达节奏、峰谷和每小时请求量，选取代表窗口 |
| 成功且输入输出长度齐全的流式请求 | **102,189** | 按同一请求的输入、输出长度联合抽样，生成新请求 |

全期平均每秒约 **0.088 条**。最忙的一分钟是 10 月 28 日 04:06，共 **961 条**。同样的请求总量，均匀发送可能掩盖瞬时积压，因此要对比稳态和峰谷两组。

### 输入和输出长度分布

**输入按 7 档统计。** 其中 6,480 条输入超过 256K 且不超过 512K（6.34%），另有 **2,206 条超过 512K（2.16%）**。最长输入为 900,523 个 token。

![102,189 条有效流式请求的七档输入和五档输出长度分布](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/dsv41-capacity/stream-length-profile.svg)

| 长度（token） | P50 | P95 | P99 | 长请求 |
|---|---:|---:|---:|---|
| 输入 | 36,029 | 361,759 | 660,490 | 23,317 条超过 128K，占 22.82% |
| 输出 | 172 | 1,587 | 4,346 | 10,245 条超过 1K，占 10.03% |

<details>
<summary>查看七档输入对应的输出分布、归档缺口和样本筛选方法</summary>

1K = 1,024 tokens。区间左开右闭，例如 32K–64K 表示输入超过 32K 且不超过 64K。各行的两类输出数相加等于该档请求数。

| 输入长度 | 输出 ≤1K | 输出 >1K | 请求数 | 占比 |
|---|---:|---:|---:|---:|
| ≤8K | 40,101 | 298 | 40,399 | 39.53% |
| 8K–32K | 9,278 | 275 | 9,553 | 9.35% |
| 32K–64K | 9,334 | 1,215 | 10,549 | 10.32% |
| 64K–128K | 14,971 | 3,400 | 18,371 | 17.98% |
| 128K–256K | 11,338 | 3,293 | 14,631 | 14.32% |
| 256K–512K | 5,059 | 1,421 | 6,480 | 6.34% |
| >512K | 1,863 | 343 | 2,206 | 2.16% |
| **合计** | **91,944** | **10,245** | **102,189** | **100%** |

- **归档范围。** 扫描 `dsv41_customer_traffic_20261112/access-*.jsonl.gz` 全部文件，沿用历史分析脚本的入口、模型和推理接口筛选规则。按请求 ID、时间、状态、耗时和路径去重，排除有测试标记或已知压测客户端的记录。时间戳按原脚本从 UTC 转为北京时间。
- **统计缺口。** 记录期内 10 月 28 日 09:45–10:00 和 17:00–17:15 的归档缺失，部分跨窗慢请求也可能漏记。保留时间轴并标注缺口，不把缺失当作确认空闲。全期均速按可见请求数除以首末记录跨度计算。
- **长度口径。** 102,274 条流式请求返回 2xx 且无异常标记，其中 85 条缺少完整长度。取总输入、总输出，缺失时分别回退到 `prompt_tokens`、`completion_tokens`。分位数按升序取累计占比首次达到目标的值。
- **正文模板。** 11 月 26 日分档包的 190 条真实请求中有 60 条原生流式请求（Chat 17、Messages 43），56 条纯文本和 4 条含图样本分开使用。48 条工程请求仅提供构造参数。各档权重来自上表，不能按模板数量分配流量。

</details>

## 2. 生成新请求，按会话自然复用前文

1. **安排发送。** 按历史到达节奏或指定速率生成计划。例如每秒 2 条，持续 300 秒，共发 600 条，间隔 0.5 秒。
2. **构造内容。** 按七档输入和两档输出组成的联合分布选任务，每轮更换材料与问题。保留长度和任务特征，避免循环发送相同正文。输出长度按实际生成结果统计。
3. **从首条请求开始统计。** 每轮只发送计划内的业务请求，不额外发送请求填充缓存。首轮直接发出，后续追问沿用本会话的前文并追加新问题。记录实际命中率、首个片段时延和吞吐量。

<details>
<summary>执行细节 · 会话关联、命中率观测与超长样本</summary>

每条计划记录租户、协议、计划时刻、会话、输入长度、目标输出档、前缀组、复用间隔、随机种子和正文哈希。到达量包含异常和缺失长度的请求，对这些位置按同类有效样本分配合成长度并标记来源。配对实验使用相同特征和时钟，每轮使用独立前缀空间。

- **保留会话顺序。** 有会话关联时，按原顺序和轮次间隔构造追问。关联缺失时标记为独立请求或合成会话，不能把合成复用当作历史事实。
- **区分复用和重复。** 例如用户先提交一份材料，再就同一份材料追问。两次请求都计入实验，第二次请求能复用多少前文由实际路由和缓存驻留决定。
- **观测命中率。** 历史归档缺少同期命中率，不设目标值。用引擎观测到的命中 token 总数除以对应的输入 token 总数，观测缺失时留空。每轮记录缓存初态和驱逐情况，不清空生产缓存。
- **生成长度。** 用真实任务校准自然停止长度。受控长输出单独测试，达到上限、提前停止和正常结束分开报告。

| 长度挑战 | 准备方式 | 有效性 |
|---|---|---|
| 256K / 512K 输入 | 每档生成 8 条不同长前缀，输出上限 256；另设共享前缀对照 | 模板化后误差 ≤1%，预留输出空间，超出服务上限标记不支持 |
| 8K / 16K / 20K / 30K 输出 | 每档 8 条约 2K 输入的流式新任务，独立测自然停止与受控生成 | 旧包中输入 ≤8K 且输出达到这些目标 95%–100% 的原生流式真实样本为 0。工程轮按实际生成量达标，提前结束单列 |

</details>

## 3. 固定一套 1P1D，按顺序加压

### 流量档位怎么分

**全期统计，按小时测试。** 历史归档覆盖北京时间 2026 年 10 月 27 日 20:07:06 至 11 月 10 日 17:15:44，跨度为 13 天 21 小时 8 分 38 秒。实验保留全期输入输出联合分布，每轮只取 60 分钟的到达节奏。

**L4 取繁忙小时的 521 条流式请求。** 按北京时间整点分桶，剔除首尾不足一小时的区间和含归档缺口的两个小时，保留 330 个完整小时（含 20 个零到达小时）。按小时请求量从低到高排序，取累计占比首次达到 90% 的值。对应窗口为 2026 年 11 月 5 日 01:00–02:00。

| 档位 | 相对 L4 | 每小时请求数 | 平均请求数/秒 | 实验覆盖 | 主要观察项 |
|---|---:|---:|---:|---|---|
| L1 | 50% | 261 | 0.073 | A、B、C、D | 记录低负载时延 |
| L2 | 70% | 365 | 0.101 | A、B、C、D | 观察队列变化 |
| L3 | 90% | 469 | 0.130 | A、B、C、D | 对比基线附近的表现 |
| L4 | 100% | 521 | 0.145 | A、B、C、D | 验证历史繁忙时段的表现 |
| L5 | 150% | 782 | 0.217 | A、B、C、D | 观察长请求对普通请求的影响 |
| L6 | 200% | 1,042 | 0.289 | A、B、C、D | 检查吞吐是否继续增长 |
| L7 | 300% | 1,563 | 0.434 | A、B、C、D | 定位排队和资源瓶颈 |
| L8 | 500% | 2,605 | 0.724 | A、B、C、D | 验证高压保护与恢复能力 |

每档计划量按 521 × 倍率四舍五入取整，平均速率为计划量 ÷ 3,600 秒。并发随响应耗时变化，实测平均、P95 和峰值在途数。D 组额外注入的长请求单列。500% 是计划测点，容量上限仍需实测。

**如何执行。** 从 L1 到 L8 逐档测试，每档均执行 A、B、C、D。每档 A、B 各 1 轮，C 组 3 种配比变化各测 2 个增幅，D 组 4 种突发规模共用同档 B 组对照。按每种突发规模测试一种长请求计算，**单套 1P1D 串行共 8 ×（1 + 1 + 6 + 4）= 96 轮，计划发压 96 小时**。排空、额外突发类型、边界搜索和独立复测另计。用 P50（117 条/小时）和 P99（1,344 条/小时）的历史窗口复核关键结论，分别记录结果，不改变主测倍率。

### 四组实验怎么跑

| 顺序 | 怎么跑 | 要得到的结果 |
|---|---|---|
| A · 稳态 | 均匀发送请求，按会话自然复用前文 | 稳定速率、实际命中率和时延 |
| B · 峰谷 | 保持 A 的总数和时长，按历史到达曲线发送 | 最差一分钟的延迟和积压 |
| C · 混长 | 沿用 B 的发送时刻，分别提高长输入、长输出、两者都长的占比 | 哪种变化最先拖慢普通请求 |
| D · 突发 | 以同档 B 组为背景，分轮在 1 秒内额外加 1、2、4 或 8 条长请求，与同档无突发轮对比 | 最多能加几条，多久恢复 |

**观察性能变化。** 逐档比较吞吐量、时延、成功率和资源利用率。若队列持续增长或吞吐停滞，按计划继续发压，记录积压峰值、时延变化和失败率。压力解除后跟踪队列回落和服务恢复时间。

**确定容量边界。** 各组独立判定。 同组、同配比下，在相邻通过档和失败档之间取中点复测，直至差距不超过通过档的 10%。若 L1 已失败，向下寻找通过档。若 L8 仍达标，在安全范围内每次增加 10% 继续探测，未找到失败档时只报下界。

<details>
<summary>执行细节 · 观测点、四组实验参数与发送误差</summary>

![请求经过网关、Router、Prefill 和 Decode 的观测点](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/dsv41-capacity/replay-path.png)

实际测试前登记各租户模型、并行度、上下文上限、SSE 超时、监控周期、NPU 物理卡与芯片资源数，核实历史日志权限与测试路由隔离。每轮将计划、脱敏请求标识和哈希、决策明细、P/D 资源时序与报告保存在远端 `runs/<run_id>/`。先读 `05_capacity_conclusions.csv` 和 `07_burst_comparison.csv`。每个结论能追溯到策略、租户、配置、流量画像和重复轮次。

**固定实验环境。** 在隔离链路上固定一套 1P1D，记录版本、并行配置、KV 容量、路由和超时。从首条请求起统计，按时钟发送。本档未达到验收门槛时，仍保留整轮观测数据。每轮结束后排空在途请求，确认恢复后再执行下一组合。

**保留峰谷。** B 组 L4 使用选定小时内的原始到达偏移和空闲间隔。其他档位按该小时各秒流量占比分配计划量，用最大余数法补足总量，保留空闲秒。每条请求生成新正文，按会话自然复用前文。配对轮记录实际命中率。

| 组别 | 控制变量与变化 | 从结果判断什么 |
|---|---|---|
| A 稳态 | 均匀到达，固定流式联合配比，按会话顺序发送 | 稳定 RPS、在途数、实际命中率和达标吞吐 |
| B 波动 | 保持 A 的请求数、时长和特征序列，换成流式峰谷。另做峰高固定、只改峰宽的一组 | 相同平均 RPS 下的队列峰值、最差一分钟和恢复时间 |
| C 混长 | 固定 B 时钟，分别增加长入、长出、双长比例。以 >32K 输入、>1K 输出分组，用整条新请求替换；单因素轮固定另一侧档位。先提高 5 个百分点，再试 10 个百分点 | Prefill、Decode、KV 的压力转移及短请求受损程度 |
| D 突发 | 先运行同档 B 组无突发对照。在相同背景的同一时刻分别测试 1、2、4、8 条长请求，注入前至少观察 5 分钟，结束后保留恢复观察时间。若背景本身不达标，只报告退化，不认定额外承载能力 | 各档可接受突发数、长请求完成率、普通请求退化与恢复时间 |

![相同背景下的额外突发对照](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/dsv41-capacity/burst-pair.png)

**发压器按绝对时间调度。** 均匀档第 i 条在 `t0 + i / λ` 发送，i 从 0 开始，λ 为计划 RPS。合成波动轮可取连续活跃块，保留块内相对秒级权重，按目标总数分配到每秒，余数按最大小数余量补齐，秒内按观测偏移或固定种子抖动。明确登记合成拼接。用单调时钟、异步连接池和独立突发连接；默认禁重试。前一条变慢时仍继续调度，限流策略仅作用在网关。

每条记录计划、实发、网关接收、放行、首片段和终态。初始迟发容差取 100 ms，过期跳过并计未发送，禁止集中追发。每秒核对 RPS、输入量、输出速率和在途量。到达率偏差超过 2% 或迟发 P95 超过 50 ms 先查发生器，稀疏流量按整档核对。发压器上限和网关拒绝分开统计。

八档主测每轮计划 60 分钟。另做边界搜索时，每个补测点至少 5 分钟且 100 个终态，关键档每轮目标 300 个，独立重复 3 次。搜索轮 20 分钟仍不足则标记证据不足。主测样本不足时单列并补测，不能直接判定通过。长生成按首 token、目标长度、生成时延、恢复和链路 deadline 单独预算。从首条计划请求开始测量，排空阶段单列。请求跨窗时按发出时刻归组并追到终态，完成吞吐按终态时刻统计。

</details>

## 4. 从单条请求算到整档结果

逐条记录 **计划发送 → 实际发送 → 网关接收与放行 → 首个生成片段 → 最后片段 → 终态**。按发出时间分组，跨过窗口结束才完成的也要追到终态。统计每分钟完成量时，按实际结束时间计数。

| 示例中发生了什么 | 怎么算 | 结果 |
|---|---|---:|
| 300 秒计划 600 条，全部按时送达且在配额内 | 600 ÷ 300 秒 | 每秒 2 条 |
| 2 条断连，598 条正常结束 | 598 ÷ 600 | 成功率 99.67% |
| 成功请求中有 22 条的 TTFT 或 TPOT 超标，按请求去重 | (598 − 22) ÷ 600 | 联合达标率 96% |
| 576 条既成功又满足时延要求 | 576 ÷ 300 秒 | **达标吞吐为每秒 1.92 条** |

断流、截断、配额内误拒都不能算成功。先核对发压器有没有漏发或迟发，再判断服务能力。这一轮的比例达标后，还要看分档时延和排队情况。

### 按输入长度和流量档位判定时延

**内部验收草案，数值待实测校准。** 下表是首个生成片段时延（TTFT）的建议上限，单位为秒。后续每个 token 的平均耗时（TPOT）统一以 **30 毫秒/token** 为上限，沿用原短输入目标。所有档位都记录实际值及 P95，固定的是门槛。

**512K 输入的 TTFT 最长为 4 分钟（240 秒）。** 根据现场经验，512K 输入的实际等待时间常超过 2 分钟。以 L4 为例，128K、256K、512K 分别对应 1、2、4 分钟。超过 512K 的请求暂按 240 秒单独验收，另报超限率和实际 P95。

| 输入长度 | L1 | L2 | L3 | L4 | L5 | L6 | L7 | L8 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| ≤8K | 4 | 5 | 5 | 5 | 5 | 6 | 6 | 6 |
| 8K–32K | 12 | 14 | 14 | 15 | 16 | 17 | 17 | 18 |
| 32K–64K | 24 | 27 | 29 | 30 | 32 | 33 | 35 | 36 |
| 64K–128K | 48 | 54 | 57 | 60 | 63 | 66 | 69 | 72 |
| 128K–256K | 96 | 108 | 114 | 120 | 126 | 132 | 138 | 144 |
| 256K–512K | 192 | 216 | 228 | 240 | 240 | 240 | 240 | 240 |
| >512K | 240 | 240 | 240 | 240 | 240 | 240 | 240 | 240 |

**查表示例。** L4 下输入 48K，落在 32K–64K 档。请求正常完成、TTFT ≤30 秒且 TPOT ≤30 毫秒/token 时，计为联合达标。两项同时超标只记一次。仅生成一个 token 的正常请求只考核 TTFT。

**如何折算。** L4 按各输入档上界相对 512K 的比例折算 240 秒，最短档（≤8K）沿用 5 秒。对于不超过 512K 的输入，L1–L8 暂按 L4 时延的 80%、90%、95%、100%、105%、110%、115%、120% 折算，四舍五入到秒，最高 240 秒。这些系数是实验假设，与发压倍率分开。独立试跑校准后冻结门槛，按租户、长度和负载分组检查 P95，样本不足的分组单列补测。

**跨档比较。** 同时按 L4 列的固定门槛复算所有档位的联合达标率与达标吞吐，以这套固定标准确定可比容量边界，避免通过放宽高负载门槛高估容量。分档验收和固定标准分别记录 `slo_profile_id`。

<details>
<summary>统计细节 · 流式终态、跨窗归属与拒绝率</summary>

按协议检查终态和截断原因。例如 Responses 事件为 `response.completed`，但内部状态为 `incomplete` 时仍需单列，不能计入成功数。

例如 10:04:58 发出、10:05:12 结束的请求，归入前一个五分钟窗口算成功率和延迟，归入后一个窗口算完成吞吐。两个窗口各自核对期初在途 + 新发出 − 已终止 = 期末在途。

**计时与分母。** TTFT 从实发到首个有效生成片段，另报计划到达至首片段和首正文。TPOT =（最后生成片段时刻 − 首片段时刻）÷（输出 tokens − 1）。仅输出一个 token 且正常结束的请求单列，时延只验 TTFT，缺少必要时标的请求不算通过。

**防止靠拒绝制造高分。** 对每个实验臂使用相同计划需求与预先冻结的租户配额。全需求达标率 = 达标数 / 计划数；准入率 = 放行数 / 网关收到的有效请求数。配额内按网关接收的合规请求计，单列超额 429、配额内误拒、5xx、断流、超时及未发送。准入后时延和全需求 goodput 一起看。业务满载率 = 计划 RPS / 同配比、命中状态和策略的已标定容量 × 100%。发压器受限、混合结构改变或基准未标定时留空。

</details>

## 5. 判定容量，给出运行建议

| 必须同时通过 | 建议验收门槛，待验证 |
|---|---|
| 首个生成片段等多久（TTFT） | 各组 P95 不超过第 4 步表中对应输入长度和负载档位的上限 |
| 后续每个 token 平均等多久（TPOT） | 所有档位的 P95 均 ≤30 毫秒/token |
| 请求是否可靠 | 配额内成功率和计时覆盖率均 ≥99%，联合达标率 ≥95% |
| 队列能否消化 | 连续观察 5 分钟，终态数达到发出数的 98% 以上，积压不持续增长 |
| 突发能否承受（仅 D 组） | 长请求完成目标负载，普通请求仍达标，两项 P95 增幅均 ≤20%，达标吞吐降幅 ≤10%，突发结束后 5 分钟内进入恢复区间 |

**容量边界由实测决定。** 同一配置和流量结构下，把三轮均通过的最高速率和更高的最低确认失败速率作为边界区间。在区间内取中点复测，直到两档相差不超过通过档的 10%。例如每秒 2 条连续三轮通过，每秒 2.2 条确认失败，就报告“稳定容量至少每秒 2 条，失败档为每秒 2.2 条”。没有失败档时只报下界。未找到通过档时不报可承载容量。

**交付结果。** 按租户、流量配比和缓存状态分别列出稳定速率、达标吞吐和首个瓶颈，写入 `05_capacity_conclusions.csv`。把突发条数、普通请求退化和恢复时间写入 `07_burst_comparison.csv`。

<details>
<summary>验收细节 · 队列、恢复判定与内部目标</summary>

| 维度 | 本轮验收草案 |
|---|---|
| 流式延迟 | TTFT P95 按第 4 步查表，TPOT P95 统一 ≤30 毫秒/token。逐租户、逐档报告，另列首正文时间和最大流式停顿。 |
| 成功与联合达标 | 配额内有效请求成功率 ≥99%，时延计时覆盖 ≥99%，成功且所有适用时延指标达标的请求占配额内有效请求的比例 ≥95%。缺失终态、断流和配额内误拒均未达标。 |
| 队列稳定 | 连续 5 个一分钟桶的完成与入流接近平衡，窗口终态数 / 发出数 ≥98%，队列净增 ≤max(2 条，初始队列的 5%)，最老等待无持续上升。核对跨窗进出。 |
| 突发恢复 | 普通请求继续满足 SLO，两项 P95 相对对照各增 ≤20%，goodput 降幅 ≤10%。额外突发完结后保持原背景，5 分钟内进入恢复区间。长请求本身也须完成目标负载。 |

恢复要求 TTFT 相对对照的增量 ≤max(对照值的 10%，100 ms)，TPOT 增量 ≤max(对照值的 10%，2 ms/token)，达标吞吐至少回到 90%，队列接近基线，连续 3 个不重叠有效分钟确认。样本不足延窗，分别记录进入恢复与确认恢复的时间。

上述门槛是本轮内部验收草案，尚未形成客户 SLA。按租户和输入长度分别验收，关键档独立运行 3 轮，每轮目标至少 300 个终态。

</details>

## 6. 业界方法如何用于容量实验

| 参考方法 | 实验设计 | 观察指标 |
|---|---|---|
| [Azure 预置吞吐](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/provisioned-get-started) | 固定发送速率，改变长输入占比 | 首次限流时的负载、429 比例 |
| [Amazon Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/quotas-token-burndown.html) | 分别增加输入和输出长度，独立测量两个阶段的压力 | Prefill 与 Decode 哪一侧先达到瓶颈 |
| [Envoy 全局限流](https://gateway.envoyproxy.io/docs/tasks/traffic/global-rate-limit/)与[自适应并发](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter) | 相同请求序列下对比固定限额和按时延调整并发 | 各长度档的达标吞吐、拒绝率 |
| [NVIDIA Dynamo](https://docs.nvidia.com/dynamo/dev/knowledge-base/modular-components/planner/overview) 与 [vLLM](https://docs.vllm.ai/en/latest/usage/metrics/) | 固定一套 1P1D，联合观察首个片段时延、生成间隔和队列 | 瓶颈阶段、积压与恢复时间 |

## 7. 定位瓶颈，复测并交付

| 观察到的组合信号 | 优先验证 | 对照动作 |
|---|---|---|
| TTFT 上升，P 等待年龄和未命中输入上升，D 有余量 | Prefill 或命中率下降 | 保持 RPS，降低冷长输入占比，检查 TTFT 是否回落 |
| TPOT 与生成停顿上升，D 活跃数高、输出吞吐趋平 | Decode | 固定输入，只缩减新增长输出，检查普通请求生成节奏 |
| Deferred 增长、交接耗时或错误上升，D 等不到数据 | KV 交接或缓存后端 | 对照传输日志、可用块和健康端点；故障档单列 |
| 网关排队或拒绝增加，P/D 空闲 | 租户配额、网关或客户端 | 按计划、实发、接收、放行四个计数定位缺口 |

只有对照动作使对应指标恢复才提高归因置信度。连续两档吞吐增加不足 5% 且时延和队列恶化，标记为吞吐平台候选。记录吞吐开始停滞的档位和时间，结合队列增长速度、失败率及恢复时间判断瓶颈。

### 用相同负载比较三种流控策略

在隔离环境先测无业务限流的基线，再测固定限额，最后测动态限额。三组保持相同的请求特征、到达节奏、缓存初态和资源配置，安全保护始终开启。分别报告单租户和多租户混跑下的达标吞吐、普通请求时延、拒绝率和恢复时间。

<details>
<summary>对照参数 · 租户混跑和动态限额</summary>

1. 以租户、模型版本、协议、输入输出配比、缓存状态为标定键。单租户执行 A–C，记录三次均通过的最高到达率及更高失败档，区间宽度目标 ≤10%。未找到失败点只报下界。对长入、长出和双长分别记录每秒未缓存输入、输出和峰值 KV 占用。部署、路由或负载结构变化后重新标定。
2. 以相同时间窗的混跑结果确定共享池预算。分别跑 1:1、1:4、4:1 的租户需求比，交换长短任务归属，测试一个租户空闲、借额后突然回流。无真实租户标记时用合成租户。逐租户验收保底和尾延迟，禁止相加各自独占峰值作为总容量。

初始每秒采样、每 10 秒决策，结合 60 秒滚动窗口。连续 3 个健康周期、有排队需求且时延低于门槛 80% 时，仅将受控资源的发放速率提高 5%，不超过已验证安全上界。连续 2 个周期出现时延越线或队列年龄上升且吞吐停滞时，将对应预算下调 15%，冷却 30 秒。无有效样本时冻结增量；指标过期回落到最近验证过的静态保底。以上是待调参初值，5 分钟稳态门槛另行验收。

</details>

### 五阶段交付计划

| 阶段 | 交付物 | 验收要点 |
|---|---|---|
| 1. 确认流量分布和验收门槛 | 全周期流量画像、长度联合分布、验收表 | 到达量和长度样本的分母可复算，归档缺口已标注 |
| 2. 校准新请求与发压器 | 新请求清单、会话关联规则、8 档 × 4 组发送计划 | 无非流式请求和重复正文，核对配比、缓存状态及发速 |
| 3. 测量稳定容量和突发上限 | 通过档、失败档、突发与恢复记录 | 关键档独立复测，保留完整时延和队列证据 |
| 4. 对比流控策略 | 无业务限流、固定和动态限额对照表 | 在相同需求下同时比较达标吞吐和拒绝率 |
| 5. 复测边界并提交报告 | 容量区间、瓶颈证据、恢复时间及限制 | 关键档三轮复验，未确认失败档时只报告下界 |

## 执行附录

### 紧急停发条件

仅在设备故障、服务崩溃、持续交接失败导致服务不可用，或 KV 等资源达到预设安全硬上限时，立即停止发送新请求。记录触发时刻、原因、在途请求状态和恢复时间，确认环境恢复后再继续。

排队增长、吞吐停滞和时延超标用于判断容量，不单独触发停发。中断轮次保留故障或过载证据，不能算作完整通过轮次。未执行的组合标记为 `not_run`。

<details>
<summary>报表规范 · 12 张 CSV 的表结构、字段与校验规则</summary>

| 文件 | 用途 | 一行代表什么 |
| --- | --- | --- |
| 00_run_info.csv | 实验环境、版本、配置和运行说明 | 一轮实验 run_id |
| 01_workload_profile.csv | 样本规模、输入输出分布及生成权重 | 一个工作负载中的一个输入/输出分层 |
| 02_capacity_steps.csv | 各并发/到达率档位的性能与业务满载率 | 一个档位、一次重复、一个请求群组、一个统计阶段 |
| 03_resource_pressure.csv | P/D、KV、网关和发生器资源压力 | 一个统计窗口、一个资源对象、一项指标 |
| 04_customer_experience.csv | TTFT、TPOT体验分档及联合达标比例 | 一个档位/窗口、一个群组、一项体验统计 |
| 05_capacity_conclusions.csv | 正常流量容量与超长突发可承受数量、运行建议 | 一个固定工作负载/缓存/SLO场景下的一项边界结论 |
| 06_burst_cases.csv | 对照/突发配置、注入数量及实际长度达标情况 | 一个突发档位的一次重复 |
| 07_burst_comparison.csv | 正常请求在对照和突发下的性能差异、恢复时间 | 一次配对的一个阶段/窗口 |
| 08_burst_requests.csv | 每条超长请求自身的时延与完成情况 | 一个实际送达的突发请求 |
| 09_errors.csv | 断连、超时、5xx、长度未达标等异常统计与简析 | 一个档位/窗口、一个群组、一种互斥终态类别 |
| 10_field_dictionary.csv | 各表字段的中文说明、类型、单位、分母和公式 | 一个文件中的一个字段 |
| 11_data_quality.csv | 缺失值、样本不足、未标定等解释 | 一个结果行中一个字段的数据质量问题 |

推荐先阅读 05_capacity_conclusions.csv，再查看 02_capacity_steps.csv 与 07_burst_comparison.csv，最后按编号追溯资源、错误和逐请求明细。每个 CSV 独立可读，关键配置使用关联编号保持一致；不要求读者从长段文字中寻找结论。

### 统一标识、字段格式与统计口径

| 规则 | 固定要求 |
| --- | --- |
| 编码 | UTF-8 with BOM，逗号分隔，标准CSV双引号转义，CRLF换行；只有一行表头，不合并单元格，不在表头前插标题 |
| 表头 | 英文 snake_case 稳定字段名；中文含义、单位、公式写入10_field_dictionary.csv |
| 原子字段 | 一列一个值；P50、P95、P99各自一列，对照值与实验值各自一列；不写“8.1秒/48ms”“16→32”“1→N”这样的复合单元格 |
| 数字 | 使用十进制数值，不带千位分隔符或单位字符串；tokens和请求数用整数 |
| 百分比 | 所有后缀_pct均为0–100口径，如70代表70%；变化百分点用_pp，与相对变化_pct区别开 |
| 时间单位 | TTFT/E2E使用_ms；TPOT使用_ms_per_token；片段间隔使用_ms；恢复及观察时长使用_s |
| 时间戳 | ISO 8601，显式时区+08:00；如2026-11-12T15:00:00+08:00，保留所需毫秒精度 |
| 全局标识 | run_id标识实验批次；每个结果行必须有row_id，且在该文件内唯一 |
| 配置关联 | workload_id标识固定流量配比，config_id标识部署与参数，slo_profile_id标识体验标准；变化后分配新编号 |
| 档位与重复 | case_id固定场景及负载档；repeat_id从1开始。每次重复单独保存，不只保存最好一次 |
| 对照关联 | pair_id关联同一背景流量/注入时刻/观察窗口下的对照和实验；baseline_case_id与experiment_case_id必须显式填写 |
| 群组 | request_group固定为background、burst或all；正常请求与超长请求分开统计，all只作补充 |
| 阶段/窗口 | phase使用steady、pre_burst、coexist、post_burst、drain；window_id及起止时间关联资源与性能结果；最差窗口用window_kind=worst，记录选择指标和窗口宽度 |
| 结果状态 | result_status仅取pass、fail、insufficient_data、unsupported、not_run；中文简析写analysis_cn，主要原因写reason_code |
| 缺失值 | 无数据、不适用、未标定均留空，不能写0或“待测”；原因登记到11_data_quality.csv并关联row_id及field_name |
| 零值 | 仅表示实际测得为零，如该档0条失败；无观测不得填零 |
| 原始材料 | JSONL/JSON/监控原始时序可继续作为内部复算证据，最终面向用户的结果与解释均在CSV中可读 |
| 数据内容 | 不把提示词、模型回答正文、凭据写入CSV；request_id使用测试标识或脱敏标识 |

每个结果表除00、10、11的自身元数据外，保留run_id、row_id及与本表有关的关联编号。10_field_dictionary.csv记录字段适用范围与主键；11_data_quality.csv可标记missing、not_applicable、not_calibrated、insufficient_samples、censored等原因。未完成的恢复观测需另报recovery_lower_bound_s，不能把观察上限当作已测恢复时间。

### 各表必需字段

下列为固定必需字段；执行器可以在末尾增加字段，但不得删除或改名，不得在同名字段下改变单位或分母。标识中无关项按字典定义留空。

#### 00_run_info.csv

run_id、row_id、schema_version、methodology_version、started_at、finished_at、config_id、model_id、image_digest、tokenizer_id、topology、prefill_replicas、decode_replicas、npu_resource_name、npu_resource_units、physical_npu_count、slo_profile_id、dataset_hash、plan_hash、raw_evidence_path、run_status、analysis_cn。

记录1P1D真实配置，NPU资源单位和物理卡数分开；物理卡数未核验时留空并标注，不能从资源单位自动换算。

#### 01_workload_profile.csv

run_id、row_id、workload_id、stratum_id、api、stream_mode、input_lower_tokens、input_upper_tokens、output_lower_tokens、output_upper_tokens、sample_count、payload_bytes、source_weight_pct、replay_weight_pct、input_p50_tokens、input_p95_tokens、output_p50_tokens、output_p95_tokens、cache_mode、is_synthetic、coverage_note_cn。

上下界的开闭约定必须写入字段字典；同一workload的分层应互斥且权重总和为100%。来源权重不可靠时不伪造source_weight_pct，注明估计方式；实际生成权重必须可复算。

#### 02_capacity_steps.csv

run_id、row_id、case_id、repeat_id、workload_id、config_id、slo_profile_id、request_group、phase、window_id、window_start_at、window_end_at、window_kind、load_mode、concurrency_target、inflight_mean、inflight_p95、inflight_peak、offered_rps、sent_rps、success_rps、input_p50_tokens、input_p95_tokens、output_p50_tokens、output_p95_tokens、output_tokens_per_s、output_tps_source、request_count、success_count、error_count、pending_count、ttft_valid_count、tpot_valid_count、ttft_p50_ms、ttft_p95_ms、ttft_p99_ms、tpot_p50_ms_per_token、tpot_p95_ms_per_token、tpot_p99_ms_per_token、e2e_p50_ms、e2e_p95_ms、e2e_p99_ms、success_rate_pct、slo_goodput_rps、slo_pass_rate_pct、load_reference_id、business_load_pct、concurrency_boundary_pct、queue_stable、result_status、reason_code、analysis_cn。

request_count为本行定义的实际送达cohort请求数；success_count、error_count、pending_count之和必须等于request_count。planned/sent/未送达差异另列planned_count、unsent_count，不能把未承接的开环流量隐藏。统计时点和超时终态遵循第 4 步的计时与分母口径；从首条计划请求开始统计，drain 阶段单列。

output_tokens_per_s必须说明来自引擎窗口增量还是完成cohort摊销；若引擎不能按background/burst拆分，不把全服务吞吐复制到两个群组中。流式计时缺失时保留缺失原因，服务端同名指标另设server_前缀。

#### 03_resource_pressure.csv

run_id、row_id、case_id、repeat_id、window_id、phase、component、node_ip、pod_name、device_id、metric_name、unit、sample_count、mean_value、p95_value、max_value、start_value、end_value、missing_sample_count、source、analysis_cn。

component区分prefill、decode、kv、gateway、load_generator；每个设备独立行，同时可以增加明确标注的角色聚合行。metric_name覆盖AICore利用率、HBM/KV占用、Running、Waiting、Deferred、排队年龄、KV传输错误、CPU/网络等实际可获得指标。不同单位及对象不得混成同一行；Deferred是Waiting子集，不重复相加。

#### 04_customer_experience.csv

run_id、row_id、case_id、repeat_id、window_id、request_group、slo_profile_id、metric_name、band_id、lower_bound、upper_bound、lower_inclusive、upper_inclusive、unit、count、denominator_count、share_pct、denominator_definition、analysis_cn。

TPOT五档使用有效TPOT请求作分母；TTFT>60/120/240/300秒使用明确定义的可判定请求集合，并独立报告未知计时数。四个超越率是嵌套统计，不能相加。配额内联合达标率以网关收到的配额内有效请求为分母，缺失计时不能算达标。不同分母不可混成一项客户满意度。

#### 05_capacity_conclusions.csv

run_id、row_id、boundary_id、scenario_type、workload_id、config_id、slo_profile_id、cache_mode、background_rps、background_load_pct、burst_type、target_input_tokens、target_output_tokens、output_control_mode、repeat_count、lambda_pass_rps、lambda_fail_rps、concurrency_pass、concurrency_fail、burst_n_pass、burst_n_fail、recommended_rps、recommended_load_pct、max_recovery_after_burst_s、bottleneck、result_status、reason_code、analysis_cn、limitation_cn。

scenario_type为steady_capacity或burst_tolerance；不适用的字段留空。steady结论给出最大通过和最小失败RPS/并发；burst结论给出背景负载、长度条件下的最大通过N与最小失败N。只有达到重复验证要求才称通过；未找到失败档只报告下界，不制造确定上限。各结论的证据档位另以evidence_case_id逐行关联，或在独立的关联CSV中一条关系一行，不能在一个字段中塞一串编号。

#### 06_burst_cases.csv

run_id、row_id、pair_id、case_id、baseline_case_id、repeat_id、workload_id、config_id、slo_profile_id、background_rps、background_load_pct、burst_type、target_input_tokens、target_output_tokens、output_control_mode、cache_mode、planned_n、sent_n、completed_n、success_n、target_length_met_n、target_length_met_pct、injected_at、actual_burst_span_ms、actual_input_tokens_total、actual_output_tokens_total、first_burst_sent_at、last_burst_terminal_at、observe_duration_s、result_status、reason_code、analysis_cn。

一次只填写一个长度和N。planned_n、sent_n、success_n不能合并为“8/8/7”一列；目标长度与实际tokens分开。target_length_met_pct的分母为sent_n，分母为0时留空；被拒绝、提前终止和达到目标但超时的结果分别可追踪。

#### 07_burst_comparison.csv

run_id、row_id、pair_id、repeat_id、baseline_case_id、experiment_case_id、window_id、phase、window_kind、window_start_offset_s、window_duration_s、request_group、baseline_request_count、experiment_request_count、baseline_ttft_p95_ms、experiment_ttft_p95_ms、ttft_p95_increase_pct、baseline_tpot_p95_ms_per_token、experiment_tpot_p95_ms_per_token、tpot_p95_increase_pct、baseline_e2e_p95_ms、experiment_e2e_p95_ms、baseline_goodput_rps、experiment_goodput_rps、goodput_drop_pct、baseline_success_rate_pct、experiment_success_rate_pct、success_rate_change_pp、baseline_slo_pass_rate_pct、experiment_slo_pass_rate_pct、slo_pass_rate_change_pp、total_recovery_s、recovery_after_burst_s、recovery_confirmed、recovery_lower_bound_s、result_status、reason_code、analysis_cn。

此表主比较对象固定为background；burst自身放08表。对照与实验使用相同相对时间窗口和分层口径；共同窗口不足不能直接输出有效对照结论。恢复时间可在同一配对的各阶段行重复注明为“整轮属性”，不得按这些行相加。

延迟增幅=(实验值/对照值−1)×100；goodput降幅=(1−实验值/对照值)×100；成功率变化_pp=实验成功率_pct−对照成功率_pct。分母为0或缺失时比例留空并登记问题；保留负数，不将改善截断为0。

#### 08_burst_requests.csv

run_id、row_id、pair_id、case_id、repeat_id、request_id、burst_type、target_input_tokens、actual_input_tokens、target_output_tokens、actual_output_tokens、target_length_met、output_control_mode、scheduled_at、sent_at、first_token_at、last_token_at、terminal_at、ttft_ms、tpot_ms_per_token、e2e_ms、max_chunk_gap_ms、http_status、response_flags、finish_reason、terminal_category、success、error_code、analysis_cn。

一条超长请求一行，不只输出N条平均值。N很小时重点看每条值及范围；没有生成到目标长度不能作为该长度的完整压力证据。逾期未终态的请求保留pending及观察截止时间，不删除。

#### 09_errors.csv

run_id、row_id、case_id、repeat_id、window_id、request_group、terminal_category、http_status、response_flags、error_code、error_count、denominator_count、error_rate_pct、duration_p50_ms、duration_p95_ms、duration_p99_ms、zero_response_bytes_count、cause_confidence、analysis_cn。

终态类别采用冻结的互斥优先级，覆盖网关超时、客户端deadline、断连、后端错误、请求拒绝、无效响应等；原因不确定记unknown，不能仅凭DC就认定网络故障。HTTP200/DC和200/SI也计异常。实际输出未达目标但正常EOS结束，属于“负载有效性问题”，单独类别/统计维度，不与请求失败重复相加。

同一份异常汇总明确计数维度：终态失败与长度未达标不能混合相加；用stat_dimension区分terminal_error与load_validity。前者以送达请求为分母并与02表error_count核对，后者以送达突发请求为分母并与06表核对。cause_confidence区分confirmed、supported、unknown，简要原因必须有对应日志或统计证据。

#### 10_field_dictionary.csv 与 11_data_quality.csv

10表固定字段：schema_version、file_name、column_name、label_cn、data_type、unit、nullable、enum_values_description、definition_cn、denominator_definition、formula、key_role。

11表固定字段：run_id、row_id、source_file、source_row_id、field_name、issue_code、detail_cn。每个具体问题一行，用于解释未标定、低样本、超出支持长度、未恢复和监控缺失；不能用空白悄悄掩盖实验限制。

### 满载率与 CSV 结果校验

| 检查项 | 必须满足 |
| --- | --- |
| 满载率参照 | 02表load_reference_id指向05表同配置/配比/SLO的boundary_id；基准未标定时business_load_pct留空 |
| 突发满载率 | 06表background_load_pct仅表示背景负载；不能把加入超长请求后的总RPS除以旧容量，输出虚假的“突发总满载率” |
| 数量守恒 | 送达=成功+失败+未终态；计划=送达+未送达；重复/重试口径显式登记 |
| 百分比复算 | 每个share/rate字段的分母可见；数量与比例能复算，百分点与相对变化不混用 |
| 时延单位 | TTFT/E2E统一毫秒，TPOT为毫秒每token；历史秒值转入时必须转换 |
| 分位数 | 从请求级有效数据计算；不平均多个P95得到总体P95；按重复独立呈现 |
| 配对有效性 | pair_id、repeat_id、背景配比、窗口及配置一致；少量突发请求不混入正常请求P95 |
| 失败与缺失 | 失败、超时、未完成不从分母消失；无有效计时有coverage或数据质量说明 |
| 重复与边界 | 05表结论可追溯实际档位；未找到失败档不得宣称100%边界已确认 |
| 文件可读性 | 使用CSV解析器回读；列数一致、表头唯一、关联编号有效、无多余索引列 |
| 结论可读性 | 05表和07表必须有中文简析，回答能承受多少、影响多大、恢复多久、瓶颈在哪及证据限制 |
| 未执行场景 | 明确not_run/unsupported及原因；不填虚构数值，不把示例行混入实测结果 |

本轮采用 schema_version=1.2，沿用 00–11 表的统计粒度，仅列出本次实验使用的关联字段。后续新增字段可提高小版本；改单位、分母、标识或行粒度必须提高主版本并保留旧版说明。

字段 methodology_version 使用方案修订日期或内容哈希。流式工作负载将 stream_mode 固定为 stream。02 表的 capacity_tier 记录 L1–L8，tier_basis 填所选小时窗口编号，主测 tier_reference_rps 为 521 / 3,600。独立容量搜索轮留空这三列，用 offered_rps 记录测点。traffic_multiplier 记录档位名义倍率，另以背景计划量 / 521 核对取整后的实际倍率，与业务满载率分列，容量未标定时业务满载率留空。

每个 case_id 只绑定一个决策策略、流量画像与租户组合。单租户和汇总记录由不同 workload_id 区分，保留 pair_id 关联。

| 表 | 追加列 | 用途 |
|---|---|---|
| 01 | tenant_key、profile_window、seed、prefix_group_count、body_duplicate_count、observed_hit_pct | 验证生成内容、样本权重与实际缓存命中率 |
| 02 | capacity_tier、tier_basis、tier_reference_rps、traffic_multiplier、policy_id、tenant_key、planned_count、unsent_count、gateway_received_count、admitted_count、rejected_429_count、in_quota_count、in_quota_rejected_count、offered_goodput_pct、send_lag_p95_ms | offered_goodput_pct 为达标数 / 计划数 × 100。按请求 ID 关联，分开登记客户端未发送与传输未到达。 |
| 03 | policy_id、budget_dimension、budget_limit、budget_unit、oldest_wait_ms、telemetry_age_ms | 对齐限额调整、瓶颈与监控过期时间 |
| 05 | tenant_key、policy_id、guaranteed_rps、borrowed_rps、quota_profile_id、rollback_trigger | 逐租户列出基准、保底和实际借用量 |
| 09 | incomplete_stream_count | 记录未正常结束的流式请求，按请求 ID 去重 |

逐条记录计划、接收、排队、放行、首片段、终态和资源释放时间，关联策略版本及拒绝原因。缺失项在 11 表记录原因。

</details>
