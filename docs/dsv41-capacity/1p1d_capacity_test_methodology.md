# DeepSeek V4.1 Flash｜1P1D 容量实验方案

**一套 1P1D 每秒能稳定接多少请求？遇到长请求突发，普通请求要多久才能恢复？**

![1P1D 容量实验流程图，每步列出输入、处理过程与输出，未确定边界时回到第 3 步复测](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/dsv41-capacity/capacity-workflow-20261209.png)

第 1 步和流量分级表使用现网数据。**每秒 2 条、持续 5 分钟** 仅用于演示加压和统计，容量上限待测。

## 1. 从现网取样，确定要测的流量

取 2026 年 12 月 8 日 11:00 至 9 日 09:30 的流式 Responses 请求。**全部 350 条用于统计到达时间和失败率。其中 3 条断连，其余 347 条用于统计长度和缓存分布。** 非流式请求全程剔除。

![各输入长度档的请求占比和缓存读取比例](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/dsv41-capacity/stream-cache-profile-20261209.png)

| 要保留的特征 | 现网实测 | 生成时怎么用 |
|---|---|---|
| 输入长度 | 中位数 32,185，P95 为 89,038 tokens | 按图中四档配比抽样，1K = 1,024 tokens |
| 输出长度 | 中位数 269，P95 为 4,320 tokens | 按同一条记录的输入、输出选任务，保留长入长出的关联 |
| 缓存读取 | 读到的 token 占总输入的 87.55% | 保留每条记录的读取比例，避免所有请求都命中相同比例 |

这个窗口只代表该入口。最忙一分钟有 15 条请求。实验沿用长度和峰谷特征，逐档提高发送速率。

<details>
<summary>查看四档明细、采样条件与旧样本筛选结果</summary>

| 输入长度 | 请求数 | 历史输出 >1K | 缓存读取 / 总输入 | token 命中率 |
|---|---:|---:|---:|---:|
| ≤8K | 23 | 0 | 91,648 / 103,140 | 88.86% |
| 8K–32K | 159 | 24 | 3,168,896 / 3,599,752 | 88.03% |
| 32K–128K | 160 | 32 | 7,056,640 / 8,123,712 | 86.86% |
| >128K | 5 | 4 | 736,256 / 797,964 | 92.27% |
| **合计** | **347** | **60** | **11,053,440 / 12,624,568** | **87.55%** |

1K = 1,024 tokens，区间左开右闭。输入 P50 / P95 为 32,185 / 89,038，输出为 269 / 4,320。347 条均有缓存读取，但其中 22 条命中不到一半，238 条命中至少 90%。逐请求命中比例 P10 / P50 / P90 为 70.3% / 95.4% / 99.0%。随后 09:30–09:50 留出的 99 条有效记录命中率为 89.19%，输入 P95 升至 154,498。两段分别验证，禁止把单个窗口推广到其他租户或协议。该入口缺少可核验的租户标签，先以入口为一个实验流量组。

网关 access 按请求开始时间、入口、模型、POST、协议与 stream 筛选。统计结果仅代表该入口可见记录，尚未逐条确认客户身份。用量样本要求 2xx、无异常标记、usage_complete=1、读取状态正常、总输入正且读取不超过总输入。下一次取样需复核重复 ID、探测流量、跨窗慢请求及采集完整性。历史命中率按有效记录加权，并报告覆盖率 347/350。

远端材料目录 `/mnt/sfs_turbo/fubei/dsv41_migration/dsv41_capacity_tiers_20261126_114623/`。核对 190 条真实请求后，保留原生流式 60 条（Chat 17、Messages 43，其中 4 条含图另测），剔除 130 条非流式。旧 32 格中流式覆盖 25 格。48 条工程请求均为流式，只取构造参数。旧 9,131 个到达位置仅 128 个是流式，其中 91 个放宽过匹配；废止旧样本编号回放和 C/D 位置替换表。旧样本没有原生 Responses，按目标协议重新生成并验证，Chat、Messages 另设校准轮。

</details>

## 2. 生成新请求，先把缓存调准

1. **排好时间。** 示例档共 600 条，每隔 0.5 秒发一条。每条写清计划时刻、输入长度、输出目标、会话和目标缓存读取量。
2. **构造内容。** 例如一条 32K 输入希望命中 75%，先预热约 24K 的共享前文，再拼入 8K 新材料和问题。每条正文唯一，输出按实际生成量统计。
3. **小流量试跑。** 现网配比轮的命中率（总读取量 ÷ 总输入量）应在 84.55%–90.55% 之间，再核对各档长度和命中率。通过后固定配比，正式加压时如命中率下降，照实记录。

<details>
<summary>执行细节 · 前缀隔离、命中率校准与超长样本</summary>

准备一个**场景清单**，每行记录租户、协议、计划到达、会话及轮次、输入长度、预期输出档、前缀组、目标读取量、复用间隔、随机种子与新正文哈希。每轮使用独立前缀命名空间和种子，跨轮更换会话内容，配对实验共享清单的特征与时钟。严禁用 60 条样本循环填满时长。

1. **按联合分布抽样。** 从同一条有效记录读取长度、读取量和输出档，按活跃时段分块抽样，保留长入长出的关联。用不同文档片段、任务、工具参数和历史轮次生成新会话。短答、摘要、长文等任务先小样本校准生成长度，保留自然 EOS。历史输出用于选任务，按实际生成量验收。
2. **控制可复用前缀。** 输入为 L、目标读取为 R 时，用相同模板预置可共享的会话前文，按实际缓存块向下取整到 R 附近，后接新问题和材料补足 L。例：32K 输入、75% 目标，约 24K 前文配 8K 新内容。固定共享段的工具顺序和序列化，变量放在共享边界之后。模板化后校验长度和前缀哈希，整条请求去重。真实会话关系未知时标为合成会话。
3. **复现实际驻留。** 先用隔离命名空间或新前缀空间完成可追踪的预热，记录用时和 token 成本。计量期按会话间隔自然复用，所有额外预置请求单列并计入资源负载。对照轮对齐路由、缓存初态、TTL、可用块及驱逐状态；冷轮从靠前的可变段打散前缀，跨租户隔离。不得清空生产缓存。
4. **先校准，再冻结。** 低缓存、现网配比、高复用三轮分别测试。低/高轮先试 ≤10% 和 ≥95%，记录真正可达值。现网轮用 Σ读取 / Σ总输入验收，暂定整体偏差 ≤3 个百分点、样本足够的各档 ≤5 个百分点，同时核对读取比例分位数、输入输出分布与实际未命中 tokens/s。每档不足 30 条仅作描述。偏差超限先查路由、复用距离、驱逐和模板，再重做预热。正式加压后若命中下降，保留为压力结果，禁止在线调样掩盖退化。

| 长度挑战 | 准备方式 | 有效性 |
|---|---|---|
| 256K / 512K 输入 | 每档生成 8 条不同长前缀，输出上限 256；另设共享前缀对照 | 模板化后误差 ≤1%，预留输出空间，超出服务上限标记不支持 |
| 8K / 16K / 20K / 30K 输出 | 每档 8 条约 2K 输入的流式新任务，独立测自然停止与受控生成 | 旧包中输入 ≤8K 且输出达到这些目标 95%–100% 的原生流式真实样本为 0。工程轮按实际生成量达标，提前结束单列 |

</details>

## 3. 固定一套 1P1D，按顺序加压

### 流量档位怎么分

**L4 是现网 1 倍流量。** 选定同一入口、同一时间窗，按原始到达数和时长定基线。第 1 步的完整窗口为 22.5 小时、350 条，最忙一分钟 15 条。下表按这个窗口等时换算，包含空闲时段。

| 流量档位 | 相对现网 | 全窗口计划量 | 测试目的 |
|---|---:|---:|---|
| L1 · 0.5 倍 | 50% | 175 条 | 记录低流量下的时延 |
| L2 · 0.7 倍 | 70% | 245 条 | 观察流量增加后的排队变化 |
| L3 · 0.9 倍 | 90% | 315 条 | 与现网基线做近邻对照 |
| **L4 · 现网基线** | **100%** | **350 条** | **检查现网负载下能否达标** |
| L5 · 放量 | 110% 起 | 385 条起 | 检查增加流量后能否继续达标 |

**还原现网用 B 组 L4。** 保留原到达时刻、峰谷和空闲间隔，按现网长度与缓存分布生成新请求。A 组 L4 只保持相同均速，改为均匀发送。若改用繁忙时段，单独登记起止时间和请求数，重新计算该窗口的 1 倍流量。

**找容量边界另做阶梯加压。** 先单条跑通并预热 2–3 分钟，再用并发翻倍探路，按时钟逐档提速。第 2 步的每秒 2 条、5 分钟 600 条仅演示这一轮怎么算。

### 四组实验怎么跑

| 顺序 | 怎么跑 | 要得到的结果 |
|---|---|---|
| A · 稳态 | 均匀发请求，分别测低命中、现网命中和高命中 | 各缓存状态的稳定速率 |
| B · 峰谷 | 保持 A 的总数和时长，按现网到达曲线发送 | 最差一分钟的延迟和积压 |
| C · 混长 | 沿用 B 的发送时刻，分别提高长输入、长输出、两者都长的占比 | 哪种变化最先拖慢普通请求 |
| D · 突发 | 背景保持 A 稳定速率的 70%，在 1 秒内额外加 1、2、4、8 条长请求，与无突发轮对比 | 最多能加几条，多久恢复 |

**每档按第 4、5 步判定。** 若 1 倍已不达标，向下找通过档。若超过 1 倍仍达标，继续向上找失败档。队列连续增长两分钟且完成速度不再提高时，停发并等待在途请求结束。

<details>
<summary>执行细节 · 观测点、四组实验参数、发送误差与停止条件</summary>

![请求经过网关、Router、Prefill 和 Decode 的观测点](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/dsv41-capacity/replay-path.png)

实际测试前登记各租户模型、并行度、上下文上限、SSE 超时、监控周期、NPU 物理卡与芯片资源数，核实历史日志权限与测试路由隔离。每轮将计划、脱敏请求标识和哈希、决策明细、P/D 资源时序与报告保存在远端 `runs/<run_id>/`。先读 `05_capacity_conclusions.csv` 和 `07_burst_comparison.csv`。每个结论能追溯到策略、租户、配置、流量画像和重复轮次。

**先测固定资源边界，再比较限流策略。** 在隔离链路固定一套 1P1D，记录版本、并行配置、KV 容量、路由和超时。保留安全停机条件。先单请求冒烟，低速预热约 2–3 分钟至稳定，再做 1、2、4、8、16、32、64 闭环并发探测。找到排队区间后，以上一稳定档完成速率为搜索起点，转为按时钟发送。起点通过则每次加 10%，失败则逐次减半，找到通过与失败两端后再二分。若最小并发已失败，先排查单请求和链路。搜索起点与现网 1 倍速率分别记录。

现网对照轮按选定窗口等时运行。B 组 L4 不拼接活跃块，不压缩时间。其他倍数按原有峰谷权重增减到达数。固定各轮的输入、输出及命中分布目标。突发轮用已验证容量的 70% 作背景，另记突发条数。

| 组别 | 控制变量与变化 | 从结果判断什么 |
|---|---|---|
| A 稳态 | 均匀到达，固定流式联合配比，分别跑三种缓存条件 | 每种条件的稳定 RPS、在途数和达标吞吐 |
| B 波动 | 保持 A 的请求数、时长和特征序列，换成流式峰谷。另做峰高固定、只改峰宽的一组 | 相同平均 RPS 下的队列峰值、最差一分钟和恢复时间 |
| C 混长 | 固定 B 时钟，分别增加长入、长出、双长比例。以 >32K 输入、>1K 输出分组，用整条新请求替换；单因素轮固定另一侧档位。先提高 5 个百分点，再试 10 个百分点 | Prefill、Decode、KV 的压力转移及短请求受损程度 |
| D 突发 | 相同总量分别安排在峰前、峰中、峰后及分散时刻。另在稳定容量 70% 的背景上持续运行至少 5 分钟，随后在 1 秒内额外注入 1、2、4、8 条长请求，在实测通过与失败交界处补测 50% 与 90% | 可接受条数、长请求完成率、普通请求退化和恢复 |

![相同背景下的额外突发对照](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/dsv41-capacity/burst-pair.png)

**发压器按绝对时间调度。** 均匀档第 i 条在 `t0 + i / λ` 发送，i 从 0 开始，λ 为计划 RPS。合成波动轮可取连续活跃块，保留块内相对秒级权重，按目标总数分配到每秒，余数按最大小数余量补齐，秒内按观测偏移或固定种子抖动。明确登记合成拼接。用单调时钟、异步连接池和独立突发连接；默认禁重试。前一条变慢时仍继续调度，限流策略仅作用在网关。

每条记录计划、实发、网关接收、放行、首片段和终态。初始迟发容差取 100 ms，过期跳过并计未发送，禁止集中追发。每秒核对 RPS、输入量、输出速率和在途量。到达率偏差超过 2% 或迟发 P95 超过 50 ms 先查发生器，稀疏流量按整档核对。发压器上限和网关拒绝分开统计。

容量搜索每档至少 5 分钟且 100 个终态，关键档每轮目标 300 个，独立重复 3 次。搜索轮 20 分钟仍不足则标记证据不足。现网对照轮按原窗口跑完，样本不足时仅做描述。长生成按首 token、目标长度、生成时延、恢复和链路 deadline 单独预算。预热、测量和排空分开。请求跨窗时按发出时刻归组并追到终态，完成吞吐按终态时刻统计。

达到安全上限即停止提速。设备故障、持续交接失败或 KV 达到预设硬水位时立即停止加压，故障轮不参与容量标定。

</details>

## 4. 从单条请求算到整档结果

逐条记录 **计划发送 → 实际发送 → 网关接收与放行 → 首个生成片段 → 最后片段 → 终态**。按发出时间分组，跨过窗口结束才完成的也要追到终态。统计每分钟完成量时，按实际结束时间计数。

| 示例中发生了什么 | 怎么算 | 结果 |
|---|---|---:|
| 300 秒计划 600 条，全部按时送达且在配额内 | 600 ÷ 300 秒 | 每秒 2 条 |
| 2 条断连，598 条正常结束 | 598 ÷ 600 | 成功率 99.67% |
| 成功请求里另有 22 条超过时延门槛 | (598 − 22) ÷ 600 | 联合达标率 96% |
| 576 条既成功又满足时延要求 | 576 ÷ 300 秒 | **达标吞吐为每秒 1.92 条** |

断流、截断、配额内误拒都不能算成功。先核对发压器有没有漏发或迟发，再判断服务能力。这一轮的比例达标后，还要看分档时延和排队情况。

<details>
<summary>统计细节 · 流式终态、跨窗归属与拒绝率</summary>

Responses 同时检查事件类型、内部 `response.status` 和截断原因。即使事件名是 `response.completed`，内部为 `incomplete` 也要单列，保留实际输出量。Chat 的累计 usage 只取最后有效值。

例如 10:04:58 发出、10:05:12 结束的请求，归入前一个五分钟窗口算成功率和延迟，归入后一个窗口算完成吞吐。两个窗口各自核对期初在途 + 新发出 − 已终止 = 期末在途。

**计时与分母。** TTFT 从实发到首个有效生成片段，另报计划到达至首片段和首正文。TPOT =（最后生成片段时刻 − 首片段时刻）÷（输出 tokens − 1）。仅输出一个 token 且正常结束的请求单列，时延只验 TTFT，缺少必要时标的请求不算通过。

**防止靠拒绝制造高分。** 对每个实验臂使用相同计划需求与预先冻结的租户配额。全需求达标率 = 达标数 / 计划数；准入率 = 放行数 / 网关收到的有效请求数。配额内按网关接收的合规请求计，单列超额 429、配额内误拒、5xx、断流、超时及未发送。准入后时延和全需求 goodput 一起看。业务满载率 = 计划 RPS / 同配比、命中状态和策略的已标定容量 × 100%。发压器受限、混合结构改变或基准未标定时留空。

</details>

## 5. 判定容量，给出运行建议

| 必须同时通过 | 建议验收门槛，待验证 |
|---|---|
| 首个生成片段等多久（TTFT） | 输入 ≤32K 时 P95 ≤10 秒，更长时 ≤60 秒 |
| 后续每个 token 平均等多久（TPOT） | 输入 ≤32K 时 P95 ≤30 毫秒，更长时 ≤50 毫秒 |
| 请求是否可靠 | 配额内成功率和计时覆盖率均 ≥99%，联合达标率 ≥95% |
| 队列能否消化 | 连续观察 5 分钟，终态数达到发出数的 98% 以上，积压不持续增长 |
| 突发能否承受（仅 D 组） | 长请求完成目标负载，普通请求仍达标，两项 P95 增幅均 ≤20%，达标吞吐降幅 ≤10%，突发结束后 5 分钟内进入恢复区间 |

**容量边界由实测决定。** 同一配置和流量结构下，把三轮均通过的最高速率和更高的最低确认失败速率作为边界区间。在区间内取中点复测，直到两档相差不超过通过档的 10%。例如每秒 2 条连续三轮通过，每秒 2.2 条确认失败，就报告“稳定容量至少每秒 2 条，失败档为每秒 2.2 条”。没有失败档时只报下界。未找到通过档时不报可承载容量。

**交付结果。** 按租户、流量配比和缓存状态分别列出稳定速率、达标吞吐和首个瓶颈，写入 `05_capacity_conclusions.csv`。把突发条数、普通请求退化和恢复时间写入 `07_burst_comparison.csv`。网关先按混跑通过档的 80% 试运行，再根据突发结果调整。

<details>
<summary>验收细节 · 队列、恢复判定与对外 SLA</summary>

| 维度 | 本轮验收草案 |
|---|---|
| 流式延迟 | 输入 ≤32K 时 TTFT P95 ≤10 秒、TPOT P95 ≤30 ms/token；更长输入分别 ≤60 秒、≤50 ms/token。逐租户、逐档报告，另列首正文时间和最大流式停顿。 |
| 成功与联合达标 | 配额内有效请求成功率 ≥99%，时延计时覆盖 ≥99%，成功且所有适用时延指标达标的请求占配额内有效请求的比例 ≥95%。缺失终态、断流和配额内误拒均未达标。 |
| 队列稳定 | 连续 5 个一分钟桶的完成与入流接近平衡，窗口终态数 / 发出数 ≥98%，队列净增 ≤max(2 条，初始队列的 5%)，最老等待无持续上升。核对跨窗进出。 |
| 突发恢复 | 普通请求继续满足 SLO，两项 P95 相对对照各增 ≤20%，goodput 降幅 ≤10%。额外突发完结后保持原背景，5 分钟内进入恢复区间。长请求本身也须完成目标负载。 |

恢复要求 TTFT 相对对照的增量 ≤max(对照值的 10%，100 ms)，TPOT 增量 ≤max(对照值的 10%，2 ms/token)，达标吞吐至少回到 90%，队列接近基线，连续 3 个不重叠有效分钟确认。样本不足延窗，分别记录进入恢复与确认恢复的时间。

**SLA 草案。** 在客户与服务方签署前，上述门槛作为内部 SLO。按租户、模型和配额范围约定计量入口、月度窗口、正常流量及允许突发、时延档、最低样本量、可用性、排除项和违约补偿。例如月度配额内成功率目标 99% 时，一万条有效请求最多允许 100 条失败。超额判定保留可复核的配额快照，不能事后把过载误拒改成超额。试验报告同时提供最差分钟与月度汇总所需原始计数。

</details>

---

## 配套方案与执行附录

<details>
<summary>网关流控 · 租户标定、瓶颈判定、业界对标与部署分工</summary>

**以每秒成功且满足体验门槛的请求数（goodput）选运行点。** 当持续提速只能增加等待、无法增加达标吞吐时，退回最近一个稳定档。一个租户突然增加长输入时，优先收紧它消耗的 Prefill 预算，给短请求和正在生成的流留出空间。

### 租户容量先标定，再共享

1. 以租户、模型版本、协议、输入输出配比、缓存状态为标定键。单租户执行 A–C，记录三次均通过的最高到达率及更高失败档，区间宽度目标 ≤10%。未找到失败点只报下界。对长入、长出和双长分别记录每秒未缓存输入、输出和峰值 KV 占用。部署、路由或负载结构变化后重新标定。
2. 以相同时间窗的混跑结果确定共享池预算。分别跑 1:1、1:4、4:1 的租户需求比，交换长短任务归属，测试一个租户空闲、借额后突然回流。无真实租户标记时用合成租户。逐租户验收保底和尾延迟，禁止相加各自独占峰值作为总容量。
3. 全局按资源维度预留余量，初始取联合通过档的 80%，再以 D 的恢复结果调整。例如，同一混跑点测得每秒安全处理 10 万个未缓存输入 tokens 和 2,000 个输出 tokens（仅作算例），初始分别发放 8 万和 1,600；任一维度耗尽时，该维度就是当前约束。每个维度的保底总和不超过池预算。剩余额度按权重借用，回流先停借再恢复保底，已接入的流继续完成。各租户分短、长队列，按预计资源成本加权轮转，设置最长等待与老化优先级。

### 一条请求怎样被放行

| 关口 | 预算与判定 | 超出时怎么做 |
|---|---|---|
| 租户入口 | 从认证身份取租户，检查全局共享 RPM、突发桶和在途上限。多网关共用原子扣减，或分配总量有界的短租约 | 缺额先算预计等待；无法在剩余首 token 时限内获准时返回 429 和 Retry-After |
| Prefill | 预算单位为未缓存 token/s。用模板化输入 L 减去保守可命中量，按长度实测修正。缺少前缀证据按全量预留 | 冷缓存或长输入升高时先限制新增长输入，并留足短请求份额 |
| Decode | 预留活跃序列槽，按租户和任务的历史输出分位数估计生成量，受请求上限约束；生成中分段续扣输出 token 预算 | 长生成占满时减少新增长输出。低估部分进入后续额度结算，避免中断已放行的流 |
| KV 与传输 | 按块核算新增驻留、输出增长和交接暂存，复用块按引擎确认值扣减。核对 P/D 两侧可用块与交接健康 | 超上下文走参数错误；资源暂缺时有界等待，健康异常时摘除异常路由，无健康后端返回 503 |

例：两个请求都是 128K 输入，一个有证据可复用 120K，另一个是冷前缀。预计新增 Prefill 分别为 8K 和 128K，相差 16 倍。两者仍需分别核算 Decode 上下文与 KV 驻留。若仅知道总体命中率 87.55%，不能给每条请求预扣这个折扣。

**多维预算同时满足才放行。** 速率桶每次按经过时间补充至桶深上限，初始桶深从一次合法大请求和实测安全突发共同确定；单次成本超过安全桶深时分流到长请求池或明确拒绝。入队不长期占用部分预算。放行时一次预占，按请求 ID 幂等结算实际读取和生成量；终态、取消或租约超时后核对引擎释放再回收并发与 KV。缓存写入计费量与调度预算分别记账。

### 动态调节和瓶颈判定

初始每秒采样、每 10 秒决策，结合 60 秒滚动窗口。连续 3 个健康周期、有排队需求且时延低于门槛 80% 时，仅将受控资源的发放速率提高 5%，不超过已验证安全上界。连续 2 个周期出现时延越线或队列年龄上升且吞吐停滞时，将对应预算下调 15%，冷却 30 秒。无有效样本时冻结增量；指标过期回落到最近验证过的静态保底。设备故障、持续交接失败或 KV 硬水位触发立即保护。以上是待调参初值，5 分钟稳态门槛另行验收。

| 观察到的组合信号 | 优先验证 | 对照动作 |
|---|---|---|
| TTFT 上升，P 等待年龄和未命中输入上升，D 有余量 | Prefill 或命中率下降 | 保持 RPS，降低冷长输入占比，检查 TTFT 是否回落 |
| TPOT 与生成停顿上升，D 活跃数高、输出吞吐趋平 | Decode | 固定输入，只缩减新增长输出，检查普通请求生成节奏 |
| Deferred 增长、交接耗时或错误上升，D 等不到数据 | KV 交接或缓存后端 | 对照传输日志、可用块和健康端点；故障档单列 |
| 网关排队或拒绝增加，P/D 空闲 | 租户配额、网关或客户端 | 按计划、实发、接收、放行四个计数定位缺口 |

只有对照动作使对应指标恢复才提高归因置信度。连续两档吞吐增加不足 5% 且时延和队列恶化，标记为吞吐平台候选。稳态队列连续增长两分钟且完成能力停滞时停发排空；峰值轮按预设在途上限、最长排队年龄、硬水位和 deadline 停止。

### 业界对标与能力落地

| 业界做法 | 本方案如何采用 | 落地位置 |
|---|---|---|
| [Azure 预置吞吐](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/provisioned-get-started)按请求形态估计容量消耗，并通过 429 反馈重试时间 | 每租户用自己的流量画像标定，预约后按实际消耗校正 | 客户网关与全局配额服务 |
| [Amazon Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/quotas-token-burndown.html)区分模型的输入、输出额度成本 | 从 P/D 实测得出两个方向的权重，按版本重新标定 | 标定工具与策略配置 |
| [Envoy Gateway 全局限流](https://gateway.envoyproxy.io/docs/tasks/traffic/global-rate-limit/)跨代理共享限额，[自适应并发控制](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter)参考延迟变化 | 多副本统一扣减，按长度档观察 TTFT、TPOT，避免用完整长流时长直接调并发 | 网关插件、外部决策服务 |
| [NVIDIA Dynamo Planner](https://docs.nvidia.com/dynamo/dev/knowledge-base/modular-components/planner/overview)按 TTFT、ITL 和资源情况调整副本，[vLLM 指标](https://docs.vllm.ai/en/latest/usage/metrics/)提供缓存与等待队列信号 | 固定 1P1D 先调准入。后续按 P/D 持续瓶颈评估独立扩容，区分逐 token 间隔和请求平均 TPOT | Router、引擎、编排控制器 |

**客户自建可先交付**租户认证、全局 RPM/TPM、长短队列、静态在途上限、超时与 429、SSE 计时和用量审计。只有网关信号时按保守输入量做预算，输出客户可观测的结果。

**组件集成后再开放**基于实例前缀驻留的命中预测、P/D 预算、KV 块与交接保护。Router 上报路由和实例健康，引擎按实例上报队列年龄、可用块和进展，控制器按租户下发带版本及过期时间的限额。组件侧无法观测真实身份时由网关传递可信匿名租户键。预算服务不可用时用有界本地租约，租约耗尽后退回静态安全配额；所有副本的降级额度之和受全局上限约束。

</details>

<details>
<summary>计费用量 · 缓存写入字段与三种接口映射</summary>

**保留现有统一字段，补齐协议映射与下游校验。** 现场 `gateway.llm_access` 已有 `cache_write_input_tokens`、`cache_write_state` 和 `usage_complete`。第 1 步 347 条有效 Responses 中，335 条写入量为正、12 条明确为零，普通输入 + 读取 + 写入与总输入全部相符；另 3 条断流的写入状态为 absent。无需在这张表重复新增同义列。对未消费写入量的账单、导出或 SDK 增加可空映射，是否单独计价由计费合同决定。现有数据可验证用量，账单扣款仍待端到端对账。

| 接口 | 总输入与读取 | 写入映射及流式取值 |
|---|---|---|
| Chat | `prompt_tokens` 已含读写；读取取 `prompt_tokens_details.cached_tokens` | 取同一 details 下的 `cache_write_tokens`，兼容 `created_cache_tokens`，别名只取一次。启用流式 usage，取最后有效 usage 并检查终态。 |
| Responses | `input_tokens` 已含读写；读取取 `input_tokens_details.cached_tokens` | 从终态事件读取 `response.usage.input_tokens_details.cache_write_tokens`。逐轮数组只核对，禁止加到总量上。 |
| Messages | `input_tokens` 为普通输入，加 `cache_read_input_tokens` 和 `cache_creation_input_tokens` 得总量 | 写入取 `cache_creation_input_tokens`。合并起始和最终事件，按字段保留最后有效累计值；TTL 明细单列。 |

11 月 26 日的跨服务取样中，Updream 与 Kimi 三接口均观测到非零写入，DeepSeek 直连与火山的 Chat / Responses 样本省略写入键。按路由登记能力。缺失留空，显式 0 保留；总输入减读取只能计算未命中量。首轮 P 的输入读写与 D 的输出分别核对，后续轮次按子请求去重。别名冲突、读写之和超总量或断流缺终态时转异常对账。验收覆盖冷写、热读、部分命中、缺失、零、断流和多轮工具调用，逐笔比对引擎、Router、网关与账单。 [字段调研与样例](https://github.com/HuBeiBei625/markdown-assets/blob/master/docs/token-usage/2026-11-26-api-fields.md)

</details>

<details>
<summary>交付路标 · 五个阶段的产物和验收条件</summary>

按验收条件推进。阶段 1–3 先交付客户可自行部署的能力，阶段 4–5 完成组件联动与上线验证。

| 里程碑 | 交付物 | 进入下一阶段的条件 |
|---|---|---|
| 1 · 冻结口径 | 流式筛选与画像、计费映射表、SLA 草案、原始记录到报表的对账用例 | 固定窗口、异常分母与缺失语义可复算，完成目标租户及协议确认 |
| 2 · 生成可控流量 | 新请求生成器、缓存预热与隔离脚本、开环发压器、A–D 计划清单 | 混入非流式与意外重复正文均为 0；分档、命中率和发速通过校准 |
| 3 · 标定容量 | 单租户及混跑边界表、瓶颈证据、静态租户限额、突发与恢复报告 | 关键档三轮通过且有失败上界，保底混跑达标；未闭合场景只承诺已验证下界 |
| 4 · 动态流控 | 影子决策日志、资源预算控制器、缓存与 KV 遥测、对照报告 | 同一需求下比较无业务限流、固定 RPS、静态分预算、动态分预算。动态方案在过载场景提高达标吞吐或缩短恢复，且各租户保底与正常档体验达标 |
| 5 · 灰度与交付 | 租户白名单、监控看板、告警、降级与回滚手册、客户部署说明 | 模拟遥测失效、租户抢占和预算服务故障，验证回滚到静态档。影子验证后按租户逐步启用，出现保底失守或持续异常即回退 |

</details>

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

request_count为本行定义的实际送达cohort请求数；success_count、error_count、pending_count之和必须等于request_count。planned/sent/未送达差异另列planned_count、unsent_count，不能把未承接的开环流量隐藏。统计时点和超时终态遵循第 4 步的计时与分母口径；warmup与drain不混入steady。

output_tokens_per_s必须说明来自引擎窗口增量还是完成cohort摊销；若引擎不能按background/burst拆分，不把全服务吞吐复制到两个群组中。流式计时缺失时保留缺失原因，服务端同名指标另设server_前缀。

#### 03_resource_pressure.csv

run_id、row_id、case_id、repeat_id、window_id、phase、component、node_ip、pod_name、device_id、metric_name、unit、sample_count、mean_value、p95_value、max_value、start_value、end_value、missing_sample_count、source、analysis_cn。

component区分prefill、decode、kv、gateway、load_generator；每个设备独立行，同时可以增加明确标注的角色聚合行。metric_name覆盖AICore利用率、HBM/KV占用、Running、Waiting、Deferred、排队年龄、KV传输错误、CPU/网络等实际可获得指标。不同单位及对象不得混成同一行；Deferred是Waiting子集，不重复相加。

#### 04_customer_experience.csv

run_id、row_id、case_id、repeat_id、window_id、request_group、slo_profile_id、metric_name、band_id、lower_bound、upper_bound、lower_inclusive、upper_inclusive、unit、count、denominator_count、share_pct、denominator_definition、analysis_cn。

TPOT五档使用有效TPOT请求作分母；TTFT>60/120/300秒使用明确定义的可判定请求集合，并独立报告未知计时数。三个超越率是嵌套统计，不能相加。联合SLO达标率以实际送达请求为分母，缺失计时不能算达标。不同分母不可混成一项客户满意度。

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

本轮采用 schema_version=1.2，保留原 00–11 的字段、分母与粒度，新增以下关联列。后续新增字段可提高小版本；改单位、分母、标识或行粒度必须提高主版本并保留旧版说明。

字段 methodology_version 使用方案修订日期或内容哈希。流式工作负载将 stream_mode 固定为 stream。02 表的 capacity_tier 只记录现网对照档 L1–L5，tier_basis 填所选现网窗口编号，tier_reference_rps 为该窗口到达数除以秒数。独立容量搜索轮留空这三列，用 offered_rps 记录测点。traffic_multiplier = offered_rps / tier_reference_rps，与业务满载率分列，容量未标定时业务满载率留空。

每个 case_id 只绑定一个决策策略、流量画像与租户组合。单租户和汇总记录由不同 workload_id 区分，保留 pair_id 关联。

| 表 | 追加列 | 用途 |
|---|---|---|
| 01 | tenant_key、profile_window、seed、prefix_group_count、body_duplicate_count、target_hit_pct、observed_hit_pct、usage_coverage_pct | 验证生成内容、样本权重与缓存校准 |
| 02 | capacity_tier、tier_basis、tier_reference_rps、traffic_multiplier、policy_id、tenant_key、planned_count、unsent_count、gateway_received_count、admitted_count、rejected_429_count、in_quota_count、in_quota_rejected_count、offered_goodput_pct、send_lag_p95_ms | offered_goodput_pct 为达标数 / 计划数 × 100。按请求 ID 关联，分开登记客户端未发送与传输未到达。 |
| 03 | policy_id、budget_dimension、budget_limit、budget_unit、oldest_wait_ms、telemetry_age_ms | 对齐限额调整、瓶颈与监控过期时间 |
| 05 | tenant_key、policy_id、guaranteed_rps、borrowed_rps、quota_profile_id、rollback_trigger | 逐租户列出基准、保底和实际借用量 |
| 09 | write_state、alias_conflict_count、usage_mismatch_count、incomplete_stream_count | 记录用量缺口和协议异常，计费异常不重复增加请求终态数 |

原始决策按 request_id 记录计划、接收、排队、放行、释放和结算，以及版本、预计与实际读写量、拒绝理由。对账用总输入、普通输入、读取、写入和输出各自的值与可用状态；未知留空。

</details>
