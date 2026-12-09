# 原始 profiling 入口

工作目录为解压后的包根。要看同事要求的 **with-memory=true、一个 iteration**，打开 `./profiling-raw/cloud-memory-M100/`。对应训练共 12 步，采集第 10 步。16 个 rank 的 profiler_info 均记录 `profile_memory: true`。例如 rank 0 的原生会话是 `./profiling-raw/cloud-memory-M100/rank00_717012_20261126094422896_ascend_pt/`。里面保留 `FRAMEWORK/`、profiler 配置及 `PROF_*/device_*/data/` 采集分片；host 数据按原会话保留。对应实际命令、参数及节点日志都在 `./runs/cloud-memory-M100/`。

| ./profiling-raw/ 下的运行编号 | 原始格式 | 采集窗口与用途 |
|---|---|---|
| cloud-memory-M100 | torch_npu，16 个 *_ascend_pt | 第 10 步，含显存；单步交接主样本 |
| cloud-msprof-B | aclprof，16 个 rank 目录内的 PROF_* | 第 9–17 步采集窗口，用于计算与通信时间分解 |
| customer-e2_slim | 客户 msprof，16 个原生 PROF_* | 单机 15 步作业的 HCCL slim 采集。索引按 device 编号记录，global rank 无证据 |
| head-gateA、head-gateB | torch_npu，各 16 个会话 | 第 10 步，含显存；比较两个输出层方案 |
| whisper-gateA、whisper-splitOn12、whisper-splitOff12 | torch_npu，各 16 个会话 | 第 10 步，含显存；用于音频分组与编码器重计算对照 |

每份会话的完整相对路径见 `./profiling-raw/INDEX.csv`。在包根校验原始文件：

```bash
sha256sum --quiet -c ./profiling-raw/FILES.sha256
```

用配套版本的 MindStudio Insight 或 torch_npu/CANN 解析器打开相应格式。需要离线解析时，先将选中会话复制到工作目录，解析器产生的数据库和时间线留在该副本中。例如：

```bash
mkdir -p ./work/profile-review
cp -a ./profiling-raw/cloud-memory-M100/rank00_717012_20261126094422896_ascend_pt ./work/profile-review/
```

历史分析图集中在网页，便于与重新解析的结果核对。[第 10 步显存曲线](https://raw.githubusercontent.com/HuBeiBei625/markdown-assets/master/assets/asr/audiollm-4b/2026-11-26-handoff/iteration10-memory.png) · [交接总览](https://github.com/HuBeiBei625/markdown-assets/blob/master/docs/asr/audiollm-4b/2026-11-26-handoff.md)
