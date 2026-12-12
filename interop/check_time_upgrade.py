"""Compare repeat, upgrade, rollback and stale observations from two isolated time-server environments."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests/fixtures/upgrade"
POLICY = REPO / "pilot/codex_time/policy.json"
WEEKDAYS = ["source.day_of_week", "target.day_of_week"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def execute(command, expected=0):
    result = subprocess.run(command, cwd=REPO, stdin=subprocess.DEVNULL, capture_output=True, timeout=40, check=False)
    require(result.returncode == expected, f"退出码 {result.returncode} 与预期 {expected} 不符")
    return result.stdout


def check_install(python, expected):
    # Preserve the venv interpreter path, which may be a symlink to the same system executable on Linux.
    inspect = """import sys, mcp, mcp_server_time
from pathlib import Path
from importlib.metadata import version
root = Path(sys.prefix).resolve()
if sys.prefix == sys.base_prefix or not all(Path(m.__file__).resolve().is_relative_to(root)
                                             for m in (mcp, mcp_server_time)):
    sys.exit(1)
print(version('mcp-server-time'), version('mcp'))
"""
    installed = execute([python, "-I", "-B", "-c", inspect]).decode().split()
    require(installed == [expected, "1.30.0"], "上游或 SDK 版本不符")
    return installed[0]


def cli(module, *args, expected=0):
    return execute([sys.executable, "-B", "-X", "utf8", "-m", "agent_immunity." + module, *args], expected)


def collect(root, name, python):
    upstream = [python, "-I", "-B", "-m", "mcp_server_time", "--local-timezone", "UTC"]
    catalog, observation = root / (name + "-tools.json"), root / (name + "-calls.json")
    cli("capture", "--output", catalog, "--", *upstream)
    cli("probe", "--record-evidence", "--policy", POLICY, "--calls", FIXTURES / "calls.json",
        "--output", observation, "--", *upstream)
    data = json.loads(observation.read_bytes())
    call, = data["calls"]
    require(call["decision"] == "PASS" and call["is_error"] is False, "转换调用失败")
    evidence = data["evidence"]
    require(evidence["protocol_version"] == "2025-06-18" and data["upstream"]["mcp_sdk"] == "1.30.0",
            "探针的 SDK 或协议版本不符")
    return catalog, observation, evidence


def assertions(root, present):
    spec = json.loads((FIXTURES / "expectations.json").read_bytes())
    spec["expect"].append({"id": "convert-tokyo", "decision": "PASS"})
    if present is not None:
        for path in WEEKDAYS:
            spec["expect"].append({"id": "convert-tokyo", "path": path, "exists": present})
    target = root / f"expect-{present}.json"
    target.write_text(json.dumps(spec), encoding="utf-8")
    return target


def compare(baseline, catalog, observation=None, spec=None, expected=0):
    args = ["--policy", POLICY, "--old-catalog", baseline[0], "--new-catalog", catalog, "--json"]
    if observation is not None:
        args.extend(["--old-observations", baseline[1], "--new-observations", observation,
                     "--require-evidence", "--expect", spec])
    report = json.loads(cli("drill", *args, expected=expected))
    require(report["status"] == {0: "pass", 1: "error", 2: "review"}[expected], "演练状态不符")
    require(report["baseline"]["status"] == report["upgraded"]["status"] == "pass", "目录体检异常")
    changes = report["changes"]
    require([(item["kind"], item.get("path")) for item in changes] ==
            ([("FIELD_ADDED", path) for path in WEEKDAYS] if expected == 2 else []), "变化清单不符")
    result = {"exit_code": expected, "status": report["status"], "changes": [item["path"] for item in changes]}
    if observation is not None:
        checks = report["observations"]
        require(all(checks["evidence"][side]["status"] == "matched" for side in ("old", "new")), "证据不匹配")
        failures = checks["expectation_failures"]
        require(all(item["call"] == "convert-tokyo" and item["expected"] is True and item["actual"] is False
                    for item in failures), "未能确认字段确实缺失")
        failed = [item["path"] for item in failures]
        require(failed == (WEEKDAYS if expected == 1 else []), "断言失败原因不符")
        result.update(evidence="matched", failed_paths=failed)
    return result


def run(root, previous, candidate, report):
    report["installed"] = {"previous": check_install(previous, "2025.8.4"),
                           "candidate": check_install(candidate, "2025.9.25")}
    samples = {}
    for name, python in (("baseline", previous), ("repeat", previous), ("upgrade", candidate), ("rollback", previous)):
        report["stage"] = name
        samples[name] = collect(root, name, python)
    old, repeat, new, back = samples.values()
    report["stage"] = "compare"
    # Compare complete captured catalogs as well as the proxy projection and recognized drift categories.
    raw = old[0].read_bytes()
    require(all(sample[0].read_bytes() == raw for sample in samples.values()), "上游目录快照出现变化")
    report["capture_sha256"] = hashlib.sha256(raw).hexdigest()
    require(all(sample[2] == old[2] for sample in samples.values()), "可见目录、策略或握手信息出现非预期差异")
    report["session"] = {key: old[2][key] for key in ("server_name", "server_version", "agent_immunity",
                                                       "protocol_version", "catalog_sha256")}
    previous_spec, candidate_spec = assertions(root, False), assertions(root, True)
    report["checks"] = {
        "catalog_only": compare(old, new[0]),
        "repeat": compare(old, repeat[0], repeat[1], previous_spec),
        "upgrade": compare(old, new[0], new[1], candidate_spec, expected=2),
        "rollback": compare(old, back[0], back[1], previous_spec),
        # Reuse the independent baseline observation with the candidate catalog; only the assertions change.
        "stale_common": compare(old, new[0], repeat[1], assertions(root, None)),
        "stale_required_fields": compare(old, new[0], repeat[1], candidate_spec, expected=1),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True, help="旧版环境的 Python")
    parser.add_argument("--candidate", type=Path, required=True, help="新版环境的 Python")
    args = parser.parse_args()
    report = {"scope": "TIME_UPGRADE", "status": "failed", "stage": "setup",
              "python": platform.python_version(), "platform": sys.platform, "mcp_sdk": "1.30.0"}
    try:
        with tempfile.TemporaryDirectory(prefix="time-upgrade-") as root:
            run(Path(root), args.previous.absolute(), args.candidate.absolute(), report)
    except Exception as exc:
        # Keep paths, commands and upstream data out of the public failure report.
        report["error"] = type(exc).__name__
        print(json.dumps(report))
        return 1
    del report["stage"]
    report["status"] = "pass"
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
