# vLLM-Ascend Prefill 故障定位｜128 行查询为何收到 7,733 行的偏移

2026-12-14 · DeepSeek V4.1 Flash · Ascend A3 · [完整复现脚本](#完整复现脚本) · [CPU 实测输出](#cpu-实测输出) · [候选修复示例](#候选修复示例)

**定位结果**　3 张卡的异常转储均显示，索引算子只拿到 128 行查询，设备端累计偏移却为 `[0, 7733]`。任务划分已经超出有效查询范围，随后出现设备地址访问异常。最吻合的解释是下一步提前改写了回放使用的主机缓冲区。现场没有记录覆盖发生的精确时序，这一层仍需验证。

| 证据 | 已经验证到哪一步 |
|---|---|
| 现场 | 逐卡核对了查询张量、长度向量、任务元数据、驱动及引擎错误的顺序 |
| CPU 复现 | 控制读写顺序后得到同一错误值 7,733。使用完成等待或独立副本后均为 128 |
| 隔离 A3 | 已提供单卡拷贝用例，尚未执行 |
| 完整推理 | 尚未在隔离环境复现 507015、引擎退出或验证补丁效果 |

## 1. 故障发生在哪一层

本次出错的是 **Prefill 进程内的 decoder bounded replay**。它在模型的后半部分只保留每个符合条件的请求最后 128 个 token 参与计算。这里的 decoder 指模型内部的层，独立部署的 Decode 服务未发生同期重启。

环境为 vLLM-Ascend v0.32.0rc1、CANN 9.2.1、V1 Model Runner、DP4、TP4、eager、异步调度、分块 Prefill、DSpark K=5。每批 token 预算 8,192。启动日志确认第 21–39 层启用了长度为 128 的回放窗口。

**异步调度已开启。** 12 月 14 日 20:36 复核时，两套在用后端的 Prefill 和 Decode 当前容器启动日志均包含 `Disabling NCCL for DP synchronization when using async scheduling.`。这条日志表示启用异步调度后关闭了 DP 同步使用的 NCCL 路径。故障实例重启后的日志也包含这条记录。

| 北京时间 | 事件 |
|---|---|
| 17:43:35 | DP0 调度 1 个新请求，已计算 225,408 个 token，本步调度 8,188 个 |
| 17:43:37 | 3 张卡在约 9 毫秒内报告同一索引内核执行异常。驱动报告无效映射，CANN 报告 SMMU fault 与 `0x800000` |
| 17:43:41 | 异步结果同步时报 `507015`，随后引擎退出 |
| 17:43:42–17:44:07 | 健康检查连接被拒，连续 6 次失败后触发重启 |

最先出现的是设备侧执行错误。引擎退出、探针失败和容器终止均在其后。容器记录为 `OOMKilled=false`。仅从退出码 143 或最后一条 Python 同步栈，无法找到首个异常。

## 2. 三份转储指向同一个长度错误

故障内核为 `VllmAscendQuantLightningIndexerV2`，下文简称 QLI。三个设备的关键字段一致。

| 检查项 | 现场值 | 解释 |
|---|---|---|
| Query | INT8，形状 `[128, 32, 128]`，524,288 字节 | 可用 128 行 |
| 输出索引 | `[128, 1, 512]`，262,144 字节 | 输出容量同样为 128 行 |
| 第 6 个输入 `cu_seqlens_q` | `[0, 7733]` | 单请求的结束偏移超过物理行数 |
| 第 9 个输入 `seqused_k` | 233,596 | 等于本步的结束位置 `225408 + 8188` |
| 第 13 个输入的分核信息 | 最后一核从 M 块 1,853 开始，每块 4 行 | 起点已达第 7,412 行，超过 128 行容量 |

这证明错误长度已进入设备端的分核计算。缺少完整的逐指令访存轨迹，尚不能精确到首条非法访问指令。单纯把故障归为长输入、图片或单卡损坏，均解释不了三卡一致的错误偏移。

## 3. 7,733 从哪里来

对单请求、正在预填充、无 prompt logprobs 的情况，回放结束偏移由原结束位置减去丢弃行数得到。多请求批次使用累计偏移。

| 参数 | 计算 | 结果 |
|---|---|---:|
| 当前片应丢弃 | 8,188 − 128 | 8,060 |
| 当前片正确结束偏移 | 8,188 − 8,060 | **128** |
| 剩余 token | 234,179 − 225,408 − 8,188 | 583 |
| 若下一片一次处理全部剩余 token，应丢弃 | 583 − 128 | 455 |
| 当前片若读取下一片的丢弃量 | 8,188 − 455 | **7,733** |

**455 是推算值。** 现场记录了本片的调度和出错时的设备输入，缺少下一片实际写入 455 的记录。若丢弃量仍是正确的 8,060，要得到 7,733，原结束位置必须为 15,793，超过该单请求的调度预算。因此优先检查丢弃量及其输出偏移的生命周期。

## 4. 源码中的风险点

以下行号以现场版本为准。vLLM-Ascend 提交为 `24487f4f4`，vLLM 提交为 `5df63a720`。其他版本请按函数名核对。

| 文件与位置 | 核对内容 |
|---|---|
| `vllm/v1/worker/gpu_model_runner.py:3606–3618` | `synchronize_input_prep()` 在进入时等待上次事件，退出时记录本次事件 |
| `vllm_ascend/worker/v1/model_runner.py:2406–2633, 3560` | 常规输入准备结束后，前向路径才调用 `_prepare_decoder_replay()` |
| 同文件第 3384、3420 行 | CPU 写入可复用的 `_decoder_replay_dropped_before.np`，随后在回放元数据构建中调用 `copy_to_gpu()` |
| `vllm/v1/utils.py:110–145` | `CpuGpuBuffer.np` 与 CPU 张量共享存储，向设备拷贝时设置 `non_blocking=True` |
| `vllm_ascend/ops/triton/decoder_replay.py:29–54` | `kept_end = end - dropped_before[req + 1]`，随后写入回放偏移、行号、位置及槽位 |
| `vllm_ascend/models/deepseek_v41/indexer.py:285` | 将量化查询和元数据送入索引算子 |

普通输入准备事件记录得比回放拷贝早。下一步只等待该事件，不能保证设备已经读完回放缓冲区。若 CPU 在这段时间内写入下一步的丢弃量，设备就可能把本片结束位置和下一片的丢弃量一起使用。这个推断要求拷贝确实延迟读取原存储，且没有其他同步操作提前阻止复用。

还应排查设备端跨流复用、过期的批次元数据和其他越界写入。若设备读到的丢弃量已确认是 8,060，而回放偏移仍为 7,733，应优先查回放计算及其后的写入。

### Memcache 是否必要

风险代码在 vLLM-Ascend 的回放路径，依赖 vLLM 的异步拷贝工具。外部 KV 缓存命中可以改变计算起点、分片及拷贝时序。当前没有对照数据证明它提高了故障概率，也没有证据指向 Memcache 内部实现。CPU 用例无需 Memcache 即可产生错误数字，只能说明该算术机制不依赖缓存。

## 5. 可运行的复现用例

复制本文末尾的[完整复现脚本](#完整复现脚本)，保存为 `repro.py`，在保存目录执行下列命令。脚本不请求任何服务，也不把错误偏移发送给 gather 或 QLI。

### A. CPU 受控时序，已执行

使用 Python 3.9 或更新版本的标准库。

```bash
python3 repro.py
```

工作线程模拟延迟读取，主线程通过事件控制是否在读取前改写同一缓冲区。第一片长 8,188，下一片分别取 583、3、128、1,024、8,188。每个长度做四组对照。连续运行 30 轮，每轮 20 组，输出均一致。[查看一轮的全部输出](#cpu-实测输出)。

| 模式 | 下一片长 583 时的操作 | 读到的丢弃量 | 结束偏移 |
|---|---|---:|---:|
| baseline | 保持原缓冲区 | 8,060 | 128 |
| reuse | 读取前改写同一缓冲区 | 455 | **7,733** |
| event | 等待读取完成再复用 | 8,060 | 128 |
| snapshot | 从独立快照读取 | 8,060 | 128 |

当下一片也是 8,188 时，两步的丢弃量相同，即使提前改写，结果也仍是 128。这是负对照。该实验指定了读写顺序，不能用命中率估算真实线上发生概率。

### B. 单张隔离 A3 上验证主机到设备拷贝，未执行

使用匹配版本的 vLLM、PyTorch 和 torch_npu，选用仅供测试的空闲设备。示例采用逻辑设备 0。脚本使用真实的 `CpuGpuBuffer`、页锁定内存、NPU 流与事件，不加载模型。每次只计算两个整数的偏移，使用有限次数的矩阵乘法延迟拷贝流。

```bash
python3 repro.py --isolated-npu 0 --trials 10 --delay-ops 32
python3 repro.py --isolated-npu 0 --trials 10 --delay-ops 0
```

- 第一组人为拉长等待时间。第二组去掉矩阵乘法作为时序对照。两组都刻意模拟主机复用，不代表完整服务的自然时序。
- `gate_pending=True` 表示改写后检查时，拷贝流所等的前置事件仍未完成。`False` 不能说明设备已经读完源数据。
- 只有 reuse 在下一片长 583 时读到 455 并产生 7,733，且其他对照组都得到 128，才报告该设备观察到同类拷贝现象。未观察到返回码为 2。环境、数据或对照异常会报错退出。
- 即便出现 7,733，也只验证了这条拷贝路径在受控条件下的行为。确认完整根因还需记录真实 runner 中逐步的源数据和设备结果。

## 6. 候选修复和验收

1. **先做单变量验证。** 在隔离副本仅将回放丢弃量的主机到设备拷贝改为同步，其他配置保持一致。记录每个调度步的 CPU 偏移、CPU 丢弃量、设备实际收到的丢弃量、回放偏移与可用行数。不要记录客户内容。
2. **修复缓冲区复用。** 在实际发起该次拷贝的流上，紧接着记录独立完成事件。下一次 CPU 写该缓冲区之前等待事件，包括下一步不需要裁剪的情况。若采用多缓冲方案，每个槽位独立记录完成事件。仅在设备流之间等待不能阻止 CPU 提前改写。
3. **加入容量保护。** 在回放内核写入行号、位置和槽位之前，检查每个请求满足 `0 <= kept_begin <= kept_end <= capacity`。发现异常应停止该批次并上报。调用 QLI 前再核对累计偏移单调性和总行数。直接截短异常长度可能掩盖输出错误。
4. **做隔离回归。** 覆盖 8,188 → 583、8,188 → 3、等长片、混合批次及不同缓存命中条件。再分别对照异步调度开关、外部 KV 缓存开关，记录实际分片，避免把不同形状下的差异归因于单一配置。验收需同时检查各卡偏移、输出正确性、异常计数、首字延迟及吞吐。

当前修复仍为候选方案。尚未进行 A3 端到端回归，也没有将改动应用到生产服务。

### 候选修复示例

以下是针对 `vllm_ascend/worker/v1/model_runner.py` 的修改示意，展示三个插入位置。它与下面的独立复现脚本分开使用，尚未在 A3 上验证。

```python
# 1. 在 _initialize_decoder_replay 中，创建主机缓冲区后初始化事件引用。
self._decoder_replay_h2d_done = None

# 2. 在 _prepare_decoder_replay 的 real_batch 分支内，
#    在写入共享主机缓冲区之前等待上次拷贝完成。
if self._decoder_replay_h2d_done is not None:
    self._decoder_replay_h2d_done.synchronize()

# 3. 在 _build_decoder_replay_metadata 中，保留原有拷贝调用，
#    在同一条流上紧接着记录完成事件。
self._decoder_replay_dropped_before.copy_to_gpu(num_reqs + 1)
if self._decoder_replay_h2d_done is None:
    self._decoder_replay_h2d_done = torch.npu.Event()
self._decoder_replay_h2d_done.record(torch.npu.current_stream())
```

## 完整复现脚本

将下方整个代码块保存为 `repro.py`。默认执行 CPU 用例。只有显式传入 `--isolated-npu` 才会加载 NPU 相关依赖和执行单卡用例。

```python
"""Bounded replay offset reproducer. Defaults to a CPU-only controlled ordering.

The optional NPU path tests only CpuGpuBuffer H2D on an isolated test device.
No service, model, KV cache, gather or QLI kernel is called.
"""
import argparse
import concurrent.futures
import threading
from collections import Counter

WINDOW = 128
CURRENT = 8188
CURRENT_DROP = CURRENT - WINDOW
MODES = ("baseline", "reuse", "event", "snapshot")


def next_drop(tail):
    return max(0, tail - WINDOW)


def cpu_trial(pool, mode, tail):
    """Delay a worker reading host memory until the chosen interleaving."""
    host = [0, CURRENT_DROP]
    source = host.copy() if mode == "snapshot" else host
    submitted, release = threading.Event(), threading.Event()

    def deferred_read():
        submitted.set()
        if not release.wait(5):
            raise TimeoutError("CPU copy gate timed out")
        return tuple(source)

    copy = pool.submit(deferred_read)
    if not submitted.wait(5):
        release.set()
        raise TimeoutError("CPU reader did not start")
    if mode in ("reuse", "snapshot"):
        host[1] = next_drop(tail)
    release.set()
    device = copy.result(timeout=5)
    if mode == "event":
        # The future completed before reuse. This models an H2D completion event.
        host[1] = next_drop(tail)
    return device[1], CURRENT - device[1]


def cpu_cases(tails):
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        for tail in tails:
            for mode in MODES:
                seen, end = cpu_trial(pool, mode, tail)
                expected = next_drop(tail) if mode == "reuse" else CURRENT_DROP
                if (seen, end) != (expected, CURRENT - expected):
                    raise AssertionError((tail, mode, seen, end, expected))
                print(f"CPU tail={tail:4} mode={mode:8} dropped={seen:4} end={end:4}")
    print("PASS: controlled CPU ordering only")


def npu_cases(index, tails, trials, delay_ops):
    # Import the matching stack only when the user explicitly selects a device.
    import torch
    import torch_npu  # noqa: F401
    from vllm.v1.utils import CpuGpuBuffer

    if not torch.npu.is_available():
        raise RuntimeError("No NPU available")
    torch.npu.set_device(index)
    device = torch.device(f"npu:{index}")
    stream = torch.npu.Stream()
    blocker = torch.npu.Stream()
    buf = CpuGpuBuffer(2, dtype=torch.int32, device=device)
    if not buf.cpu.is_pinned():
        raise RuntimeError("Test requires a pinned source buffer")
    # The output is always two integers. No allocation depends on the suspect value.
    q = torch.tensor([0, CURRENT], device=device, dtype=torch.int32)
    x = torch.ones((2048, 2048), device=device, dtype=torch.float16)
    y = torch.empty_like(x)
    buf.np[:] = (0, CURRENT_DROP)
    buf.copy_to_gpu(2)
    torch.mm(x, x, out=y)
    torch.npu.current_stream().synchronize()
    if buf.gpu.cpu().tolist() != [0, CURRENT_DROP]:
        raise RuntimeError("Initial H2D sanity check failed")

    def trial(mode, tail):
        buf.np[:] = (0, CURRENT_DROP)
        snapshot = None
        if mode == "snapshot":
            snapshot = torch.empty(2, dtype=torch.int32, pin_memory=True)
            snapshot.copy_(buf.cpu)
        # All work here is bounded. Never spin on a device-side flag.
        gate, done = torch.npu.Event(), torch.npu.Event()
        with torch.npu.stream(blocker):
            for _ in range(delay_ops):
                torch.mm(x, x, out=y)
            gate.record(blocker)
        with torch.npu.stream(stream):
            stream.wait_event(gate)
            if mode == "snapshot":
                buf.gpu.copy_(snapshot, non_blocking=True)
            else:
                buf.copy_to_gpu(2)
            done.record(stream)
        if mode == "event":
            done.synchronize()
        if mode != "baseline":
            buf.np[1] = next_drop(tail)
        # A completed gate does not imply the data transfer has also completed.
        pending = not gate.query()
        done.synchronize()
        seen = buf.gpu.cpu().tolist()
        offsets = (q - buf.gpu).cpu().tolist()
        if seen[0] != 0 or offsets != [0, CURRENT - seen[1]]:
            raise RuntimeError(f"Unexpected values: {seen}, {offsets}")
        return seen[1], offsets[1], pending

    hits, inconclusive = 0, False
    for tail in tails:
        for mode in MODES:
            counts = Counter(trial(mode, tail) for _ in range(trials))
            for (seen, end, pending), number in sorted(counts.items()):
                print(f"NPU tail={tail} mode={mode} dropped={seen} end={end} "
                      f"gate_pending={pending} count={number}")
                if mode != "reuse" and (seen, end) != (CURRENT_DROP, WINDOW):
                    raise RuntimeError(f"Control failed: {mode}")
                if mode == "reuse":
                    if seen not in (CURRENT_DROP, next_drop(tail)):
                        raise RuntimeError(f"Unexpected H2D value: {seen}")
                    if tail == 583 and (seen, end) == (455, 7733):
                        hits += number
                    if not pending:
                        inconclusive = True
    if inconclusive:
        print("Some writes occurred with no confirmed gate delay.")
    if not hits:
        print("NOT OBSERVED: no 455 -> 7733 result in the reuse arm")
        return 2
    print(f"OBSERVED: {hits} H2D reuse matches for tail=583. No model was run.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-npu", type=int, metavar="INDEX",
                        help="opt into a single isolated lab device")
    parser.add_argument("--trials", type=int, default=5, help="NPU trials per arm")
    parser.add_argument("--delay-ops", type=int, default=32,
                        help="finite matrix multiplications per NPU trial")
    args = parser.parse_args()
    tails = (583, 3, 128, 1024, 8188)
    if args.isolated_npu is None:
        cpu_cases(tails)
        return 0
    if args.isolated_npu < 0 or not (1 <= args.trials <= 100 and 0 <= args.delay_ops <= 128):
        parser.error("Use INDEX >= 0, 1..100 trials and 0..128 delay operations")
    return npu_cases(args.isolated_npu, tails, args.trials, args.delay_ops)


if __name__ == "__main__":
    raise SystemExit(main())
```

## CPU 实测输出

以下是 `python3 repro.py` 一轮的标准输出。`tail` 为下一片长度，`dropped` 为模拟读取的丢弃量，`end` 为本片计算得到的结束偏移。最后的 PASS 只表示受控 CPU 测试符合预期。

```text
CPU tail= 583 mode=baseline dropped=8060 end= 128
CPU tail= 583 mode=reuse    dropped= 455 end=7733
CPU tail= 583 mode=event    dropped=8060 end= 128
CPU tail= 583 mode=snapshot dropped=8060 end= 128
CPU tail=   3 mode=baseline dropped=8060 end= 128
CPU tail=   3 mode=reuse    dropped=   0 end=8188
CPU tail=   3 mode=event    dropped=8060 end= 128
CPU tail=   3 mode=snapshot dropped=8060 end= 128
CPU tail= 128 mode=baseline dropped=8060 end= 128
CPU tail= 128 mode=reuse    dropped=   0 end=8188
CPU tail= 128 mode=event    dropped=8060 end= 128
CPU tail= 128 mode=snapshot dropped=8060 end= 128
CPU tail=1024 mode=baseline dropped=8060 end= 128
CPU tail=1024 mode=reuse    dropped= 896 end=7292
CPU tail=1024 mode=event    dropped=8060 end= 128
CPU tail=1024 mode=snapshot dropped=8060 end= 128
CPU tail=8188 mode=baseline dropped=8060 end= 128
CPU tail=8188 mode=reuse    dropped=8060 end= 128
CPU tail=8188 mode=event    dropped=8060 end= 128
CPU tail=8188 mode=snapshot dropped=8060 end= 128
PASS: controlled CPU ordering only
```
