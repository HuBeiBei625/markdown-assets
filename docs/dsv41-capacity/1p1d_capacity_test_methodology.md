# DeepSeek V4.1 Flash · 1P1D 现网流量容量实验

最近更新 2026-11-26 · 实验设计，容量待测

**同样每秒来 5 个请求，均匀到达、集中在一秒内到达、或者正好遇到一批长输出，用户的等待时间可能完全不同。** 本轮在隔离的 1 Prefill + 1 Decode 链路上测三件事：日常流量能承受到多少，一个波峰能积压多少请求，以及波峰结束后多久恢复。最终按流量形态给出容量区间。

![回放链路与观测点](https://gitee.com/daaabei/markdown-assets/raw/master/assets/dsv41-capacity/replay-path.png)

## 1. 用历史记录定节奏，用真实样本定请求成本

| 从哪里取 | 本轮怎样用 |
|---|---|
| 历史网关 access | 用请求开始时间重建到达顺序。以北京时间 11 月 4 日 21:30–22:00 为候选基线：按对应 UTC 窗口、入口、POST 和已知测试标记初筛，归档有 9,131 条，平均 5.07 条/秒，峰值 33 条/秒。执行前完成去重、核对监控和慢请求漏记情况，再冻结回放轨迹。 |
| 128 条代表样本 | 用于日常负载回放，覆盖 Chat 和 Messages，包括 24 条流式、104 条非流式请求。 |
| 16 条长尾样本 | 单独用于长请求挑战。两组的长度覆盖见第 2 节。 |

每个历史到达位置按 **API、流式模式、输入档、输出档** 匹配一个完整样本，保存匹配等级、样本编号和计划发送时刻。这样同一时段的长输入和长输出可以一起出现。缺失 usage 单列；稀少组合需要放宽匹配时，报告各档计划与实际占比及样本复用次数。样本包只提供来源窗口，回放重建的是相似负载。

输入按目标模型的模板和 tokenizer 重算。历史输出长度用于选样，回放保留原生成参数和自然停止，按**实际生成 tokens**复核各档占比。记录缓存命中和未缓存输入量；复用明显偏热时，在低命中条件下复测临界档。

## 2. 历史客户输入分布与回放样本覆盖

### 历史流量：多数请求落在哪，输入量集中在哪

从 10 月 27 日至 11 月 10 日的网关归档中去重、排除已识别压测，得到 568,207 条客户候选请求。其中 542,547 条有正输入计数。下图上半部在同一长度区间比较**请求数占比**和**输入 token 总量占比**，下半部展示流式和非流式请求达到各长度阈值的比例。

![历史客户输入全景：各长度段的请求数与 token 量，以及按流式模式划分的长度曲线](https://gitee.com/daaabei/markdown-assets/raw/master/assets/dsv41-capacity/customer-input-profile.png)

- **日常请求集中在 2K–8K。** 这个区间有 415,718 条，占请求数的 76.6%，占输入 tokens 的 21.2%。超过 128K 的 23,863 条只占 4.4%，却贡献了 55.5% 的输入 tokens。这里统计网关报告的输入量，实际 Prefill 压力还要结合未缓存 tokens、队列和设备指标判断。
- **长上下文主要出现在流式流量里。** 非流式输入 P95 为 7,009 tokens，流式为 365,495 tokens。实验 C 提高长输入占比时，要保留长度与流式模式的关联。
- **长尾一直延伸到 900,523 tokens。** 图中阴影分别覆盖约 200K（180K–220K，3,495 条）和约 500K（450K–550K，1,267 条）。两档含端点，1K = 1,024 tokens。

### 回放样本：目前能覆盖哪些输入与输出

![128 条代表请求和 16 条长尾请求的输入、输出长度分布](https://gitee.com/daaabei/markdown-assets/raw/master/assets/dsv41-capacity/sample-length-distribution.png)

代表集里有 2 条约 200K 输入，长尾集里有 0 条；两组都未覆盖约 500K 输入。补样统一按下表的连续输入区间执行。

| 样本集 | 输入 P50 | 输入 P95 | 输入最大值 | 输出 P50 | 输出 P95 | 输出最大值 |
|---|---:|---:|---:|---:|---:|---:|
| 代表集（128 条） | 6,435 | 134,004 | 269,508 | 396 | 2,828 | 4,402 |
| 长尾挑战集（16 条） | 6,474 | 129,002 | 129,002 | 861 | 4,096 | 4,096 |

以输入 >32K、输出 >1K 为长，代表集里**仅输入长 14 条、仅输出长 17 条、两者都长 7 条、两者都短 90 条**。实验 C 可从这四组选择整条请求改变配比。两组样本的历史输出都未达到 8K；8K 及以上的生成挑战需另备材料，并以实际生成量验收。

统计来自真实请求包 `manifest.json` 中的历史网关 token 数，1K = 1,024。P50/P95 取升序第 ⌈样本数 × 分位数⌉ 条，所以 16 条挑战样本的 P95 恰好等于最大值。实际回放时另记目标模型计算的输入长度和实际生成长度。

### 备样清单：按历史输入和实际输出选请求

**首轮请补 44 条不同正文的真实请求。** 下表合并代表集和长尾集盘点，已按正文哈希确认现有 144 条互不重复。各格写作 **已有 / 待补**。例如，输入 ≤2K、输出 ≤256 的格子为 1 / 2，表示已有 1 条，再找 2 条即可。1K = 1,024 tokens，除首档外均左开右闭。

| 输入长度 | 输出 ≤256 | 输出 256–1K | 输出 1K–4K | 输出 >4K | 已有合计 | 待补合计 |
|---|---:|---:|---:|---:|---:|---:|
| ≤2K | 1 / 2 | 0 / 3 | 0 / 3 | 0 / 1 | 1 | **9** |
| 2K–8K | 16 / 0 | 70 / 0 | 25 / 0 | 0 / 1 | 111 | **1** |
| 8K–32K | 3 / 0 | 0 / 3 | 0 / 3 | 0 / 1 | 3 | **7** |
| 32K–64K | 2 / 1 | 4 / 0 | 2 / 1 | 0 / 1 | 8 | **3** |
| 64K–128K | 5 / 0 | 6 / 0 | 3 / 0 | 0 / 1 | 14 | **1** |
| 128K–256K | 1 / 2 | 3 / 0 | 1 / 2 | 1 / 0 | 6 | **4** |
| 256K–512K | 1 / 2 | 0 / 3 | 0 / 3 | 0 / 1 | 1 | **9** |
| >512K | 0 / 3 | 0 / 3 | 0 / 3 | 0 / 1 | 0 | **10** |
| **合计** | 29 / 10 | 83 / 12 | 31 / 15 | 1 / 7 | **144** | **44** |

这些数用于首轮覆盖测试：每个输入档的前三个输出档分别至少备 3 条，较少见的 >4K 输出先备 1 条，每个输入档至少有 10 条不同正文可选。这样也便于从同一输入档挑选 8 条做并发突发；选择独立冷输入时还须检查前缀差异。归档中 32 个组合都找到过成功且有正输入、输出计数的记录；其中 >512K 输入且 >4K 输出只有 5 条，优先核验有无可取的完整正文。找不到可用正文就标记缺口。日常回放继续使用历史窗口的权重。

**长输出挑战单独选材。** 若同时准备实验 D，可先在输入 ≤8K 的请求里找下列候选。按原方案，历史实际输出落在目标的 95%–100% 才计入对应档；回放时再核验实际生成长度。符合主表 >4K 缺口的同一条只收一次。

| 历史输入 | 目标输出 | 已有达标样本 | 历史可见候选记录 | 建议征集 |
|---|---:|---:|---:|---|
| ≤8K | 8K | 0 | 437 | 3 条不同正文 |
| ≤8K | 16K | 0 | 2 | 最多 2 条，有完整正文再收 |
| ≤8K | 20K | 0 | 4 | 3 条不同正文 |
| ≤8K | 30K | 0 | 0 | 本轮免找；另用标记为合成的工程材料验证 |

**交付方式。** 将脱敏请求放在远端工作空间，沿用现有 JSONL 的 `sample_id / method / path / body` 结构；清单附历史总输入、实际输出 tokens、API、流式标记和正文哈希。按完整请求筛选，保留原生成参数，勿用 `max_tokens` 代替历史实际输出长度。同格优先选不同提示词或会话，兼顾历史中出现过的流式与非流式模式。

## 3. 四组实验，逐步增加变化

先固定版本、路由、缓存初态和超时，确认流量仅进入测试 1P1D。沿用单请求冒烟和闭环并发扫描（1、2、4…64），找出第一个排队区间。以下四组均按计划时钟发请求，上一个请求变慢时，后续仍按时到达。**并发是观测结果**：每一刻实际已发出且尚未终止的请求数。记录计划、实际发送、网关接收和终态，另报客户端迟发或未发数量。

| 组别 | 怎样回放 | 回答什么 |
|---|---|---|
| A · 稳态参照 | 取同一批完整请求，均匀发送，保持总体配比。从候选速率的 80%、90%、100%、110% 逐档细化。 | 在该配比和缓存条件下，最高稳定入流是多少？ |
| B · 到达波动 | 复用 A 的请求、顺序、总数和总时长，只把发送时刻改为历史轨迹。选普通、爬升、骤增后回落三类窗口，分别记录峰均比和波峰持续时间。 | 平均 RPS 相同，单是到达节奏就会让在途量、排队和普通请求 P95 增加多少？ |
| C · 输入输出配比漂移 | 固定 B 的发送时刻。分别提高长输入占比、长输出占比、两者同时提高。以同 API、同流式模式的整条请求替换；单因素轮尽量匹配另一侧长度。占比先取历史繁忙窗口的实测值，缺乏样本时可做标明参数的合成挑战。 | 同一到达曲线下，瓶颈先出现在 Prefill、Decode，还是 KV 交接？ |
| D · 波峰与长请求重合 | 保持整轮请求集合、发送时刻和总时长相同。将同一批长请求分别安排在波峰前、峰内、峰后，与分散出现的对照轮配对。再选最敏感位置，按 1、2、4、8 条逐档额外注入。 | 总工作量相近时，哪个时机对普通请求影响最大？额外突发最多能接住多少条？ |

**如何改变压力。** 历史原速包含旧环境拓扑的影响。先在 1P1D 可承受的低速运行，再提高倍率。对 B–D 使用相同的时间缩放规则，并报告缩放后的平均/峰值 RPS 和波峰时长。需要区分“峰更高”和“持续更久”时，另做固定背景与峰高、只改变峰宽的配对轮。只在临界档做 3 次配对重复，各轮预热、排空，交替执行对照与实验。合成曲线注明峰高、峰宽和间隔。

![持续背景与额外注入的配对实验](https://gitee.com/daaabei/markdown-assets/raw/master/assets/dsv41-capacity/burst-pair.png)

额外注入先取稳态容量 70% 的背景，临界点再测 50% 和 90%。长输入挑战用 256K / 512K，输出上限 256 tokens；长输出挑战用短输入，目标 8K / 16K / 20K / 30K。超出上下文上限的档位记录为不支持。实际输出达到目标的 95% 才算该长度挑战有效。

## 4. 看哪些数，怎样判通过

每轮保留一条对齐时间线，分**峰前、峰中、峰后**读数。到达和在途按秒统计；同时看未缓存输入 tokens/s、实际生成 tokens/s、P/D 队列及最老等待时长、KV 交接错误。普通请求和长请求分别按发送时段追踪到终态，避免慢请求落入下一时段后被漏算。时延分位数用有效样本计算，窗口样本不足时扩大窗口并注明。

| 判定 | 暂定门槛 |
|---|---|
| 稳态容量 | 成功率 ≥99%，队列稳定。流式输入 ≤32K 时首 token P95 ≤10 秒、单 token 耗时 P95 ≤30 ms；更长输入分别 ≤60 秒、≤50 ms。至少 95% 已发流式请求成功且同时达标。非流式按输入、输出分层，使用开测前登记的端到端时限。 |
| 波峰可承受 | 允许峰中短暂积压。普通请求仍满足适用体验门槛；突发配对轮中，其两项流式时延 P95 相对对照各增加 ≤20%，达标吞吐下降 ≤10%。突发请求也须完成目标负载。 |
| 恢复 | 从波峰结束和最后一条额外突发请求终态分别计时。队列回到基线附近，普通请求时延回到对照范围，达标吞吐恢复至对照的 ≥90%。额外突发结束后 5 分钟内进入恢复区间，用连续 3 个有效窗口确认。 |

**何时停。** 稳态档若队列连续增长 2 分钟且完成速率不再提高，停发并排空。波峰轮预设在途、队列年龄和测试时限上限，触线或出现设备故障、持续 KV 异常即停发，登记触发原因。发生器无法按计划送达时，此档标作客户端受限。

**最终给出的答案。** 每种流量形态各报一行：平均/峰值 RPS、峰宽、输入输出配比、实际在途峰值、普通请求 P95、恢复时间、三次均通过的最高档和更高的最低失败档。没有失败档就报告下界。先读 `05_capacity_conclusions.csv` 看持续容量，再读 `07_burst_comparison.csv` 看峰值影响；用场景、倍率、轮次和配对编号关联结果。只有配比、缓存和时限一致时才沿用同一个“满载率”分母。

## 5. 执行与复算

| 何时 | 现场执行口径 |
|---|---|
| 开始前 | 校验样本包内 SHA-256。记录模型、镜像摘要、tokenizer、并行配置、设备映射、调度与 KV 上限、全链路超时、缓存初态、随机种子和路由。确认隔离、时钟同步及发生器连接池余量。默认关闭自动重试，工具描述仅作为模型输入。 |
| 每个常规档位 | 低负载预热约 2–3 分钟，待编译和吞吐稳定。并发粗扫每档至少 5 分钟且至少 100 个终态请求；边界档重复 3 次，每次目标至少 300 个终态请求。常规档 20 分钟仍不足时标记样本不足。 |
| 判定稳态 | 看连续 5 个一分钟桶。测量期终态数与发出数之比至少 98%，同时核对跨窗请求；持续入流与完成速率接近平衡，队列净增不超过 max(2 条，起始队列的 5%)，最长等待时间无持续上升。关键档三次均通过，再在更高失败档之间细化，目标间距 ≤10%。另记连续两档吞吐增幅低于约 5% 且延迟与队列上升的区间，用于判断吞吐平台。 |
| 额外突发 | 每轮只选一个长度和一个条数，记录计划与实际送达跨度。事前登记最大注入数；有失败档后细化整数边界。背景流量持续至恢复观察结束，对照轮覆盖相同时间窗。独立长输入使用不同前缀，核验输入长度误差 ≤1%；正常 EOS 和强制生成长度分组报告。 |
| 判定恢复 | 对比匹配的无突发轮，TTFT P95 不超过对照值加 max(10%，100 ms)，TPOT P95 不超过对照值加 max(10%，2 ms)，其中百分比均以对照值为基准。结合第 4 节达标吞吐及队列门槛，连续 3 个互不重叠的有效 60 秒窗口确认；样本不足时延长。长输出按排队、首 token、生成和恢复预算独立定时，观察结束仍未恢复则报时间下界。 |

**计时与分母。** TTFT 从实际发出计到首个非空生成片段，另记首次正文时间。TPOT 取首末生成片段间隔除以实际输出 tokens 减一，仅统计具有有效流式计时且输出超过 1 token 的请求。非流式记录完整 E2E。流式目标计时覆盖率 ≥99%，同时报告失败、超时、断连、取消和未终态数；HTTP 200 后发生断流也计异常。达标吞吐以每秒成功且满足对应体验门槛的请求数计。按请求重算总体分位数，单独列出各重复结果。

**容量与满载率。** 固定流量配比、缓存、配置和体验标准后，用开环试验中三次均通过的最高到达率作为容量基准。找到更高失败档且发生器按时送达后，业务满载率 = 计划到达率 ÷ 容量基准 × 100%。未标定时只报已验证下界。非流式完成时限未冻结时，只报告分层 E2E 和工程稳定容量。历史 4P4D 观测只用作流量参考。

**数据与交付。** 每轮材料保存在本方案同目录的 `runs/<run_id>/`，留存样本清单及哈希、冻结的计划、突发配置、请求级时间戳与终态、资源时序和 `report_csv/`。请求正文只在远端受控目录使用，报告仅含测试标识、长度和统计量。给结果附场景、倍率、峰值 RPS、峰宽、配比和缓存命中，便于按本次四组实验复算。

<details>
<summary>执行人员附录：CSV 表结构、字段和校验规则（点击展开）</summary>

| 文件 | 用途 | 一行代表什么 |
| --- | --- | --- |
| 00_run_info.csv | 实验环境、版本、配置和运行说明 | 一轮实验 run_id |
| 01_workload_profile.csv | 样本规模、输入输出分布及回放权重 | 一个工作负载中的一个输入/输出分层 |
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

上下界的开闭约定必须写入字段字典；同一workload的分层应互斥且权重总和为100%。来源权重不可靠时不伪造source_weight_pct，注明估计方式；实际回放权重必须可复算。

#### 02_capacity_steps.csv

run_id、row_id、case_id、repeat_id、workload_id、config_id、slo_profile_id、request_group、phase、window_id、window_start_at、window_end_at、window_kind、load_mode、concurrency_target、inflight_mean、inflight_p95、inflight_peak、offered_rps、sent_rps、success_rps、input_p50_tokens、input_p95_tokens、output_p50_tokens、output_p95_tokens、output_tokens_per_s、output_tps_source、request_count、success_count、error_count、pending_count、ttft_valid_count、tpot_valid_count、ttft_p50_ms、ttft_p95_ms、ttft_p99_ms、tpot_p50_ms_per_token、tpot_p95_ms_per_token、tpot_p99_ms_per_token、e2e_p50_ms、e2e_p95_ms、e2e_p99_ms、success_rate_pct、slo_goodput_rps、slo_pass_rate_pct、load_reference_id、business_load_pct、concurrency_boundary_pct、queue_stable、result_status、reason_code、analysis_cn。

request_count为本行定义的实际送达cohort请求数；success_count、error_count、pending_count之和必须等于request_count。planned/sent/未送达差异另列planned_count、unsent_count，不能把未承接的开环流量隐藏。统计时点和超时终态遵循第 5 节的计时与分母口径；warmup与drain不混入steady。

output_tokens_per_s必须说明来自引擎窗口增量还是完成cohort摊销；若引擎不能按background/burst拆分，不把全服务吞吐复制到两个群组中。非流式客户端TTFT/TPOT留空，服务端同名指标另设server_前缀。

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

此规范冻结为schema_version=1.0。后续新增字段可提高小版本；改单位、分母、标识或行粒度必须提高主版本并保留旧版说明。

字段 methodology_version 使用方案修订日期或内容哈希。

</details>
