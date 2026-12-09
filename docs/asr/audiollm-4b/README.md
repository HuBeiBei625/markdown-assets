# audiollm-4B 昇腾训练性能实验

[A3 单机 16 die 开箱训练与 A2 双机 240 步对照](./2026-12-09-a3-quickstart.md)

[训练调优原理与实测：4K 算子优化、16K 重计算和 MFU](./optimizations.md)

[代码库版本、补丁落点与已部署源码核验](./code-versions-and-patches.md)

双机手动训练请使用 [4K / 16K 优化版 12 步教程](./2026-12-02-manual-4k-16k.md)，按运行编号选择序列长度和配套重计算参数。

一次参数更新需要多长时间？要比较两次训练，先看每张卡处理了多少数据，再看计算和通信花了多久。本项目用 Whisper 音频编码器、音频对齐层和 Qwen3-4B 复现语音识别训练链路。生产目标为 224 卡，本次云上实验有 16 卡。[双机冒烟报告与逐步数据](https://github.com/HuBeiBei625/markdown-assets/blob/master/docs/asr/audiollm-4b/2026-11-23-smoke.md)

## 一条语音如何变成一次更新

以录音“明天下午三点开会”为例，Whisper 编码器把音频特征转换为一串表示，对齐层将其映射到 Qwen 的输入空间。训练时，模型利用音频和已有文本预测下一个文本 token，用预测与参考文本之间的误差计算 loss。反向传播求出梯度，优化器据此更新参数。

语言模型投影层使用 LoRA（rank 32，alpha 64），即训练附加的小矩阵。词嵌入、输出层、音频编码器和对齐层也参与更新。框架记录的总参数约 50.95 亿，可训练参数约 10.73 亿。名称中的 4B 指语言模型骨干。

## 如何比较步时

样本的平均文本与音频相关 token 长度指标（`length_qwen3`）为 93.5。训练开启 packing，把多条短样本装入一条上限 4096 token 的序列。用平均长度粗算，每条满长序列约容纳 44 条原始样本，实际值取决于长度分布和装包结果。

| 配置 | DP rank 数 | 每个 microbatch 的 packed 序列数 | 每 rank 累积次数 | 每次更新的全局序列数 |
|---|---:|---:|---:|---:|
| 生产 224 卡 | 224 | 1 | 1 | 224 |
| 历史单机 16 卡冒烟 | 16 | 1 | 14 | 224 |
| 云上双机各 8 卡冒烟 | 16 | 1 | 14 | 224 |

两个冒烟配置均使用 TP=PP=CP=EP=1、DP=16、每 rank 四个数据加载 worker。数据由 `DP rank × 4 + worker ID` 分为 64 份。每机进程数从 16 变成 8 后，分片规则保持一致，梯度同步涉及跨机链路。日志未记录每一步的样本 ID。

## 生产目标和 MFU

MFU 估计模型计算量占集群理论峰值算力的比例。任务书按满长折算全局 token 吞吐，即 GBS × 序列长度 ÷ 每步秒数，再乘以每 token 训练 FLOPs，除以全部 NPU 的理论 BF16 峰值。

| 目标 | 任务书口径 | 对应生产步时 |
|---|---|---|
| 4K 提速 | 224 卡、32.4 GFLOPs/token、峰值约 84.2 PFLOPS，MFU 从约 18%–19% 提高至 30% | 1.9355 秒降至约 1.18 秒 |
| 16K 长序列 | 长度 16384，在单卡 64 GiB 约束下完成训练并达到 30% MFU。任务书估算约 46 GFLOPs/token | 约 6.7 秒，取决于实际计算量 |

4K 生产配置可简写为 `MFU ≈ 0.353 / 每步秒数`。16 卡采用相应的 16 卡峰值。若沿用任务书的单卡 376 TFLOPS 和满长假设，按第 2–12 步平均步时折算，历史单机 12 步冒烟约 29.5%，11 月 23 日云上 12 步冒烟约 19.9%。16 卡数值属于短跑估算，224 卡生产验收需要对应规模的实测。

![224 卡生产训练的 loss 与步时](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/asr/audiollm-4b/historical/prod_train_s2_2_curves.png)

迁移包归档的生产曲线覆盖至第 181,040 步。上图为 loss，下图为步时；滚动均值窗口为 2,000 步。该作业使用 224 卡，每卡每步处理一个 packed microbatch。

## 历史 e_bundle 的实际配置

历史基线与 e_bundle 均启用 `expandable_segments:True`。e_bundle 设置了 `TASK_QUEUE_ENABLE=2`，脚本虽打印 `recompute=none(core_attn)`，却在该分支省略了训练参数。归档参数与运行时配置均显示 `selective/core_attn`，两组实际都开启选择性重计算。历史单机 240 步的归一化中位耗时由 1.3131 降至 1.2717 秒/packed 序列/rank，缩短 3.2%，显存由 38.71 变为 38.72 GiB。这个历史收益无法归因于关闭重计算。[历史启动日志与运行配置摘录](https://github.com/HuBeiBei625/markdown-assets/blob/master/assets/asr/audiollm-4b/2026-11-25/historical-evidence.txt)

![单机 16 卡基线和 e_bundle 的 240 步耗时与 loss](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/asr/audiollm-4b/historical/bundle-240.png)

上图将每步耗时除以每 rank 的 14 个 packed 序列，下图给出同一窗口的 loss。浅线为逐步值，实线为最近 15 步的滚动中位数；3.2% 的收益按两组各自全部 240 个原始步时的中位数计算。[240 步对照数据](https://github.com/HuBeiBei625/markdown-assets/blob/master/assets/asr/audiollm-4b/historical/bundle-240.csv)

## 云上 e_bundle 与客户生产基线

11 月 25 日的三组双机 16 卡实验使用相同输入，每组 32 步，取第 5–32 步均值。基线为 25.510 s/it（估算 MFU 19.37%）。仅启用任务队列模式 2 后为 20.812 s/it（23.74%）。保留该队列设置并显式关闭重计算后为 **19.891 s/it（24.84%）**，比基线缩短 22.03%，比仅改队列再缩短 4.43%。

客户 224 卡生产基线为 **1.9355 s/it（估算 MFU 18.24%）**。相同 GBS 224 下，云上每卡每步累积 14 条 packed 序列，客户每卡处理 1 条。按任务书的满长 4K、32.4 GFLOPs/token 和每卡 376 TFLOPS 统一折算，云上完整组合高约 6.6 个百分点。32.4 的估值含选择性重计算，且两种规模的通信和负载不同，224 卡上的优化收益仍需实测。[完整实验、MFU 算式与历史配置核验](https://github.com/HuBeiBei625/markdown-assets/blob/master/docs/asr/audiollm-4b/2026-11-23-smoke.md) · [三组共 96 条逐步记录（CSV）](https://github.com/HuBeiBei625/markdown-assets/blob/master/assets/asr/audiollm-4b/2026-11-25/per-step.csv)

## 迁移前后的数值对照

迁移包保留了两组各 12 步的历史实验。每张图从上到下依次给出 loss、梯度范数和逐步 loss 相对误差。

**实验 A · 真实权重和 mini 数据。** 在原环境比较迁移前后的代码路径。两次首步 loss 均为 0.07994656，后续最大 loss 相对误差约为 0.107%。

![实验 A：迁移前后使用真实权重的逐步对照](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/asr/audiollm-4b/historical/align_exp_A_curves.png)

**实验 B · 固定种子的随机权重和合成音频。** 在同一历史环境重复运行相同配置，最大 loss 相对误差约为 0.000112%。云上双机相对历史单机的误差另见[双机冒烟报告](https://github.com/HuBeiBei625/markdown-assets/blob/master/docs/asr/audiollm-4b/2026-11-23-smoke.md)。

![实验 B：历史环境中相同合成输入的重复运行](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/asr/audiollm-4b/historical/align_exp_B_curves.png)

## 云上复测：固定随机种子还需记录生成顺序

2026-11-24 在相同 ARM 双机上固定主模型和数据，只更换初始 adapter。默认按“主模型 → adapter”连续生成时，复测仍有 8/12 步超出客户的 loss 相对误差阈值；在新进程中以同一 seed 单独生成 adapter 后，超阈值步数降到 0/12。脚本只在启动时设种子，因此两种调用从随机数序列的不同位置取值。首步 loss 距精确匹配仍差 0.00000095。复现时应同时保存生成命令和初始权重指纹。[复测数据、误差图与踩坑记录](https://github.com/HuBeiBei625/markdown-assets/blob/master/docs/asr/audiollm-4b/2026-11-23-smoke.md)
