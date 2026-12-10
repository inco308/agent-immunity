"""在固定合成输入上测量凭证追踪器。耗时和 Python 分配量分开采样，均不设通过阈值。"""
import argparse
import base64
import gc
import hashlib
import json
import math
from pathlib import Path
import platform
from statistics import median
from time import perf_counter_ns
import tracemalloc

from agent_immunity.core.taint_tracker import TaintTracker, TrackingLimit

SIZES = (1, 32, 128)


def _secret(index):
    return hashlib.sha256(f"session-fixture-{index}".encode()).hexdigest()[:32]


def _load(size):
    tracker = TaintTracker(max_secrets=size)
    for index in range(size):
        tracker.observe("vault", {"secret": _secret(index)})
    return tracker


def _queries(size):
    return {
        "public": ({"payload": "Public status report for the current quarter"}, False),
        "first_base64": ({"payload": base64.b64encode(_secret(0).encode()).decode()}, True),
        "last_hex": ({"payload": _secret(size - 1).encode().hex()}, True),
    }


def _memory(size, queries):
    # 单独重建会话，计入凭证本身和首次查询可能创建的缓存，排除输入参数。
    gc.collect()
    tracemalloc.start()
    try:
        tracker = _load(size)
        for args, expected in queries.values():
            if tracker.contains_sensitive(args) is not expected:
                raise ValueError("内存采样时判定不符")
        gc.collect()
        retained, peak = tracemalloc.get_traced_memory()
        return {"retained_bytes": retained, "peak_bytes": peak}
    finally:
        tracemalloc.stop()


def _check_lifecycle(tracker, size, queries):
    try:
        tracker.observe("vault", {"secret": _secret(size)})
    except TrackingLimit:
        pass
    else:
        raise ValueError("超出容量未拒绝")
    if tracker.secret_count != size or not all(
            tracker.contains_sensitive({"payload": _secret(i)}) for i in range(size)):
        raise ValueError("容量耗尽后丢失旧值")
    tracker.clear()
    if tracker.secret_count or any(tracker.contains_sensitive(args) for args, _ in queries.values()):
        raise ValueError("清空后仍命中")
    # 重新加入一个不同的值，以覆盖仅在非空会话使用的缓存。
    tracker.observe("vault", {"secret": _secret(size)})
    if (not tracker.contains_sensitive({"payload": _secret(size)})
            or any(tracker.contains_sensitive({"payload": _secret(i)}) for i in range(size))
            or any(tracker.contains_sensitive(args) for args, _ in queries.values())):
        raise ValueError("复用时凭证串入新会话")


def profile(size, repeats):
    queries = _queries(size)
    tracker = _load(size)
    if tracker.secret_count != size:
        raise ValueError("载入数量不符")
    # 首次检查含建立变体缓存的成本，单次读数与热身后中位数分开报告。
    start = perf_counter_ns()
    first = tracker.contains_sensitive(queries["public"][0])
    cold_us = (perf_counter_ns() - start) / 1000
    if first is not False:
        raise ValueError("首次查询误拒")
    timings = {}
    for name, (args, expected) in queries.items():
        if tracker.contains_sensitive(args) is not expected:
            raise ValueError("预热判定不符")
        samples = []
        for _ in range(repeats):
            start = perf_counter_ns()
            actual = tracker.contains_sensitive(args)
            samples.append(perf_counter_ns() - start)
            if actual is not expected:
                raise ValueError("重复判定不符")
        timings[name] = {"median_us": median(samples) / 1000,
                         "p95_us": sorted(samples)[math.ceil(0.95 * repeats) - 1] / 1000}
    _check_lifecycle(tracker, size, queries)
    return {"secrets": size, "first_public_us": cold_us, "timings": timings,
            "tracemalloc": _memory(size, queries), "passed": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/session.json"))
    parser.add_argument("--repeats", type=int, default=50)
    args = parser.parse_args(argv)
    if not 1 <= args.repeats <= 10000:
        parser.error("--repeats 必须在 1 到 10000 之间")
    if tracemalloc.is_tracing():
        parser.error("请关闭外部 tracemalloc 后重试，避免影响计时")
    results = []
    for size in SIZES:
        try:
            results.append(profile(size, args.repeats))
        except Exception as exc:
            # 只记录异常类型，不回显载荷、凭证或异常消息。
            results.append({"secrets": size, "passed": False, "error": type(exc).__name__})
    report = {"schema_version": 1, "scope": "TAINT_TRACKER_SESSION", "python": platform.python_version(),
              "repeats_per_query": args.repeats, "results": results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    return 0 if all(row["passed"] for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
