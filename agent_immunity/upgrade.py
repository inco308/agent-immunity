"""Run the same call list on two trusted upstream versions and report upgrade drift.

Place --old COMMAND [ARGS] --new COMMAND [ARGS] after all options. Each upstream
starts once directly for catalog capture and once through the proxy for business
calls. Use isolated test data and absolute command paths. Each upstream runs from
its policy workspace. To pass options with the same names as upgrade options, use
--old -- COMMAND [ARGS] or --new -- COMMAND [ARGS]."""
import argparse
import json
import math
from pathlib import Path
import sys

from . import Policy, PolicyError, capture, doctor, drill, probe
from ._cli_language import CLIParser, cli_command, msg
from .evidence import policy_digest
from .expectations import _json_equal, _relative_effect_path


_HELP_ZH = """在两个受信上游上运行同一组调用，采集证据并生成升级演练报告。

把 --old 旧命令及参数 --new 新命令及参数 放在所有选项之后。
每版直连启动一次采集目录，再经代理启动一次执行业务调用。请使用隔离的测试数据。
代理与直连上游均从相应策略的 workspace 启动，建议使用绝对路径。
上游需要同名参数时，用 --old -- 命令 参数 或 --new -- 命令 参数 显式转交。
"""


class UpgradeError(ValueError):
    """The check cannot continue; partial outputs cannot be reused."""


class _Parser(CLIParser):
    # A usage error cannot have the same exit code as a completed review.
    def _report_error(self, message):
        raise UpgradeError(message)


def _parse(argv):
    parser = _Parser(prog="agent-immunity upgrade", description=msg(__doc__, _HELP_ZH),
                     formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("--policy", type=Path, required=True, help=msg(
        "Baseline policy, also used for the new version by default",
        "旧策略，默认也用于新版"))
    parser.add_argument("--candidate-policy", type=Path, help=msg("Candidate policy for the new version", "新版使用的候选策略"))
    parser.add_argument("--calls", type=Path, required=True, help=msg(
        "Call list to execute on each upstream",
        "两版均将实际执行的调用清单"))
    parser.add_argument("--expect", type=Path, help=msg(
        "Candidate assertions on text or structured fields and paths to ignore when comparing results",
        "新版文本或结构化字段断言及比较时忽略的路径"))
    parser.add_argument("--output-dir", type=Path, required=True, help=msg(
        "New directory for raw observations and report.json; must not already exist",
        "必须是全新目录，含原始观测和 report.json"))
    parser.add_argument("--watch", type=Path, action="append", default=[], help=msg(
        "Watch this directory (repeatable)",
        "监控目录，可重复"))
    parser.add_argument("--watch-content", action="store_true", help=msg(
        "Also compare file contents in watched directories",
        "额外比较监控目录中的文件内容"))
    parser.add_argument("--timeout", type=float, default=30, help=msg(
        "Timeout in seconds for catalog capture, handshake and each call (maximum 300)",
        "目录采集、握手和每次调用的时限，最多 300 秒"))
    parser.add_argument("--json", action="store_true", help=msg(
        "Print the full JSON report to standard output",
        "标准输出显示完整 JSON 报告"))
    start = argv.index("--old") if "--old" in argv else len(argv)
    args = parser.parse_args(argv[:start])
    if argv.count("--old") != 1 or argv.count("--new") != 1 or argv.index("--new") <= start:
        parser.error(msg(
            "Specify --old OLD_COMMAND then --new NEW_COMMAND exactly once at the end",
            "最后必须依次指定一次 --old 旧命令 --new 新命令"))
    split = argv.index("--new")
    commands = [argv[start + 1:split], argv[split + 1:]]
    reserved = {"--" + key.replace("_", "-") for key in vars(args)} | {"--help", "-h"}
    for cmd in commands:
        if cmd[:1] == ["--"]:
            cmd.pop(0)
        elif any(part.partition("=")[0] in reserved for part in cmd):
            parser.error(msg(
                "Put upgrade options before --old. Pass conflicting upstream options with --old -- or --new --.",
                "验收选项必须放在 --old 之前，上游同名参数请用 --old -- 或 --new -- 显式转交"))
        if not cmd or not cmd[0].strip() or cmd[0].startswith("-") or any("\x00" in part for part in cmd):
            parser.error(msg("Supply a valid command for each upstream", "两个上游都必须提供有效命令"))
    if not math.isfinite(args.timeout) or not 0 < args.timeout <= 300:
        parser.error(msg("--timeout must be greater than 0 and at most 300 seconds", "--timeout 必须大于 0 且不超过 300 秒"))
    return args, commands


def _load_policy(path, option):
    try:
        return Policy.load(path)
    except PolicyError as exc:
        if isinstance(exc.__cause__, OSError):
            raise UpgradeError(doctor.input_file_hint(option, path, exc.__cause__)) from None
        raise UpgradeError(msg(f"Invalid {option}: {exc}", f"{option} 无效：{exc}")) from None


def _run(args, commands):
    calls = probe.load_calls(args.calls)
    spec = drill.load_expectations(args.expect) if args.expect else None
    if spec:
        ids = {call["id"] for call in calls}
        if any(item["id"] not in ids for item in spec["expect"]):
            raise UpgradeError(msg("An assertion refers to an ID not present in the call list", "断言引用了调用清单中不存在的 ID"))
        for path in spec["forbid_effects"]:
            _relative_effect_path(path)
    if not args.watch and (args.watch_content or (spec and spec["forbid_effects"])):
        raise UpgradeError(msg(
            "Content comparisons and forbidden-path assertions require --watch",
            "内容比较或禁止路径断言需要 --watch"))
    out = args.output_dir.absolute()
    watch = []
    for root in args.watch:
        if not root.is_dir() or probe._is_link(root.lstat()) or out.resolve().is_relative_to(root.resolve()):
            raise UpgradeError(msg(
                "Watch roots must be existing directories and cannot be links. Put the output directory outside the watched roots.",
                "监控根必须是已有的非链接目录，且输出目录必须位于监控范围外"))
        watch.extend(["--watch", str(root.absolute())])
    if args.watch_content:
        watch.append("--watch-content")

    paths = [args.policy.absolute(), (args.candidate_policy or args.policy).absolute()]
    options = ["--policy", "--candidate-policy" if args.candidate_policy else "--policy"]
    original = _load_policy(paths[0], options[0])
    policies = [original, _load_policy(paths[1], options[1]) if args.candidate_policy else original]
    try:
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
    except FileExistsError:
        raise UpgradeError(msg("--output-dir already exists. Choose a new directory.", "--output-dir 已存在，请指定全新目录")) from None
    catalogs = [out / f"{side}-catalog.json" for side in ("old", "new")]
    observations = [out / f"{side}-observations.json" for side in ("old", "new")]
    timeout = ["--timeout", str(args.timeout)]
    for i, side in enumerate((msg("Old version", "旧版"), msg("New version", "新版"))):
        if capture.main(["--output", str(catalogs[i]), "--cwd", str(policies[i].workspace),
                         *timeout, "--", *commands[i]]) != 0:
            raise UpgradeError(msg(
                f"{side}: catalog capture failed. No business calls were made.",
                f"{side}目录采集失败，未执行业务调用"))

    # Check both catalogs before dispatching a call to an incompatible upstream.
    report = drill.run(args.policy, *catalogs, candidate_policy=args.candidate_policy)
    if report["status"] == "error":
        print(msg("Catalog check failed. No business calls were made.", "目录体检未通过，未执行业务调用"), file=sys.stderr)
        return report
    for i, side in enumerate((msg("Old version", "旧版"), msg("New version", "新版"))):
        if (policy_digest(_load_policy(paths[i], options[i])) != policy_digest(policies[i])
                or not _json_equal(probe.load_calls(args.calls), calls)):
            raise UpgradeError(msg(
                f"{side}: the policy or call list changed before execution. Stopping.",
                f"{side}执行前策略或调用清单发生变化，已停止"))
        if probe.main(["--calls", str(args.calls.absolute()), "--policy", str(paths[i]), "--record-evidence",
                       "--output", str(observations[i]), *watch, *timeout, "--", *commands[i]]) != 0:
            raise UpgradeError(msg(
                f"{side}: observation capture failed. Some calls may have run; check for side effects.",
                f"{side}观测采集失败，部分调用可能已执行，请先核对副作用"))
    return drill.run(args.policy, *catalogs, *observations, expectations=spec, candidate_policy=args.candidate_policy,
                     require_evidence=True, planned_calls=calls)


@cli_command(error_code=1)
def main(argv=None):
    try:
        args, commands = _parse(list(sys.argv[1:] if argv is None else argv))
        report = _run(args, commands)
        data = json.dumps(report, ensure_ascii=True, sort_keys=True)
        capture.write_atomic(args.output_dir / "report.json", (data + "\n").encode("utf-8"))
    except ValueError as exc:
        print(msg(
            f"Upgrade check stopped: {exc}\nNo report was written for this run. Do not use a previous report as its result.",
            f"升级验收中止：{exc}\n本次未写入报告，请勿使用已有报告作为本次结果。"), file=sys.stderr)
        return 1
    except (OSError, RuntimeError):
        print(msg(
            "Upgrade check stopped. Check input and output paths, permissions and any calls already made. "
            "No report was written for this run. Do not use a previous report as its result.",
            "升级验收中止，请检查输入和输出路径、权限与已执行的调用。本次未写入报告，请勿使用已有报告作为本次结果。"), file=sys.stderr)
        return 1
    return drill.display_result(report, args.json, msg(
        "The report was written to report.json in --output-dir.",
        "本次报告已写入 --output-dir 内的 report.json。"))
