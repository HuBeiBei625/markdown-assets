# AudioLLM-4B 训练代码版本与补丁位置

本文对应双机 16 卡的 4K 优化交付版和 16K 长序列性能版。复现这次训练需要三部分配套：任务镜像提供的运行时、原 ASR 工程的源码快照，以及覆盖在快照上的优化文件。两套入口共用 **4 个性能补丁，涉及 4 个代码库、6 个文件**。16K 性能版另外修改了两个 Swift 文件，用于观测与保存策略。

## 1 版本配套

### 1.1 任务镜像与运行时

交付包记录的参考镜像标签为 `quay.io/ascend/ms-swift:v4.4.2-cann9.0.1-torch_npu2.9.0.post4-910b-ubuntu22.04-py3.11`。本次云上节点为 aarch64，Ubuntu 22.04.5、Python 3.11.15、torch 2.9.0、torch_npu 2.9.0.post4，配套 CANN 9.0.1 和 ATB。RoPE 补丁通过 torch_npu 调用已有的 `npu_rotary_mul` 算子。

### 1.2 训练入口实际选用的源码

下表中的 `$ASR4B_HOME` 是原工程目录，云上为 `/sfs-turbo/fubei/asr_4b_ascend`。范围为本次云上复现与交付基线。版本和 Git 提交按两台 A2 节点的源码及交付记录核对。

| 库 / 有效版本 | 基线源码位置 | Git 提交或快照标识 | 在训练中的作用 |
|---|---|---|---|
| ms-swift-speech · `4.5.0.dev0` | `$ASR4B_HOME/deps/ms-swift-speech` | `899855abfe56b9bebabae25cf9a34819b9ef8ac3`，配原工程快照 | Swift 训练入口、音频模型装配、模板及训练循环 |
| mcore-bridge · `1.6.0.dev0` | `$ASR4B_HOME/deps/mcore-bridge/src` | `8b3adb4c658cd8cb87e5e8a2885f8e55dad8950f`，配原工程本地修改 | Qwen 的 Megatron 模型、词表输出头与 LoRA |
| Transformers · 项目定制 `5.9.0-rope` | `$ASR4B_HOME/deps/transformers-5.9.0-rope/src` | 交付快照缺少可确认的 Git 提交；Whisper 目标文件按第 2 节的 SHA-256 核验 | 提供已支持 Whisper RoPE 的音频编码器 |
| MindSpeed · `0.16.0` | `/MindSpeed` | `0bda3e134e1d8185b229d201b030757cdcb3ac36`，分支 `core_r0.16.0` | 昇腾线性层及归一化实现 |
| Megatron-LM / Megatron-Core · 源码 `0.16.0` | `/Megatron-LM` | `3bec9aa97dda898d16ff5a89bac0ed2b6682b172` | 并行训练引擎；本轮四个补丁均落在上面四个库 |
| kaldi-native-fbank · `1.22.3` | `$ASR4B_HOME/deps/kaldi-native-fbank`；手动入口从 `python-libs` 加载已编译包 | 源码记录 `b09e686fe2084732ddd30d1ef80acfc0f13eaf01`；云上使用 CPython 3.11 / aarch64 wheel | 音频特征提取 |

**为什么不能只抄 pip 版本？** 两台节点的默认 Python 发行包元数据显示 ms-swift 4.4.2、mcore-bridge 1.6.1、Transformers 5.12.1、megatron-core 0.16.1。启动器会把第 1.2 节的源码或补丁目录放到 `PYTHONPATH` 前部，因此训练分别使用表中的版本。另一个容易遗漏的差别是工作树：当前 Swift 基线有 `swift/arguments/base_args/template_args.py`、`swift/template/base.py`、`swift/template/register.py` 的本地修改，bridge 基线有 `src/mcore_bridge/config/parser.py` 的本地修改。迁移时应携带原工程快照；Git 提交与补丁目标文件哈希分别标识基线历史和六处改动的输入、输出。

## 2 四个公共补丁打在哪里

发布包为 `asr4b-4k-handoff-20261128.zip`，云上位于 `/sfs-turbo/fubei/handoffs/asr4b-4k-20261128/release/`。ZIP 的 SHA-256 为 `22b09b323035883bba710d4504942bb26c0f1edc6650419af3d3c668529113e3`。以下 `patches/` 指解压后的 `asr4b-4k-handoff/patches/`。目标路径相对第 1.2 节的**基线源码位置**，行号按应用补丁后的交付文件标注。

| 补丁 → 目标库 | 目标文件 | 类、函数及定位行 | 改动与启用条件 |
|---|---|---|---|
| `patches/swift.patch` → ms-swift-speech | `swift/model/models/audio_llm.py` | `_encode_audio_group`，约 292 行 | `WHISPER_SPLIT=1` 时按音频块长度选择两组，分别补齐、编码，再还原次序。 |
| `patches/bridge.patch` → mcore-bridge | `mcore_bridge/model/gpt_model.py` | `GPTModel._postprocess`，约 442、561 行 | 读取 `SUPERVISED_HEAD`。置 1 且满足 causal LM 训练、TP=CP=1、micro=1 等条件时，先按有效标签选行，再做词表投影与交叉熵。 |
| 同一 `bridge.patch` → mcore-bridge | `mcore_bridge/model/modules/transformer_layer.py` | `TransformerLayer._patch_apply_rotary_pos_emb` 内的 `_apply_rotary_pos_emb_bshd`，约 270 行 | Qwen RoPE 在适用 NPU 路径调用融合旋转算子，判断包含非交错旋转且未启用 MLA。 |
| 同一 `bridge.patch` → mcore-bridge | `mcore_bridge/tuners/lora.py` | `LoraParallelLinear.forward`，约 384、443 行 | 一处向 MindSpeed 请求已有 RMSNorm 输出，要求接口受支持、使用 RMSNorm 且该处未启用归一化重计算。另一处将缩放移到无偏置的 B 投影之前，保留分组线性层的原路径。 |
| `patches/hf.patch` → 定制 Transformers | `transformers/models/whisper/modeling_whisper.py` | 新增 `_whisper_fused_rotary`，约 68 行；调用点 `WhisperAttention.forward`，约 375 行 | Whisper 自注意力在 NPU 上分别旋转 Q、K。部分形状同步展平输入及正余弦表，以支持反向计算。 |
| `patches/mindspeed.patch` → MindSpeed | `mindspeed/te/pytorch/module/layernorm_column_parallel_linear.py` | `TELayerNormColumnParallelLinear.forward` 及类上的能力标识，约 260、321 行 | 增加 `supports_return_norm_for_lora` 与 `return_norm_for_lora`。调用方请求时同时返回投影结果和归一化输出，供 bridge 的 LoRA 分支复用。 |

查 **RoPE** 要看两处：Qwen 在 bridge，Whisper 在定制 Transformers。查 **RMSNorm 复用** 也要看两处：MindSpeed 提供结果，bridge 请求并消费它。打完两个仓库的补丁，复用链路才完整。正式训练中，`TASK_QUEUE_ENABLE=2`、手动 GC、序列长度及重计算层数由启动配置控制。

## 3 4K 与 16K 实际加载的目录

手动入口根目录是共享盘上包含 `manual.sh` 的 `asr4b-4k-16k-manual`，下文记作 `$MANUAL`。`manual.sh` 选择对应的 `bin/launch.py` 和 `overlay`（优先导入的源码目录）。每个运行的 `launch0.json`、`launch1.json` 中，`paths` 记录四个源码根目录，`env` 记录开关，`argv` 记录训练参数。

| 入口 | 实际源码位置 | 配置与用途 |
|---|---|---|
| `4k/bin/launch.py` | `4k/overlay` 指向 `/sfs-turbo/fubei/handoffs/asr4b-4k-20261128/qa/overlay` | 优化入口用 4,096，Whisper 梯度检查点关闭，Qwen 重计算关闭。 |
| `16k/bin/launch.py` | `16k/overlay` 指向 `/sfs-turbo/fubei/runs/20261130/pack16k_2x8_5PTfmm/overlay` | 优化入口用 16,384，Whisper 梯度检查点开启，Qwen 使用 `full / block / 24`。 |

每份 overlay 下都有 `swift/`、`bridge/`、`hf/`、`mindspeed/` 四个导入根。例如，4K 实际用的输出头是 `$MANUAL/4k/overlay/bridge/mcore_bridge/model/gpt_model.py`。两套入口中的六个公共性能文件与发布包优化版哈希一致。16K 性能版另有下列 Swift 改动，均以 `$MANUAL/16k/overlay/swift/` 为根：

| 16K 额外文件 | 函数位置 | 运行影响 |
|---|---|---|
| `swift/megatron/trainers/trainer.py` | `MegatronTrainer.forward_step`，约 114 行 | 在模型前向前把实际输入长度写入每个 rank 的 `probe/rank*.lengths`，用于核算装填率与真实吞吐。 |
| `swift/megatron/callbacks/default_flow.py` | `DefaultFlowCallback.on_step_end`，约 31 行 | 性能运行到最后一步时将 `should_save` 设为 False。此版本测得的峰值覆盖训练阶段，末步不导出权重。 |

4K 发布包还支持独立的输入审计。仅在 `--audit` 模式下，启动器选择 `audit-baseline` 或 `audit-optimized` 的 Swift 副本；`bin/prepare.py` 在 `swift/megatron/trainers/utils.py` 的 `get_batch_on_this_pp_rank` 插入 `matched_inputs.record_batch(data)`。普通计时运行走第 2 节的四个公共补丁。

## 4 应用与核验

### 4.1 从原工程快照构建补丁目录

交付包中的 `bin/prepare.py` 会检查每个目标的基线 SHA-256，把目标文件复制到新的 overlay，其他源码通过链接复用；随后在对应组件目录执行 `patch -p1 --fuzz=0`，再核对优化文件的完整 SHA-256。以下示例用于需要重新构建公共补丁的环境，`OVERLAY` 指向一个尚未存在的新目录。现有手动入口可直接做第 4.2 节的只读核验。

```bash
# PKG 指向解压后的 asr4b-4k-handoff，ASR4B_HOME 指向原 ASR 工程
(cd "$PKG" && sha256sum -c SHA256SUMS) &&
python3 "$PKG/bin/prepare.py" --project "$ASR4B_HOME" --mindspeed /MindSpeed --dest "$OVERLAY"
```

### 4.2 只读核验两套已部署入口

在已部署的 A2 容器中运行以下命令即可核验，无需启动训练。脚本直接使用发布包的 `patches/files.json`，每个文件的两个 SHA-256 依次对应基线、优化版。它会用各入口的 `sources.json` 找到基线源码，逐个检查基线和两套优化文件。

```bash
cd /sfs-turbo/*/asr4b-4k-16k-manual || exit 1
export MANUAL="$PWD"
export PKG=/sfs-turbo/fubei/handoffs/asr4b-4k-20261128/qa/asr4b-4k-handoff
python3 - <<'PY'
import hashlib
import json
import os
from pathlib import Path

manifest = json.loads((Path(os.environ["PKG"]) / "patches/files.json").read_text())
for profile in ("4k", "16k"):
    overlay = Path(os.environ["MANUAL"]) / profile / "overlay"
    sources = json.loads((overlay / "sources.json").read_text())
    for component, files in manifest.items():
        for name, (before, after) in files.items():
            for root, expected in [(Path(sources[component]), before), (overlay / component, after)]:
                path = root / name
                if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                    raise SystemExit(f"SHA-256 mismatch: {path}")
            print(f"{profile} OK  {component}/{name}")
PY
```

核验 16K 性能版额外两处时，可运行 `sha256sum "$MANUAL/16k/overlay/swift/swift/megatron/"{trainers/trainer.py,callbacks/default_flow.py}`。本次部署的摘要依次为 `2b84188af7b51b5fc6d432d075d99c179056e4607f65395e437010641ecfa874` 与 `fb0ba06fee947cc47b64aa5d41bc65da6010cbf337132a996ac5191f65f34aa3`。

要核对某一次训练选择了哪组目录和参数，可按手册执行对应运行编号的 `plan` 和 `check`；后者会在该节点检查包解析及融合 RoPE 算子。[双机 4K / 16K 手动训练](./2026-12-02-manual-4k-16k.md) · [模型架构、优化原理与消融实验](./optimizations.md)
