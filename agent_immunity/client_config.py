"""Check a policy and catalog offline and generate a client launch configuration for one stdio server."""
import json
import os
from pathlib import Path
import sys

from ._cli_language import CLIParser, cli_command, msg
from .core.policy import resolved
from .core.taint_tracker import TrackingLimit
from .doctor import EXIT_CODES, check
from .mcp_stdio import protected_keys


def config_fragment(policy, upstream, protect_env=()):
    """Preserve the virtual environment interpreter and each upstream argument in the launch configuration."""
    args = ["-I", "-X", "utf8", "-m", "agent_immunity.mcp_stdio",
            "--policy", str(resolved(Path(policy), strict=True))]
    for name in protect_env:
        args.extend(["--protect-env", name])
    return {"command": sys.executable, "args": [*args, "--", *upstream]}


@cli_command
def main(argv):
    parser = CLIParser(
        prog="agent-immunity config", description=msg(__doc__, "离线核对策略与工具快照，生成单个 MCP stdio 服务的启动配置。"), allow_abbrev=False,
        usage="%(prog)s --policy FILE --catalog FILE [--protect-env NAME] -- PROGRAM [ARG ...]",
        epilog=msg("Use an absolute executable path for PROGRAM. Its arguments are copied verbatim into JSON, "
                   "so keep credentials out of them. The policy sets the upstream working directory. "
                   "Generating a configuration does not start the upstream or change client settings.",
                   "PROGRAM 使用可执行文件的绝对路径。后续参数原样写入 JSON，请勿传入凭证。"
                   "上游的工作目录由策略决定。生成配置不会启动上游或修改客户端。"),
    )
    parser.add_argument("--policy", type=Path, required=True, help=msg(
        "Local policy with reviewed grants",
        "已完成授权的本地策略"))
    parser.add_argument("--catalog", type=Path, required=True, help=msg(
        "Complete tools/list snapshot",
        "完整的 tools/list 快照"))
    parser.add_argument("--protect-env", action="append", default=[], metavar="NAME",
                        help=msg(
                            "Name of an environment variable to protect at startup. Repeat for additional names.",
                            "仅记录启动时需要保护的变量名，可重复指定"))
    # Split the command first. Everything after the first -- belongs to the upstream.
    split = argv.index("--") if "--" in argv else len(argv)
    options, unknown = parser.parse_known_args(argv[:split])
    upstream = argv[split + 1:]
    if unknown or not upstream:
        parser.error(msg(
            "Separate the upstream executable and its arguments from the options with --. See config --help.",
            "请在选项后用 -- 分隔上游程序和参数，查看 config --help 获取用法"))
    try:
        protected_keys(options.protect_env)
    except TrackingLimit:
        parser.error(msg(
            "--protect-env requires valid, distinct environment variable names",
            "--protect-env 需要有效且不重复的环境变量名"))
    report = check(options.policy, options.catalog)
    if report["status"] != "pass":
        for issue in report["findings"]:
            print(issue["code"], issue["message"], file=sys.stderr)
        print(msg(
            "No configuration was generated. Run agent-immunity-check --policy FILE --catalog FILE to inspect the "
            "tools and fields.",
            "未生成配置。请用 agent-immunity-check --policy FILE --catalog FILE 查看具体工具和字段。"), file=sys.stderr)
        return EXIT_CODES[report["status"]]
    try:
        program = Path(upstream[0])
        # On Windows, X_OK may accept ordinary data files. Launch scripts with an explicit interpreter.
        if (not program.is_absolute() or not program.is_file() or not os.access(program, os.X_OK)
                or (os.name == "nt" and program.suffix.lower() not in {".exe", ".com"})):
            parser.error(msg(
                "After --, supply an absolute executable path. For scripts, put the interpreter first. On Windows, "
                "use an .exe or .com file.",
                "-- 后请指定可执行程序的绝对路径，脚本请先指定解释器。Windows 请选择 .exe 或 .com 文件。"))
        fragment = config_fragment(options.policy, upstream, options.protect_env)
    except (OSError, ValueError):
        parser.error(msg(
            "Check the policy and upstream executable paths and their access permissions",
            "请检查策略或上游程序的路径和访问权限"))
    print(json.dumps(fragment, indent=2))
    return 0
