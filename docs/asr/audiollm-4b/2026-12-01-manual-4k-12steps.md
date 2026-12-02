# 在两台 A2 上手动跑 AudioLLM-4B 优化版：4K × 12 步

双机手动训练请使用 [4K / 16K 优化版 12 步教程](./2026-12-02-manual-4k-16k.md)，按运行编号选择序列长度和配套重计算参数。

目标是完成 12 次优化器更新，核对两台节点的退出状态，再读出第 2–12 步的平均步时、名义 MFU 和显存采样峰值。使用 2026-11-28 的 4K 优化交付包、随机初始化权重、配套 adapter 和标准合成音频 mini 数据集。

## 1. 在两个终端登录

| 本机终端 | 登录命令 | 节点职责 |
|---|---|---|
| A | `ssh asr-tts-train` | worker-0，创建运行编号并启动 |
| B | `ssh asr-tts-train-worker-1` | worker-1，用同一个编号加入 |

登录后，在**两个终端**分别执行下面的命令。当前环境已预置一个名为 `asr4b-4k-12step` 的共享工作目录。如果系统上有多个同名目录，请将通配符换成自己的目录名。

```bash
cd /sfs-turbo/*/asr4b-4k-12step
pwd
hostname -s
npu-smi info
df -h .
```

确认两边的 `pwd` 相同，主机名分别以 `-worker-0`、`-worker-1` 结尾，每台的 8 张卡均可用。4K 交付版会在末步保存权重，同类运行的 checkpoint 和 adapter 合计约占 10 GiB，请给本次输出留出余量。

## 2. 在终端 A 创建编号，启动主节点

```bash
RUN_ID=$(bash manual.sh new)
echo "$RUN_ID"
bash manual.sh check "$RUN_ID" && bash manual.sh run "$RUN_ID"
```

复制 `echo` 打印的整行编号。预检成功会显示 `preflight OK`。主节点开始等待另一台机器时，保持终端 A 打开，立即切到终端 B。脚本已把主节点的 eth0 地址和该次使用的端口写入两台机器都能读取的运行目录。

## 3. 在终端 B 加入同一次训练

```bash
read -r -p '粘贴终端 A 打印的运行编号，然后按回车：' RUN_ID
bash manual.sh check "$RUN_ID" && bash manual.sh run "$RUN_ID"
```

B 只需粘贴编号，例子形式为 `run-YYYYMMDD-HHMMSS-XXXXXX`。两边都启动后，保持两个终端打开，直至命令返回。每台机器只执行一次 `run`，启动器会在本机创建 8 个训练进程。若只想先看完整参数，可在任一节点执行 `bash manual.sh plan "$RUN_ID"`。

## 4. 查看进度和结果

训练进度写入共享盘。要边跑边看，可另开一个 SSH 终端登录主节点，然后执行：

```bash
cd /sfs-turbo/*/asr4b-4k-12step
read -r -p '本次运行编号：' RUN_ID
tail -n 2 -F "runs/$RUN_ID/train/logging.jsonl"
```

启动阶段日志文件稍后才出现，`tail -F` 会等待。看到 `"iteration": "12/12"` 表示第 12 步已经记录。按 Ctrl-C 只结束这个观察终端里的 `tail`。**等 A、B 的训练命令都返回**，在终端 A 汇总：

```bash
cat "runs/$RUN_ID/node0.rc" "runs/$RUN_ID/node1.rc"
bash manual.sh result "$RUN_ID"
```

两个退出码均为 `0` 表示两台节点均已正常退出。汇总同时写入 `runs/$RUN_ID/summary.json`。重点看以下字段：

| 字段 | 含义 | 同版历史参考 |
|---|---|---:|
| `optimized.seconds_per_step` | 第 2–12 步的平均秒数，排除首步热身 | 14.8587 秒 |
| `optimized.mfu_pct` | 按 32.4 GFLOP/token、376 TFLOP/s/卡估算的名义 MFU | 33.256% |
| `optimized_sampled_node_peaks_GiB` | 两个节点各自观察到的最高单卡显存 | 61.40、61.96 GiB |

`train/logging.jsonl` 中历史首步 loss 为 11.93047905。实际速度会随节点负载和输入读取情况波动。汇总命令对照交付版的 33% 门槛，退出码 `1` 表示指标未达门槛，`2` 表示验证所需证据缺失或配置有误。训练是否完成以两份 `node*.rc` 和 12 条逐步记录为准。

## 本次实际跑什么

| 项目 | 设置 |
|---|---|
| 并行与批量 | 2 台 × 8 卡，DP=16，TP/PP/CP=1，GBS=224，micro=1。每卡累积 14 个 pack 后更新一次，12 步共消费 2,688 个 pack |
| 输入与计算 | streaming packing，长度上限 4,096，BF16，Flash Attention |
| 训练参数 | LLM LoRA rank 32、alpha 64；词嵌入、输出层、Whisper 和音频投影层参与训练 |
| 重计算与 GC | Qwen 重计算关闭，Whisper 梯度检查点关闭；手动 GC 间隔 100 步，本轮只跑 12 步 |
| 4K 优化 | Whisper 按长度分组，仅对监督位置计算输出头；启用融合 RoPE、LoRA 缩放和 RMSNorm 复用，任务队列模式为 2 |

工作目录内，`manual.sh` 是双机入口，`asr4b-4k-handoff/` 保存交付脚本和补丁，`overlay/` 是已校验的优化代码，`python-libs/` 是配套音频依赖，`runs/` 按运行编号保存输出。基础工程和模型资产复用训练环境的共享存储，标准数据和噪声列表位于两台节点各自的 `/workspace/dataset_0000/`。

**常见排查。** 两边长时间等候时，先核对两个终端的编号和主机名，再查看该次目录的 `driver0.log`、`driver1.log` 和 `node0.log`、`node1.log`。出现 OOM 时先检查对应节点的卡占用和输入数据，历史峰值已接近 64 GiB。重跑前确认上一次训练进程已退出，再回到第 2 步创建新编号，以保留之前的日志。
