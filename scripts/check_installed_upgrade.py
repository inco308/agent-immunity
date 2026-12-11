"""从下游项目运行升级指南中的 CI 示例，核对已安装命令的报告与退出码。"""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess


REPO = Path(__file__).resolve().parents[1]


def documented_commands():
    guide = (REPO / "docs/upgrade-checklist.md").read_text(encoding="utf-8")
    section = guide.split("## 接入 CI\n", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"^  run: \|\n(.*?)^```$", section, re.DOTALL | re.MULTILINE)
    catalog, behavior = [shlex.split(block.replace("\\\n", " ")) for block in blocks]
    return catalog, behavior


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def check_downstream_ci(drill, work, env):
    if work.resolve().is_relative_to(REPO):
        raise ValueError("请在源码仓库外运行下游 CI 示例")
    fixtures = work / "fixtures"
    fixtures.mkdir(parents=True)
    source = REPO / "tests/fixtures/upgrade"
    shutil.copy(source / "policy.json", work / "policy.json")
    for side in ("before", "after"):
        shutil.copy(source / "catalog-2026.11.18.json", fixtures / f"catalog-{side}.json")
        shutil.copy(source / "observations-2026.11.18.json", fixtures / f"obs-{side}.json")
    expect = json.loads((source / "expectations.json").read_bytes())
    write_json(work / "expectations.json", expect)
    catalog, behavior = documented_commands()
    env = dict(env, PATH=str(drill.parent) + os.pathsep + env.get("PATH", ""))

    def run(args, code, status=None):
        executable = shutil.which(args[0], path=env["PATH"])
        if not executable or Path(executable).resolve() != drill.resolve():
            raise ValueError("下游 CI 示例必须从发行环境调用 agent-immunity-drill")
        output = work / args[args.index("--output") + 1]
        output.unlink(missing_ok=True)
        result = subprocess.run([executable, *args[1:]], cwd=work, env=env, capture_output=True,
                                encoding="utf-8", timeout=30, check=False)
        if result.returncode != code:
            raise ValueError(f"下游 CI 示例应退出 {code}，实际 {result.returncode}：{result.stderr}")
        if status is None:
            if output.exists() or result.stdout.strip() or "--new-catalog" not in result.stderr:
                raise ValueError("缺少目录快照时应明确失败且不产生报告")
            return
        report = json.loads(output.read_bytes())
        if report["status"] != status or report != json.loads(result.stdout):
            raise ValueError("下游 CI 的报告与本次退出状态或标准输出不匹配")
        return report

    run(catalog, 0, "pass")
    run(behavior, 0, "pass")
    # 文本、目录和断言保持原样，单独变更结构化日期，以检验旧的文本忽略规则。
    after = fixtures / "obs-after.json"
    sample = json.loads(after.read_bytes())
    sample["calls"][0]["structured"]["source"]["datetime"] = "2026-11-26T09:00:00+00:00"
    write_json(after, sample)
    review = run(behavior, 2, "review")
    changes = [(item.get("source"), item.get("path")) for item in review["changes"]]
    if changes != [("structured", "source.datetime")]:
        raise ValueError("下游 CI 报告未准确定位结构化日期变化")
    expect["ignore_structured"] = ["source.datetime"]
    write_json(work / "expectations.json", expect)
    run(behavior, 0, "pass")
    expect["expect"][0]["equals"] = "+8.0h"
    write_json(work / "expectations.json", expect)
    if not run(behavior, 1, "error")["observations"]["expectation_failures"]:
        raise ValueError("业务断言失败报告缺少失败原因")
    (fixtures / "catalog-after.json").unlink()
    run(catalog, 1)
    run(behavior, 1)
    print("下游目录与业务 CI 示例通过，已核对结构化来源、退出码 0/2/1 及快照缺失。")


def check_live_upgrade(proxy, python, work, env):
    """用 SDK 进程实采两个受信合成上游；所有配置、执行文件和结果均在下游目录。"""
    work.mkdir()
    server = Path(shutil.copy(REPO / "tests/fixtures/upgrade/status_server.py", work))
    write_json(work / "policy.json", {"version": 1, "workspace": ".", "tools": {
        "report_status": {"capabilities": ["compute"], "parameters": {}}}})
    write_json(work / "calls.json", {"version": 1, "calls": [
        {"id": "sample", "tool": "report_status", "arguments": {}}]})

    def run(label, count, expected_value, code, status):
        write_json(work / "expectations.json", {"version": 1, "expect": [
            {"id": "sample", "path": "status", "equals": expected_value}]})
        output = work / label
        actual = subprocess.run([proxy, "upgrade", "--policy", "policy.json", "--calls", "calls.json",
                                 "--expect", "expectations.json", "--output-dir", output, "--json",
                                 "--old", python, "-I", server, "1", "--new", python, "-I", server, count],
                                cwd=work, env=env, capture_output=True, encoding="utf-8", timeout=120, check=False)
        if actual.returncode != code:
            raise ValueError(f"实时验收 {label} 应退出 {code}，实际 {actual.returncode}：{actual.stderr}")
        path = output / "report.json"
        if status is None:
            if path.exists() or actual.stdout.strip() or not actual.stderr.strip():
                raise ValueError("缺少调用清单时应明确失败且不产生报告")
            return
        report = json.loads(path.read_bytes())
        if report["status"] != status or report != json.loads(actual.stdout):
            raise ValueError(f"实时验收 {label} 的报告不符")
        evidence = report["observations"]["evidence"]
        if any(evidence[side]["status"] != "matched" for side in ("old", "new")):
            raise ValueError(f"实时验收 {label} 的上游调用证据缺失")
        return report

    run("unchanged", "1", "ready", 0, "pass")
    review = run("count-changed", "2", "ready", 2, "review")
    if [(item.get("source"), item.get("path")) for item in review["changes"]] != [("structured", "count")]:
        raise ValueError("真实上游的结构化计数变化未准确出现在发行包报告中")
    if not run("assertion-failed", "1", "pending", 1, "error")["observations"]["expectation_failures"]:
        raise ValueError("实时验收未记录失败断言")
    (work / "calls.json").unlink()
    run("missing-input", "1", "ready", 1, None)
    print("已安装 wheel 的实时升级验收通过，四次结果分别为 0、2、1、1。")
