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
