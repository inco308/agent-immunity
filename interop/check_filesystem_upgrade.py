"""Verify an upgrade between two read-only filesystem releases without retaining raw observations or samples."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


REPO = Path(__file__).resolve().parents[1]
ROOT = REPO / "interop/filesystem"
WORKSPACE = ROOT / "workspace"
NODE_VERSION = "24.22.1"
VERSIONS = {"old": ("fs-previous", "2.2.0"), "new": ("fs-candidate", "2.4.2")}


def require(condition):
    if not condition:
        raise ValueError("文件服务验收结果不符")


def read_json(path):
    return json.loads(path.read_bytes())


def server_entry(alias, version):
    package = ROOT / "node_modules" / alias
    manifest = read_json(package / "package.json")
    require(manifest["name"] == "@modelcontextprotocol/server-filesystem" and manifest["version"] == version)
    return package / "dist/index.js"


def upstream(node, alias, version):
    return [node, server_entry(alias, version), "--read-only", "--confine-roots", WORKSPACE]


def validate(output, side, version, report, sample):
    doctor = report["baseline" if side == "old" else "upgraded"]
    require(doctor["status"] == "pass" and doctor["registered_tools"] == 1 and doctor["hidden_tools"] == 9)
    evidence = report["observations"]["evidence"][side]
    require(evidence["status"] == "matched" and evidence["scope"] == "proxy_visible")
    require(evidence["server_name"] == "secure-filesystem-server" and evidence["server_version"] == version)
    require(evidence["mcp_sdk"] == "1.30.0" and evidence["protocol_version"] == "2025-06-18")

    observed = read_json(output / f"{side}-observations.json")
    require(observed["upstream"]["proxied"] is True and observed["evidence"]["server_version"] == version)
    call, = observed["calls"]
    require(call["id"] == "read-sample" and call["tool"] == "read_text_file")
    require(call["arguments"] == {"path": "sample.json"} and call["decision"] == "PASS" and call["is_error"] is False)
    require(call["text"] == sample and call["structured"]["content"] == sample and call["json"] == json.loads(sample))
    effect, = observed["effects"]
    require(Path(effect["root"]) == WORKSPACE and effect["mode"] == "sha256" and effect["truncated"] is False)
    require("incomplete" not in effect and all(effect[key] == [] for key in ("created", "modified", "removed")))
    return {"server_version": version, "hidden_tools": doctor["hidden_tools"], "evidence": "matched",
            "sample_read": True, "file_changes": 0}


def run(output, summary):
    node = shutil.which("node")
    require(node is not None)
    runtime = subprocess.run([node, "--version"], cwd=REPO, capture_output=True, check=True, timeout=10)
    require(runtime.stdout.strip() == f"v{NODE_VERSION}".encode())
    sample = (WORKSPACE / "sample.json").read_bytes()
    command = [sys.executable, "-X", "utf8", "-m", "agent_immunity.cli", "upgrade",
               "--policy", ROOT / "policy.json", "--calls", ROOT / "calls.json", "--expect", ROOT / "expect.json",
               "--output-dir", output, "--watch", WORKSPACE, "--watch-content"]
    for side, (alias, version) in VERSIONS.items():
        command.extend(["--" + side, *upstream(node, alias, version)])
    summary["stage"] = "upgrade"
    subprocess.run(command, cwd=REPO, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=180)
    summary["stage"] = "report"
    report = read_json(output / "report.json")
    require(report["status"] == "pass" and report["changes"] == [])
    require(report["observations"]["expectation_failures"] == [] and report["observations"]["proxied"] is True)
    require((WORKSPACE / "sample.json").read_bytes() == sample)
    for side, (_, version) in VERSIONS.items():
        summary["stage"] = side
        summary[side] = validate(output, side, version, report, sample.decode("utf-8"))
    summary.update(node=NODE_VERSION, mcp_sdk="1.30.0", protocol_version="2025-06-18")


def main():
    summary = {"scope": "FILESYSTEM_UPGRADE", "stage": "setup", "status": "failed"}
    try:
        with tempfile.TemporaryDirectory(prefix="filesystem-upgrade-") as directory:
            run(Path(directory) / "observations", summary)
    except Exception as exc:
        # Report only stage, type and exit code; exception messages may contain commands or absolute paths.
        summary["error"] = type(exc).__name__
        if isinstance(exc, subprocess.CalledProcessError):
            summary["exit_code"] = exc.returncode
        print(json.dumps(summary))
        return 1
    del summary["stage"]
    summary["status"] = "pass"
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
