"""Check one time-server release from an isolated venv with the official SDK, without host registration.

Run from the repository root. Use a fresh environment per release, substituting candidate for previous as needed.
python -m pip install --only-binary=:all: --require-hashes -r pilot/codex_time/previous.lock
python -I interop/check_time_compat.py
"""
import argparse
import asyncio
from datetime import datetime, timedelta
from importlib.metadata import version
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


REPO = Path(__file__).resolve().parents[1]
PILOT = REPO / "pilot/codex_time"
UPSTREAM = ["-I", "-B", "-m", "mcp_server_time", "--local-timezone", "UTC"]
INPUT = {"source_timezone": "UTC", "time": "09:00", "target_timezone": "Asia/Tokyo"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_clock(result, weekday):
    require(not result.isError and len(result.content) == 1, "转换结果异常")
    clock = json.loads(result.content[0].text)
    points = {}
    for key, zone, hour, offset in (("source", "UTC", 9, 0), ("target", "Asia/Tokyo", 18, 9)):
        entry = clock[key]
        point = datetime.fromisoformat(entry["datetime"])
        require(entry["timezone"] == zone and (point.hour, point.minute, point.second, point.microsecond) == (hour, 0, 0, 0)
                and point.utcoffset() == timedelta(hours=offset), "时区或时间不符")
        points[key] = point
        require(("day_of_week" in entry) == weekday and (not weekday or entry["day_of_week"]), "星期字段不符")
    require(points["source"] == points["target"], "源时间和目标时间不是同一时刻")
    require(clock["time_difference"] == "+9.0h", "时差不符")
    return {"source": points["source"].isoformat(), "target": points["target"].isoformat(), "weekday_field": weekday}


async def denied(session, name, arguments, expected):
    reply = await session.call_tool(name, arguments)
    marker = (reply.meta or {}).get("agent_immunity", {})
    require(reply.isError and marker.get("decision") == "DENY" and marker.get("code") == expected,
            f"未收到预期拒绝 {expected}")
    return marker["code"]


async def observe(root, mode, weekday):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    args = UPSTREAM
    if mode != "direct":
        args = ["-B", "-m", "agent_immunity.cli", "--policy", str(root / f"{mode}.json"),
                "--timeout", "15", "--", sys.executable, *UPSTREAM]
    server = StdioServerParameters(command=sys.executable, args=args, cwd=root,
                                   env={"PYTHONPATH": str(REPO), "PYTHONUTF8": "1"})
    async with stdio_client(server) as streams, ClientSession(*streams) as session:
        protocol = (await session.initialize()).protocolVersion
        if mode != "direct":
            require(protocol == "2025-06-18", "代理协商的协议版本不符")
        page = await session.list_tools()
        names = sorted(tool.name for tool in page.tools)
        require(not page.nextCursor, "工具目录出现未预期的分页")
        evidence = {"protocol": protocol, "tools": names}
        if mode == "direct":
            require(names == ["convert_time", "get_current_time"], "原始目录不符")
            catalog = {"tools": [tool.model_dump(exclude_none=True) for tool in page.tools]}
            (root / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
            return evidence
        require(names == ["convert_time"], "代理暴露的工具不符")
        evidence.update(check_clock(await session.call_tool("convert_time", INPUT), weekday))
        if mode == "pilot":
            evidence["repeat"] = await denied(session, "convert_time", INPUT, "TRANSITION_DENIED")
        evidence["hidden"] = await denied(session, "get_current_time", {"timezone": "UTC"}, "UNKNOWN_TOOL")
        return evidence


def cli(module, *args, answers=""):
    # Run against the source checkout with policy, catalog and upstream workspace in a separate temporary directory.
    return subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", f"agent_immunity.{module}", *args],
                          cwd=REPO, input=answers.encode(), capture_output=True, check=True, timeout=30).stdout


def run(root, report):
    require(sys.prefix != sys.base_prefix, "请使用独立虚拟环境")
    report.update(sdk=version("mcp"), server=version("mcp-server-time"))
    require(report["sdk"] == "1.30.0" and report["server"] in {"2025.8.4", "2025.9.25"}, "依赖版本未锁定")
    weekday = report["server"] == "2025.9.25"
    (root / "workspace").mkdir()
    shutil.copyfile(PILOT / "policy.json", root / "pilot.json")
    catalog = root / "catalog.json"
    for mode in ("direct", "generated", "pilot"):
        report["stage"] = mode
        if mode != "direct":
            policy = root / f"{mode}.json"
            if mode == "generated":
                cli("cli", "init", "--interactive", "--catalog", catalog, "--tool", "convert_time",
                    "--output", policy, answers="workspace\ncompute\nYES\n")
            verdict = json.loads(cli("doctor", "--policy", policy, "--catalog", catalog, "--json"))
            require(verdict["status"] == "pass" and verdict["registered_tools"] == verdict["hidden_tools"] == 1,
                    "目录体检不符")
        report[mode] = asyncio.run(asyncio.wait_for(observe(root, mode, weekday), timeout=45))
        if mode != "direct":
            report[mode]["doctor"] = verdict["status"]


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    report = {"scope": "TIME_STDIO", "status": "failed", "stage": "setup"}
    try:
        with tempfile.TemporaryDirectory(prefix="time-compat-") as directory:
            run(Path(directory), report)
    except Exception as exc:
        # Retain the stage and exception type instead of potentially sensitive subprocess details.
        report["error"] = type(exc).__name__
        print(json.dumps(report))
        return 1
    del report["stage"]
    report["status"] = "pass"
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
