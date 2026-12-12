"""Profile the credential tracker on fixed synthetic inputs. Timing and Python allocations are sampled separately without pass thresholds."""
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
import zlib

from agent_immunity.core.policy import canonical
from agent_immunity.core.taint_tracker import (
    MAX_CACHED_VARIANT_BYTES, MAX_DECODE_BYTES, TaintTracker, TrackingLimit, UnverifiedPayload,
)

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
    # Build a separate session to measure credentials and first-query caches, excluding the input arguments.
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
    if not _rejects(TrackingLimit, tracker.observe, "vault", {"secret": _secret(size)}):
        raise ValueError("超出容量未按预期拒绝")
    if tracker.secret_count != size or not all(
            tracker.contains_sensitive({"payload": _secret(i)}) for i in range(size)):
        raise ValueError("容量耗尽后丢失旧值")
    tracker.clear()
    if tracker.secret_count or any(tracker.contains_sensitive(args) for args, _ in queries.values()):
        raise ValueError("清空后仍命中")
    # Add a different value to exercise caches used only in a nonempty session.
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
    # The first query includes cache construction. Report it separately from the warmed median.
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


# Vary one dimension at a time so a scan does not combine maximum credential count and payload size.
PAYLOAD_BYTES = 262144
SECRET_BYTES = 4096
MAX_COUNT = 4096
CACHE_COUNT = 48


def _rejects(expected, operation, *args):
    try:
        operation(*args)
    except TrackingLimit as exc:
        return type(exc) is expected
    return False


def _payload():
    tracker = _load(1)
    # Measure the canonical JSON byte count and check recognition after percent decoding.
    width = PAYLOAD_BYTES - len(canonical({"payload": ""}).encode())
    encoded = "".join(f"%{byte:02X}" for byte in _secret(0).encode())
    pad = width - len(encoded)
    checks = {"public": tracker.contains_sensitive({"payload": "~" * width}) is False}
    for name, offset in (("head", 0), ("middle", pad // 2), ("tail", pad)):
        text = "~" * offset + encoded + "~" * (pad - offset)
        checks[name] = tracker.contains_sensitive({"payload": text}) is True
    checks["oversize"] = _rejects(TrackingLimit, tracker.contains_sensitive, {"payload": "~" * (width + 1)})
    return checks


def _long_secret(index):
    return hashlib.shake_256(_secret(index).encode()).hexdigest(SECRET_BYTES // 2)


def _length():
    tracker = TaintTracker()
    value = _long_secret(0)
    tracker.observe("vault", {"secret": value})
    return {
        "oversize": _rejects(TrackingLimit, tracker.observe, "vault", {"secret": value + "x"}),
        "original": tracker.contains_sensitive({"payload": value.encode().hex()}) is True,
        "public": tracker.contains_sensitive({"payload": value[:-1] + "x"}) is False,
    }


def _count():
    tracker = _load(MAX_COUNT)
    # Check entries at both ends and a public control without scanning every credential individually.
    checks = {"overflow": _rejects(TrackingLimit, tracker.observe, "vault", {"secret": _secret(MAX_COUNT)}),
              "retained": tracker.secret_count == MAX_COUNT}
    for name, (args, expected) in _queries(MAX_COUNT).items():
        checks[name] = tracker.contains_sensitive(args) is expected
    return checks


def _cache():
    tracker = TaintTracker()
    for i in range(CACHE_COUNT - 1):
        tracker.observe("vault", {"secret": _long_secret(i)})
    public = tracker.contains_sensitive({"payload": "Public status"}) is False
    # Fill the cache before adding a new value of the same length so set iteration order cannot affect the check.
    last = _long_secret(CACHE_COUNT - 1)
    tracker.observe("vault", {"secret": last})
    hit = tracker.contains_sensitive({"payload": base64.b64encode(last.encode()).decode()})
    return {
        "public": public, "uncached_hit": hit is True,
        "fallback_used": last not in tracker._variant_cache and tracker.secret_count == CACHE_COUNT,
        "bounded": 0 < tracker._cached_bytes <= MAX_CACHED_VARIANT_BYTES,
    }


def _compressed():
    tracker = _load(1)
    raw = b"x" * (MAX_DECODE_BYTES + 1)
    args = {"payload": base64.b64encode(zlib.compress(raw)).decode()}
    return {"unverified": _rejects(UnverifiedPayload, tracker.contains_sensitive, args)}


STRESS_CASES = {"payload": _payload, "length": _length, "count": _count, "cache": _cache, "compressed": _compressed}


def _stress(name, run):
    # Time input construction, loading and decisions together. Repeat separately to measure peak Python allocation.
    row = {"case": name, "passed": False}
    try:
        start = perf_counter_ns()
        checks = run()
        row["elapsed_us"] = (perf_counter_ns() - start) / 1000
        if not checks or any(type(value) is not bool for value in checks.values()):
            raise ValueError("压力检查结果无效")
        row["checks"] = checks
        gc.collect()
        tracemalloc.start()
        try:
            repeated = run()
            row["peak_bytes"] = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        row["repeat_consistent"] = checks == repeated and all(type(v) is bool for v in repeated.values())
        row["passed"] = bool(checks) and row["repeat_consistent"] and all(v is True for v in checks.values())
    except Exception as exc:
        row["error"] = type(exc).__name__
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/session.json"))
    parser.add_argument("--repeats", type=int, default=50)
    parser.add_argument("--stress", action="store_true", help="额外按独立维度检查容量和载荷边界，每组运行两次")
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
            # Record only the exception type to avoid exposing payloads, credentials or exception text.
            results.append({"secrets": size, "passed": False, "error": type(exc).__name__})
    report = {"schema_version": 1, "scope": "TAINT_TRACKER_SESSION", "python": platform.python_version(),
              "repeats_per_query": args.repeats, "results": results}
    if args.stress:
        report["stress"] = {
            "limits": {"payload_bytes": PAYLOAD_BYTES, "secret_bytes": SECRET_BYTES, "max_count": MAX_COUNT,
                       "cache_count": CACHE_COUNT, "cache_budget_bytes": MAX_CACHED_VARIANT_BYTES,
                       "decode_bytes": MAX_DECODE_BYTES},
            "results": [_stress(name, run) for name, run in STRESS_CASES.items()],
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    rows = results + (report["stress"]["results"] if args.stress else [])
    return 0 if all(row["passed"] for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
