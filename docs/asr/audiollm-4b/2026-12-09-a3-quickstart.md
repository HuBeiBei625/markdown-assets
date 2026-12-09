# AudioLLM-4B 在昇腾 A3 上的开箱训练与 A2 对照

2026-12-09 · ASR 4K · 单机 8 卡、16 个 die · CANN 9.1.0 / ms-swift 4.5.3

**A3 上可以沿用 Whisper 前 10 层重计算的交付配置。** 在单机 16 个 die 上，GBS=224 连续训练 240 步，平均 **11.760 秒/步**，按任务书折算的 MFU 为 **42.02%**，全程最低采样显存余量 **7.66 GiB**。GBS=16 同样跑完 240 步，最低余量 **8.21 GiB**。两组均无 OOM，主模型和 LoRA 适配器分别保存成功。

本文记录从 A2 工程迁移到 A3 镜像时做的适配。已有 A3 工程可从[第 2 节](#quickstart)开始复跑，核对验收结果可直接看[第 3 节](#results)。模型结构和各项优化原理见[训练调优文档](./optimizations.md)。

## 1　镜像与工程准备

镜像为 `v4.5.3-cann9.1.0-torch_npu2.10.0.post2-a3-ubuntu22.04-py3.12`。本机识别为 `Ascend910_9382`，每张物理卡有两个可独立寻址的 die，每个 die 有 64 GiB HBM。训练按 **16 个进程**启动，每个进程使用一个 die。

| 项目 | 实际配置 |
|---|---|
| 训练框架 | Python 3.12，PyTorch 2.10.0，torch_npu 2.10.0.post2，CANN 9.1.0 |
| 模型栈 | ms-swift 4.5.3，mcore-bridge 1.6.4，Transformers 5.17.0，PEFT 0.20.0 |
| 语音组件 | 项目专用 Whisper、AudioLLM 模型和模板，kaldi-native-fbank 1.22.3（CPython 3.12 / AArch64） |
| 训练参数 | BF16，LoRA rank 32、alpha 64，语言模型学习率 1e-5，音频编码器学习率 1e-6 |
| 并行与输入 | DP=16，TP=PP=CP=1，micro batch=1，流式 packing，长度上限 4096，数据种子 42 |
| 重计算 | Whisper 编码器第 1–10 层开启，第 11–32 层关闭，Qwen 关闭重计算 |

### 1.1　从 A2 迁移时改了哪些地方

原始工程来自 `asr_4b_ascend.rar`，优化基线来自 A2 的 4K、10 层交付包。标准镜像缺少项目专用的 `audiollm_qwen3` 注册和音频数据处理逻辑。下面的命令依赖已适配的工程目录，训练源码、权重和数据由项目方提供。

| 迁移位置 | 处理方式 | 验证点 |
|---|---|---|
| ms-swift | 从镜像 4.5.3 建立项目内副本，接入模型和模板注册、按 rank 与 worker 分片的流式 packing、逐步计时、主模型与 LoRA 分开保存 | 日志显示 `swift.__version__: 4.5.3`，模型类型为 `audiollm_qwen3` |
| Transformers | 保留镜像 5.17.0，接入项目 Whisper 实现。原工程 5.9.0 对 tokenizers 的版本上限与镜像 0.23.2 冲突 | 能导入 WhisperEncoder，16 个 rank 均打印 `layers=10/32` |
| mcore-bridge 与 MindSpeed | 移植监督位置输出头、融合 RoPE、LoRA 缩放前移、RMSNorm 结果复用。LoRA 补丁按新版的 FP8 上下文重新定位 | 运行日志中核对两路 RoPE 与 LoRA 缩放标记，再逐步比较 loss |
| 权重与音频 | 从同一份清单按种子 1234 构造初始权重，恢复本地音频路径。离线读取模型并关闭远端版本检查 | 核对权重、噪声清单、训练清单和长音频文件摘要 |
| 监控 | 按物理 die 编号解析 `npu-smi info`，同时保留卡号和芯片号的映射 | 每轮采样覆盖 0–15 共 16 个设备，容量均为 65536 MiB |

### 1.2　检查目录和长音频输入

以下路径相对于 A3 项目根目录。`src/a3-overlay` 是基于该镜像准备的项目依赖，`src/a3-handoff` 是配套启动器。换容器或改变挂载路径后，先检查依赖链接与 `sources.json` 指向的源码目录。

```text
src/asr_4b_ascend/        原始训练工程
src/a3-overlay/           swift、bridge、hf、mindspeed 与 sources.json
src/a3-handoff/bin/       launch.py 和逐 die 采样器
src/python312/            AArch64 语音依赖
data/init/assets/         qwen3_4b_s2、adapter_config、whisper_processor
data/long-mix.jsonl       两组训练共用的输入清单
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

## 2　先跑 12 步，再跑两组 240 步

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

重计算层数可以通过 `ASR4B_WHISPER_CHECKPOINT_LAYERS` 在 **0–32** 之间调整。例如 `ASR4B_WHISPER_CHECKPOINT_LAYERS=12 run_a3 224 12` 仅对这次短测启用前 12 层重计算。下文全部正式成绩使用默认 10 层。

<a id="results"></a>

## 3　A3 单机与 A2 双机实测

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

![A2 和 A3 的 20 步滚动 MFU，左侧为 GBS 16，右侧为 GBS 224](https://gitee.com/daaabei/markdown-assets/raw/master/assets/asr/audiollm-4b/2026-12-09-a3/mfu-20steps.png)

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

![A3 全部 16 个 die 在 GBS 16 和 224 下的最低显存余量及 5 GiB 门槛](https://gitee.com/daaabei/markdown-assets/raw/master/assets/asr/audiollm-4b/2026-12-09-a3/hbm-headroom.png)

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

## 4　从输出目录复算

将 `RUN_DIR` 设为上面函数打印的某个 **240 步**运行目录。`launch0.json` 记录实际启动参数，`inputs.json` 记录输入摘要，`node0.log` 包含融合路径和训练日志。以下命令直接使用逐步计时和设备级 HBM 数据。若移植到其他版本，先确认 `train_speed(s/it)` 记录单步间隔；本工程的回调另写 `train/step_times.tsv` 用于交叉核对。

```bash
python3 - "$RUN_DIR" <<'PY'
import csv, json, pathlib, statistics, sys
p = pathlib.Path(sys.argv[1])
cfg = json.loads((p / 'launch0.json').read_text())
assert (p / 'node0.rc').read_text().strip() == '0'
assert cfg['world'] == 16 and cfg['steps'] == 240
assert cfg['env']['ASR4B_WHISPER_CHECKPOINT_LAYERS'] == '10'
with (p / 'train/logging.jsonl').open() as f:
    rows = [r for r in map(json.loads, f) if 'loss' in r]
assert [r['iteration'] for r in rows] == [f'{i}/240' for i in range(1, 241)]
seconds = statistics.mean(r['train_speed(s/it)'] for r in rows[4:])
mfu = 100 * cfg['gbs'] * 4096 * 32.4e9 / (seconds * 16 * 376e12)
print('step_s, MFU_pct, final_loss', seconds, mfu, rows[-1]['loss'])
peak = {}
with (p / 'hbm0.csv').open() as f:
    for r in csv.DictReader(f):
        die = int(r['device'])
        assert int(r['total_MiB']) == 65536
        peak[die] = max(peak.get(die, 0), int(r['used_MiB']) / 1024)
assert set(peak) == set(range(16))
for die in sorted(peak):
    print('die, peak_GiB, free_GiB', die, peak[die], 64 - peak[die])
assert 64 - max(peak.values()) >= 5
PY
```

确认 `node0.rc` 为 0，并检查 `train/checkpoint-240/` 与 `train/checkpoint-240-adapter/` 中的权重文件。复核 loss 时，按 `iteration` 将本轮 `train/logging.jsonl` 与同 GBS 的 A2 基线逐步匹配。
