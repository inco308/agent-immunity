"""Run the upgrade guides' downstream CI examples and check the installed commands' reports and exit codes."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

from scripts.check_installed_guides import blocks, check_output_argument, guide_section


REPO = Path(__file__).resolve().parents[1]


def documented_commands(language="en"):
    filename, heading = {"en": ("upgrade-checklist.md", "## Integrate with CI"),
                         "zh": ("upgrade-checklist_zh.md", "## 接入 CI")}[language]
    section = guide_section(REPO / "docs" / filename, heading)
    blocks = re.findall(r"^  run: \|\n(.*?)^```$", section, re.DOTALL | re.MULTILINE)
    catalog, behavior = [shlex.split(block.replace("\\\n", " ")) for block in blocks]
    return catalog, behavior


def documented_expectations(language):
    filename, heading = {"en": ("upgrade-checklist.md", "#### Check the fields your client reads"),
                         "zh": ("upgrade-checklist_zh.md", "#### 核对客户端实际读取的字段")}[language]
    example, = blocks(guide_section(REPO / "docs" / filename, heading), "json")
    return json.loads(example)


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def check_downstream_ci(drill, work, env, *, language="en"):
    if work.resolve().is_relative_to(REPO):
        raise ValueError("Run the downstream CI examples outside the source repository")
    fixtures = work / "fixtures"
    fixtures.mkdir(parents=True)
    source = REPO / "tests/fixtures/upgrade"
    shutil.copy(source / "policy.json", work / "policy.json")
    for side in ("before", "after"):
        shutil.copy(source / "catalog-2026.11.18.json", fixtures / f"catalog-{side}.json")
        shutil.copy(source / "observations-2026.11.18.json", fixtures / f"obs-{side}.json")
    expect = json.loads((source / "expectations.json").read_bytes())
    write_json(work / "expectations.json", expect)
    catalog, behavior = documented_commands(language)
    env = dict(env, PATH=str(drill.parent) + os.pathsep + env.get("PATH", ""))
    flags = ["--lang", "zh"] if language == "zh" else []
    for args, name in ((catalog, "catalog-report.json"), (behavior, "behavior-report.json")):
        prefix = args[1:3] if args[1:2] == ["--lang"] else []
        if prefix != flags:
            raise ValueError(f"The {language} upgrade example selects the wrong terminal language")
        check_output_argument(args, f"artifacts/{name}")
    catalog = (catalog, work / "artifacts/catalog-report.json")
    behavior = (behavior, work / "artifacts/behavior-report.json")

    def run(example, code, status=None):
        args, output = example
        executable = shutil.which(args[0], path=env["PATH"])
        if not executable or Path(executable).resolve() != drill.resolve():
            raise ValueError("The downstream examples must use agent-immunity-drill from the installed distribution")
        if output.resolve().parent != work.resolve() / "artifacts":
            raise ValueError("The report path resolves outside the downstream artifacts directory")
        output.unlink(missing_ok=True)
        result = subprocess.run([executable, *args[1:]], cwd=work, env=env, capture_output=True,
                                encoding="utf-8", timeout=30, check=False)
        if result.returncode != code:
            raise ValueError(f"Expected exit {code} from the downstream example, got {result.returncode}: {result.stderr}")
        if status is None:
            if output.exists() or result.stdout.strip() or "--new-catalog" not in result.stderr:
                raise ValueError("A missing catalog must produce a diagnostic without a report")
            return
        report = json.loads(output.read_bytes())
        if report["status"] != status or report != json.loads(result.stdout):
            raise ValueError("The saved report disagrees with the exit status or standard output")
        return report

    run(catalog, 0, "pass")
    run(behavior, 0, "pass")
    # Change only the structured date to check the scope of the legacy text ignore rule.
    after = fixtures / "obs-after.json"
    sample = json.loads(after.read_bytes())
    sample["calls"][0]["structured"]["source"]["datetime"] = "2026-11-26T09:00:00+00:00"
    write_json(after, sample)
    review = run(behavior, 2, "review")
    changes = [(item.get("source"), item.get("path")) for item in review["changes"]]
    if changes != [("structured", "source.datetime")]:
        raise ValueError("The report did not identify the changed structured date")
    expect["ignore_structured"] = ["source.datetime"]
    write_json(work / "expectations.json", expect)
    run(behavior, 0, "pass")
    expect["expect"][0]["equals"] = "+8.0h"
    write_json(work / "expectations.json", expect)
    if not run(behavior, 1, "error")["observations"]["expectation_failures"]:
        raise ValueError("The report omitted the failed assertion")
    # Run the guide's field assertions against identical observations. Text stays correct even in the bad pair.
    before = fixtures / "obs-before.json"
    sample = json.loads(before.read_bytes())
    write_json(after, sample)
    write_json(work / "expectations.json", documented_expectations(language))
    run(behavior, 0, "pass")
    structured = sample["calls"][0]["structured"]
    structured["time_difference"] = "+8.0h"
    del structured["later_occurrence"]
    for path in (before, after):
        write_json(path, sample)
    report = run(behavior, 1, "error")
    failed = [(f.get("source"), f.get("path")) for f in report["observations"]["expectation_failures"]]
    if report["changes"] or failed != [("structured", "time_difference"), ("structured", "later_occurrence")]:
        raise ValueError("The guide must catch both incorrect and missing structured fields without version drift")
    (fixtures / "catalog-after.json").unlink()
    run(catalog, 1)
    run(behavior, 1)
    print(f"Installed {language} upgrade guide passed: catalog and behavior reports, structured changes, exits 0/2/1 and missing input.")


def check_live_upgrade(proxy, python, work, env):
    """Use the SDK to collect observations from two trusted fixture servers in the downstream directory."""
    work.mkdir()
    server = Path(shutil.copy(REPO / "tests/fixtures/upgrade/status_server.py", work))
    write_json(work / "policy.json", {"version": 1, "workspace": ".", "tools": {
        "report_status": {"capabilities": ["compute"], "parameters": {}}}})
    write_json(work / "calls.json", {"version": 1, "calls": [
        {"id": "sample", "tool": "report_status", "arguments": {}}]})

    def run(label, count, expected_value, code, status, *, expected_count=None):
        checks = [{"id": "sample", "path": "status", "equals": expected_value}]
        if expected_count is not None:
            checks.extend([{"id": "sample", "source": "structured", "path": "count", "exists": True},
                           {"id": "sample", "source": "structured", "path": "count", "equals": expected_count}])
        write_json(work / "expectations.json", {"version": 1, "expect": checks})
        output = work / label
        actual = subprocess.run([proxy, "upgrade", "--policy", "policy.json", "--calls", "calls.json",
                                 "--expect", "expectations.json", "--output-dir", output, "--json",
                                 "--old", python, "-I", server, "1", "--new", python, "-I", server, count],
                                cwd=work, env=env, capture_output=True, encoding="utf-8", timeout=120, check=False)
        if actual.returncode != code:
            raise ValueError(f"Expected exit {code} for {label}, got {actual.returncode}: {actual.stderr}")
        path = output / "report.json"
        if status is None:
            if path.exists() or actual.stdout.strip() or not actual.stderr.strip():
                raise ValueError("A missing call manifest must produce a diagnostic without a report")
            return
        report = json.loads(path.read_bytes())
        if report["status"] != status or report != json.loads(actual.stdout):
            raise ValueError(f"Unexpected live upgrade report for {label}")
        evidence = report["observations"]["evidence"]
        if any(evidence[side]["status"] != "matched" for side in ("old", "new")):
            raise ValueError(f"Missing upstream call evidence for {label}")
        return report

    run("unchanged", "1", "ready", 0, "pass", expected_count=1)
    review = run("count-changed", "2", "ready", 2, "review")
    if [(item.get("source"), item.get("path")) for item in review["changes"]] != [("structured", "count")]:
        raise ValueError("The installed package did not report the change to the upstream structured count")
    if not run("assertion-failed", "1", "pending", 1, "error")["observations"]["expectation_failures"]:
        raise ValueError("The live upgrade report omitted the failed assertion")
    wrong = run("structured-assertion-failed", "1", "ready", 1, "error", expected_count="1")
    failure, = wrong["observations"]["expectation_failures"]
    if wrong["changes"] or (failure["source"], failure["path"], failure["expected_type"], failure["actual_type"]) != (
            "structured", "count", "string", "number"):
        raise ValueError("The report must distinguish a numeric count from a string")
    (work / "calls.json").unlink()
    run("missing-input", "1", "ready", 1, None)
    print(f"Installed {work.parent.name} live upgrade passed with text and structured assertions, exits 0/2/1 and missing input.")
