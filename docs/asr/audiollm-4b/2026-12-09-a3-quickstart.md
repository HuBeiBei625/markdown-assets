# AudioLLM-4B 在昇腾 A3 上的开箱训练与 A2 对照

2026-12-09 · ASR 4K / 16K · 单机 8 卡、16 个 die · CANN 9.1.0 / ms-swift 4.5.3

**4K 使用 Whisper 前 10 层重计算。** 在单机 16 个 die 上，GBS=224 连续训练 240 步，平均 **11.760 秒/步**，按任务书折算的 MFU 为 **42.02%**，全程最低采样显存余量 **7.66 GiB**。GBS=16 同样跑完 240 步，最低余量 **8.21 GiB**。两组均无 OOM，主模型和 LoRA 适配器分别保存成功。

**16K 使用 Whisper 全 32 层和 Qwen 前 24 层重计算。** 两组各完成 240 步。GBS=224 平均 **53.625 秒/步**，名义 MFU **52.33%**，最紧张的 die 仍有 **7.35 GiB** 采样余量。

[4K 启动](#quickstart) · [4K 双平台对照](#results) · [16K 启动与实测](#a3-16k) · [复算步时、MFU 和显存](#verify)

模型结构和各项优化原理见[训练调优文档](./optimizations.md)。

## 1　镜像与工程准备

镜像为 `v4.5.3-cann9.1.0-torch_npu2.10.0.post2-a3-ubuntu22.04-py3.12`。本机识别为 `Ascend910_9382`，每张物理卡有两个可独立寻址的 die，每个 die 有 64 GiB HBM。训练按 **16 个进程**启动，每个进程使用一个 die。

| 项目 | 实际配置 |
|---|---|
| 训练框架 | Python 3.12，PyTorch 2.10.0，torch_npu 2.10.0.post2，CANN 9.1.0 |
| 模型栈 | ms-swift 4.5.3，mcore-bridge 1.6.4，Transformers 5.17.0，PEFT 0.20.0 |
| 语音组件 | 项目专用 Whisper、AudioLLM 模型和模板，kaldi-native-fbank 1.22.3（CPython 3.12 / AArch64） |
| 训练参数 | BF16，LoRA rank 32、alpha 64，语言模型学习率 1e-5，音频编码器学习率 1e-6 |
| 并行与输入 | DP=16，TP=PP=CP=1，micro batch=1，流式 packing，数据种子 42，长度上限 4096 或 16384 |
| 重计算 | 4K 使用 Whisper 前 10 层、Qwen 关闭。16K 使用 Whisper 全 32 层、Qwen 前 24 层 |

### 1.1　从 A2 迁移时改了哪些地方

原始工程来自 `asr_4b_ascend.rar`，优化基线来自 A2 的 4K、10 层交付包。标准镜像缺少项目专用的 `audiollm_qwen3` 注册和音频数据处理逻辑。下面的命令依赖已适配的工程目录，训练源码、权重和数据由项目方提供。

| 迁移位置 | 处理方式 | 验证点 |
|---|---|---|
| ms-swift | 从镜像 4.5.3 建立项目内副本，接入模型和模板注册、按 rank 与 worker 分片的流式 packing、逐步计时、主模型与 LoRA 分开保存 | 日志显示 `swift.__version__: 4.5.3`，模型类型为 `audiollm_qwen3` |
| Transformers | 保留镜像 5.17.0，接入项目 Whisper 实现。原工程 5.9.0 对 tokenizers 的版本上限与镜像 0.23.2 冲突 | 能导入 WhisperEncoder，16 个 rank 均打印对应层数（4K 为 `layers=10/32`，16K 为 `layers=32/32`） |
| mcore-bridge 与 MindSpeed | 移植监督位置输出头、融合 RoPE、LoRA 缩放前移、RMSNorm 结果复用。LoRA 补丁按新版的 FP8 上下文重新定位 | 运行日志中核对两路 RoPE 与 LoRA 缩放标记，再逐步比较 loss |
| 权重与音频 | 从同一份清单按种子 1234 构造初始权重，恢复本地音频路径。离线读取模型并关闭远端版本检查 | 核对权重、噪声清单、训练清单和长音频文件摘要 |
| 监控 | 按物理 die 编号解析 `npu-smi info`，同时保留卡号和芯片号的映射 | 每轮采样覆盖 0–15 共 16 个设备，容量均为 65536 MiB |

### 1.2　检查目录和长音频输入

以下路径相对于 A3 项目根目录。`src/a3-overlay` 是基于该镜像准备的项目依赖，`src/a3-handoff` 是配套启动器。换容器或改变挂载路径后，先检查依赖链接与 `sources.json` 指向的源码目录。

```text
src/asr_4b_ascend/        原始训练工程
src/a3-overlay/           swift、bridge、hf、mindspeed 与 sources.json
src/a3-16k/               16K 专用依赖，含逐 rank 的 pack 长度和音频帧数记录
src/a3-handoff/bin/       4K 用 launch.py，16K 用 launch_16k.py
src/python312/            AArch64 语音依赖
data/init/assets/         qwen3_4b_s2、adapter_config、whisper_processor
data/long-mix.jsonl       4K 和 16K 共用的输入清单
data/synthetic-input.tar  本次生成的音频和噪声备份
scripts/                  导入检查、通信检查和启动脚本
runs/                     每次运行单独建目录
```

本次性能验证使用随机初始权重和合成音频。基础清单共 40,000 条，每 512 条追加一次同一条 55.95 秒音频，共追加 78 次，最终 40,078 条。清单中的绝对路径指向 `/workspace/dataset_0000`。若重建容器后该目录缺失，可在项目根目录执行以下检查和恢复命令。

```bash
if [ ! -e /workspace/dataset_0000 ]; then
    tar -xf data/synthetic-input.tar -C /workspace
fi
wc -l data/long-mix.jsonl
sha256sum data/long-mix.jsonl /workspace/dataset_0000/audio/synth/006451.wav
```

| 输入 | 对照用 SHA-256 |
|---|---|
| long-mix.jsonl | `1774bd61ed05a67a4ea3c527d48998236ba4b5558eb4c5bef499afec54c30981` |
| 006451.wav | `dbdf600f121a9a22bc450ca3cd7426e81bf4541750d289ed3871905fddb588f2` |

<a id="quickstart"></a>

## 2　4K 启动：先跑 12 步，再跑两组 240 步

### 2.1　预检

先用 `npu-smi info` 确认 8 张卡均可用。首次在新容器中部署时，可以运行工程中的导入、HCCL 和融合算子检查。本次 16 个 rank 对 1 到 16 求和均得到 136，每个 rank 均完成三组 BF16 融合 RoPE 前向和反向检查。

```bash
bash scripts/probe.sh
mkdir -p diagnostics
export PROBE_DIR=$(mktemp -d "$PWD/diagnostics/runtime16-XXXXXX")
python3 -m torch.distributed.run --standalone --nproc-per-node=16 scripts/check_runtime.py
```

在同一个 Bash 会话中执行以下命令。预检会检查设备数量、依赖实际导入路径、Whisper 补丁摘要和输入路径，成功时打印 `preflight OK`。

```bash
# 在已适配的 A3 项目根目录执行，使用 Bash
export ASR4B_HOME="$PWD/src/asr_4b_ascend" OVERLAY="$PWD/src/a3-overlay"
export MODEL="$PWD/data/init/assets/qwen3_4b_s2"
export ADAPTER="$PWD/data/init/assets/adapter_config"
export WHISPER_MODEL_DIR="$PWD/data/init/assets/whisper_processor"
export DATASET="$PWD/data/long-mix.jsonl"
export NOISE_LIST=/workspace/dataset_0000/noise_local.scp
export KALDI_PYTHON_PATH="$PWD/src/python312"
export HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 WANDB_MODE=disabled
export OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
export NNODES=1 NODE_RANK=0 NPROC_PER_NODE=16 MASTER_PORT=29639
export ASR4B_WHISPER_CHECKPOINT_LAYERS=10
export RUN_DIR="$PWD/runs/check-a3" GBS=224 TRAIN_ITERS=12
python3 src/a3-handoff/bin/launch.py optimized --preflight
```

### 2.2　启动与核验

下面的函数为每次运行创建新目录。12 步先检查训练、反向传播和检查点写出。另开一个终端，在启动器打印的运行目录中用 `tail -f node0.log` 查看进度。若启动器在创建训练日志前退出，先检查 `console.log`。

```bash
run_a3() (
    set -euo pipefail
    export GBS="$1" TRAIN_ITERS="$2"
    mkdir -p runs
    RUN_DIR=$(mktemp -d "$PWD/runs/a3-gbs$1-$2-XXXXXX")
    export RUN_DIR
    echo "运行目录 $RUN_DIR"
    python3 src/a3-handoff/bin/launch.py optimized > "$RUN_DIR/console.log" 2>&1
    test "$(cat "$RUN_DIR/node0.rc")" = 0
    test -s "$RUN_DIR/train/checkpoint-$2/model.safetensors.index.json"
    test -s "$RUN_DIR/train/checkpoint-$2-adapter/adapter_model.safetensors"
)

run_a3 224 12
```

本次 12 步运行的首步 loss 为 **11.93047619**，第 12 步为 **11.90996742**，第 2–12 步平均耗时 **11.538 秒**。相同初始权重和输入下，可用这些值排查明显偏差。核对日志中以下四项，每项应覆盖 16 个训练进程。

```text
[Whisper checkpoint] rank=0 layers=10/32
[fusion-active] whisper rotary_mul
[fusion-active] qwen rotary_mul
[fusion-active] LoRA scaling before B
```

确认短测通过后，顺序执行两组长跑。两次都从同一份初始模型和适配器开始。GBS=16 每个 die 每步处理 1 个 pack，GBS=224 每个 die 累积 14 次。这两组每步处理的数据量相差 14 倍，loss 应在相同 GBS 下跨平台比较。

```bash
run_a3 16 240 && run_a3 224 240
```

重计算层数可以通过 `ASR4B_WHISPER_CHECKPOINT_LAYERS` 在 **0–32** 之间调整。例如 `ASR4B_WHISPER_CHECKPOINT_LAYERS=12 run_a3 224 12` 仅对这次短测启用前 12 层重计算。第 3 节的 4K 成绩使用默认 10 层。

<a id="results"></a>

## 3　4K 在 A3 单机与 A2 双机上的实测

A2 采用 12 月 4 日两台 8 卡 910B3 的 10 层配置复跑数据，A3 采用 12 月 8 日单机 8 卡、16 die 的实测。两侧均有 16 个数据并行进程。硬件、机间通信和软件栈同时变化，表中差值代表整套环境的端到端变化。

### 3.1　平均步时和 MFU

两侧均取第 **5–240 步**，共 236 步，包含第 100、200 步主动 GC。先求逐步耗时的算术平均，再计算 MFU。初始化、前 4 步和最后的检查点导出耗时不计入该窗口。

| GBS | A2 秒/步 | A3 秒/步 | 步时缩短 | A2 名义 MFU | A3 名义 MFU | 提升 |
|---:|---:|---:|---:|---:|---:|---:|
| 16 | 1.2503 | 0.9378 | 24.99% | 28.23% | **37.64%** | 9.41 个百分点 |
| 224 | 16.7214 | 11.7599 | 29.67% | 29.55% | **42.02%** | 12.47 个百分点 |

为与 A2 任务书保持同一基准，两侧统一按满长 4096、32.4 GFLOP/位置和每个计算单元 376 TFLOP/s 折算。这里的 376 是对照基准，A3 设备自身的峰值利用率需要按实际机型另行定标。

```text
名义 MFU (%) = 100 × GBS × 4096 × 32.4e9 / (平均秒数 × 16 × 376e12)
```

![A2 和 A3 的 20 步滚动 MFU，左侧为 GBS 16，右侧为 GBS 224](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/asr/audiollm-4b/2026-12-09-a3/mfu-20steps.png)

用第 5–240 步内的连续 20 步观察波动，GBS=224 的 A3 窗口为 **41.58%–42.78%**。GBS=16 为 **31.27%–40.80%**，两次低谷都靠近主动 GC。短步时对固定开销更敏感，GBS=16 全程平均超过 33%，部分短窗口低于 33%。

### 3.2　逐步 loss 对齐

每组核对 240 次更新，包括预热步。相对误差按 `100 × abs(loss_A3 − loss_A2) / abs(loss_A2)` 计算，阈值为 0.010%。

| GBS | A2 第 240 步 loss | A3 第 240 步 loss | 最大相对误差 | 出现步数 | 通过步数 |
|---:|---:|---:|---:|---:|---:|
| 16 | 11.74087811 | 11.74087620 | 0.000186% | 193 | 240/240 |
| 224 | 11.70199585 | 11.70199966 | 0.000112% | 18 | 240/240 |

两侧的初始模型、LoRA 权重、处理器、噪声列表、长音频清单和指定长音频样本摘要一致。本次比较按文件摘要和逐步 loss 核验，未逐个 microbatch 比较全部输入张量。合成输入适合验证训练链路的数值一致性，语音识别准确率需另用真实验证集评估。

### 3.3　每个 die 是否留够 5 GiB

显存从启动采到训练进程退出，包括模型、适配器写出阶段。每个 die 取 `npu-smi` 采样的最大 HBM 占用，按 `64 GiB − 峰值` 得到最低余量。GBS=224 从第 46 步后又增加了约每秒一次的 DCMI 采样，两路观测到的全机最高值一致。

| GBS | A2 最高占用 | A3 最高占用 | A3 最紧张的 die | A3 最低余量 | 达到 5 GiB |
|---:|---:|---:|---:|---:|---:|
| 16 | 56.25 GiB | 55.79 GiB | 13 | **8.21 GiB** | 16/16 |
| 224 | 56.80 GiB | 56.34 GiB | 3 | **7.66 GiB** | 16/16 |

![A3 全部 16 个 die 在 GBS 16 和 224 下的最低显存余量及 5 GiB 门槛](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/asr/audiollm-4b/2026-12-09-a3/hbm-headroom.png)

下表为各 die 实测占用峰值，单位 GiB。

| Die | GBS=16 | GBS=224 | Die | GBS=16 | GBS=224 |
|---:|---:|---:|---:|---:|---:|
| 0 | 55.47 | 55.79 | 8 | 54.94 | 55.34 |
| 1 | 55.03 | 55.49 | 9 | 54.48 | 55.27 |
| 2 | 55.69 | 55.55 | 10 | 55.08 | 55.78 |
| 3 | 55.10 | **56.34** | 11 | 54.85 | 55.44 |
| 4 | 55.32 | 55.91 | 12 | 55.16 | 55.95 |
| 5 | 54.64 | 55.66 | 13 | **55.79** | 55.47 |
| 6 | 54.99 | 55.82 | 14 | 55.36 | 55.99 |
| 7 | 54.54 | 55.55 | 15 | 54.56 | 55.65 |

GBS=224 的最低余量比 5 GiB 门槛多 **2.66 GiB**。这次验证覆盖单机 16 个 die 和所用长音频分布。周期采样可能错过短时峰值，扩至 224 卡后还要用实际通信拓扑复核每个 rank 的余量。

<a id="a3-16k"></a>

## 4　16K 长音频训练与 A3 实测

本轮沿用第 1 节的镜像、初始模型、LoRA 权重、噪声列表和 40,078 行长音频清单。16K 指一个 pack 中多条样本合计最多 16,384 个位置。下表列出从 4K 切换到 16K 时需要一起调整的参数。

| 项目 | 4K | 16K |
|---|---|---|
| 启动器 | `launch.py` | `launch_16k.py` |
| `OVERLAY` | `src/a3-overlay` | `src/a3-16k` |
| `max_length` / `packing_length` | 4096 / 4096 | 16384 / 16384 |
| Whisper 梯度检查点 | 前 10 层 | 全部 32 层 |
| Qwen 重计算 | 关闭 | `full` + `block`，前 24/36 层整层重算 |
| 每次更新的累积次数 | GBS=16 时 1 次，GBS=224 时 14 次 | 同左，单机 16 路数据并行 |
| 名义计算量 | 32.4 GFLOP/位置 | 46 GFLOP/位置 |

### 4.1　预检和启动

先完成第 1.2 节的输入检查。已部署的 A3 工程包含 `scripts/train16k.sh` 和 `scripts/watch_dcmi_hbm.py`。前者会切换到工程根目录，迁移工程后要同步修改其中的 `cd` 路径。启动前在项目根目录执行下列预检。子 shell 内的设置只对这次检查生效。

```bash
(
    set -eu
    export ASR4B_HOME="$PWD/src/asr_4b_ascend" OVERLAY="$PWD/src/a3-16k"
    export MODEL="$PWD/data/init/assets/qwen3_4b_s2"
    export ADAPTER="$PWD/data/init/assets/adapter_config"
    export WHISPER_MODEL_DIR="$PWD/data/init/assets/whisper_processor"
    export DATASET="$PWD/data/long-mix.jsonl"
    export NOISE_LIST=/workspace/dataset_0000/noise_local.scp
    export KALDI_PYTHON_PATH="$PWD/src/python312"
    export NNODES=1 NODE_RANK=0 NPROC_PER_NODE=16 MASTER_PORT=29639
    export ASR4B_WHISPER_CHECKPOINT_LAYERS=32 QWEN_RECOMPUTE_LAYERS=24
    export RUN_DIR="$PWD/runs/check-16k" GBS=224 TRAIN_ITERS=240
    python3 src/a3-handoff/bin/launch_16k.py optimized --preflight
)
```

出现 `preflight OK` 后，按顺序运行两组。脚本的三个参数依次是运行目录名、GBS 和 Qwen 重计算层数。第三个参数默认 24，脚本将 Whisper 固定为 32 层。每组独立加载初始权重，自动启动两路 HBM 采样，并在第 240 步保存主模型和 LoRA 适配器。

```bash
mkdir -p runs
run_id=$(date +%Y%m%d-%H%M%S)
echo "runs/16k-$run_id-gbs16  runs/16k-$run_id-gbs224"
bash scripts/train16k.sh "16k-$run_id-gbs16" 16 24 &&
    bash scripts/train16k.sh "16k-$run_id-gbs224" 224 24
```

在对应运行目录中查看 `node0.log`，应有 16 个 rank 的 `layers=32/32` 记录。核对 `train/args.json` 中的 `recompute_granularity=full`、`recompute_method=block`、`recompute_num_layers=24`。`probe/rank-*.csv` 每行对应一个实际送入模型的 pack，记录输入长度、至少 45 秒的音频数量和最大有效帧数。

### 4.2　吞吐、loss 与长音频覆盖

两组训练退出码均为 0，均完成主模型与 LoRA 适配器保存。每步 loss 和梯度范数均为有限值。GBS=224 每次更新处理的 pack 数是 GBS=16 的 14 倍，两条 loss 轨迹对应不同的累计数据量。

| 指标 | GBS=16 | GBS=224 |
|---|---:|---:|
| 第 5–240 步平均秒数 | 4.1114 | 53.6252 |
| 名义 MFU | **48.75%** | **52.33%** |
| 第 1 步 → 第 240 步 loss | 11.93045807 → 11.71067333 | 11.93053246 → 11.69531345 |
| 实际处理的 pack 数 | 3,840 | 53,760 |
| 实测 pack 长度 | 16,318–16,384 | 16,318–16,384 |
| ≥45 秒音频出现次数 | 1,368 | 18,287 |
| 含长音频的更新步数 | 132/240 | 239/240 |
| 消费过长音频的 rank | 16/16 | 16/16 |

16K 同样按第 5–240 步的平均耗时计算，保留第 100、200 步的主动 GC。公式中的 46 GFLOP/位置来自任务书的 16K 估算，已包含对长序列注意力计算量的估计。比较 4K 和 16K 时要同时看步时与处理的位置数。

```text
16K 名义 MFU (%) = 100 × GBS × 16384 × 46e9 / (平均秒数 × 16 × 376e12)
```

![A3 16K 两组训练的单步 MFU 和 20 步滚动 MFU，第 100、200 步标出主动 GC](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/asr/audiollm-4b/2026-12-09-a3/16k-mfu-steps.png)

实线从第 24 步开始，首个窗口覆盖第 5–24 步。GBS=16 的 20 步滚动 MFU 为 **46.53%–51.10%**，GBS=224 为 **52.10%–52.48%**。GBS=224 在第 100、200 步也有单步回落，滚动窗口内的波动较小。

此前 A2 的 16K 实验使用标准合成清单，运行 120 步并关闭末步导出。本轮 A3 使用额外混入长音频的清单，并执行 240 步和末步导出。两次实验的输入和窗口不同，因此这里单列 A3 结果。[A2 的 16K 历史记录](./optimizations.md)

### 4.3　显存变化和 5 GiB 余量

两组均无 OOM，**16 个 die 全部保留了至少 5 GiB 的采样余量**。GBS=224 在第 200–220 步的最低余量为 7.40 GiB，全程最低值出现在更晚的第 232–233 步，仍比门槛多 2.35 GiB。

![A3 16K 两组训练逐步 HBM 采样峰值、累计峰值和 59 GiB 占用上限](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/asr/audiollm-4b/2026-12-09-a3/16k-hbm-steps.png)

图中按 `train/step_times.tsv` 的步结束时间分组，取每步内 `hbm0.csv` 和 `dcmi-hbm.csv` 在全部 16 个 die 上观测到的最高占用。GBS=224 的 DCMI 在第 232 步、npu-smi 在第 233 步都采到 die 4 占用 58,009 MiB。第 240 步结束到进程退出的采样另列在下表，覆盖检查点写出。

| 指标 | GBS=16 | GBS=224 |
|---|---:|---:|
| 训练采样峰值 | 56.41 GiB | 56.65 GiB |
| 峰值位置 | die 4，第 230 步 | die 4，第 232–233 步 |
| 第 240 步后至退出的采样峰值 | 52.64 GiB | 56.65 GiB |
| 全程最低采样余量 | **7.59 GiB** | **7.35 GiB** |

各 die 从启动到退出的 HBM 峰值如下，单位 GiB。

| Die | GBS=16 | GBS=224 | Die | GBS=16 | GBS=224 |
|---:|---:|---:|---:|---:|---:|
| 0 | 56.31 | 56.39 | 8 | 55.95 | 56.35 |
| 1 | 56.16 | 56.43 | 9 | 56.16 | 56.28 |
| 2 | 56.27 | 56.40 | 10 | 56.16 | 56.34 |
| 3 | 55.92 | 56.17 | 11 | 56.07 | 56.24 |
| 4 | **56.41** | **56.65** | 12 | 56.19 | 56.41 |
| 5 | 55.81 | 56.00 | 13 | 55.82 | 55.98 |
| 6 | 56.34 | 56.54 | 14 | 56.35 | 56.45 |
| 7 | 56.12 | 56.28 | 15 | 56.20 | 56.26 |

周期采样可能遗漏瞬时峰值。以上余量适用于本轮 A3 单机 16 die 的长音频负载。扩展到 224 卡时，需要在实际通信拓扑下重新核对各 rank 的 HBM 占用。

<a id="verify"></a>

## 5　从 4K 和 16K 输出目录复算

将 `RUN_DIR` 设为某个 **240 步**运行目录，例如在第 4.1 节的同一会话中执行 `RUN_DIR="$PWD/runs/16k-$run_id-gbs224"`。脚本依据 `train/args.json` 选取 4K 或 16K 的计算量，并核对表中的默认重计算配置。`launch0.json` 记录实际启动参数，`inputs.json` 记录输入摘要，`node0.log` 包含融合路径和训练日志。以下命令直接使用逐步计时和设备级 HBM 数据。若移植到其他版本，先确认 `train_speed(s/it)` 记录单步间隔；本工程的回调另写 `train/step_times.tsv` 用于交叉核对。

```bash
python3 - "$RUN_DIR" <<'PY'
import csv, json, pathlib, statistics, sys
p = pathlib.Path(sys.argv[1])
cfg = json.loads((p / 'launch0.json').read_text())
assert (p / 'node0.rc').read_text().strip() == '0'
assert cfg['world'] == 16 and cfg['steps'] == 240
args = json.loads((p / 'train/args.json').read_text())
length = args['packing_length']
assert length == args['max_length'] and length in (4096, 16384)
whisper, flops = {4096: ('10', 32.4e9), 16384: ('32', 46e9)}[length]
assert cfg['env']['ASR4B_WHISPER_CHECKPOINT_LAYERS'] == whisper
assert args['vit_gradient_checkpointing']
if length == 16384:
    assert args['recompute_granularity'] == 'full'
    assert args['recompute_method'] == 'block' and args['recompute_num_layers'] == 24
else:
    assert args['recompute_granularity'] in (None, 'none')
with (p / 'train/logging.jsonl').open() as f:
    rows = [r for r in map(json.loads, f) if 'loss' in r]
assert [r['iteration'] for r in rows] == [f'{i}/240' for i in range(1, 241)]
seconds = statistics.mean(r['train_speed(s/it)'] for r in rows[4:])
mfu = 100 * cfg['gbs'] * length * flops / (seconds * 16 * 376e12)
print('step_s, MFU_pct, final_loss', seconds, mfu, rows[-1]['loss'])
peak = {}
sources = [p / 'hbm0.csv']
if length == 16384 or (p / 'dcmi-hbm.csv').exists():
    sources.append(p / 'dcmi-hbm.csv')
for source in sources:
    seen = set()
    with source.open() as f:
        for r in csv.DictReader(f):
            die = int(r['device'])
            seen.add(die)
            assert int(r['total_MiB']) == 65536
            peak[die] = max(peak.get(die, 0), int(r['used_MiB']) / 1024)
    assert seen == set(range(16))
for die in sorted(peak):
    print('die, peak_GiB, free_GiB', die, peak[die], 64 - peak[die])
print('peak_GiB, min_free_GiB', max(peak.values()), 64 - max(peak.values()))
assert 64 - max(peak.values()) >= 5
PY
```

确认 `node0.rc` 为 0，并检查 `train/checkpoint-240/` 与 `train/checkpoint-240-adapter/` 中的权重文件。跨平台复核 loss 时，应先确认初始权重、输入和 GBS 一致，再按 `iteration` 匹配两侧的 `train/logging.jsonl`。
