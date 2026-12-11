"""Dispatch CLI commands and preserve the historical direct proxy invocation."""
import io
import sys

from ._cli_encoding import configure_cli_output
from ._cli_language import cli_command, msg


def usage():
    commands = msg(
        """  demo     Run a six-call demonstration through the proxy
  init     Draft a policy or grant permissions interactively
  config   Check a policy and print a client's command and arguments
  upgrade  Compare two trusted upstream versions using the same calls
  explain  Explain an error code and suggest the next check
  proxy    Start the stdio policy proxy (also available without a subcommand)""",
        """  demo     零依赖演示：经真实代理发出六次调用
  init     离线生成未授权草稿，或逐项确认权限
  config   离线体检后输出 MCP 客户端的启动命令与参数
  upgrade  对两个受信上游执行同一组调用并核对升级结果
  explain  离线查询错误码与排障建议
  proxy    启动 stdio 策略代理（兼容省略子命令的调用）""",
    )
    return (msg("usage", "用法") + ": agent-immunity [--lang {en,zh}] <command> [options]\n\n"
            + msg("commands", "命令") + ":\n" + commands + "\n\n"
            + msg("examples", "示例") + ":\n"
            "  agent-immunity demo\n"
            "  agent-immunity --lang zh explain ARGUMENTS_DENIED\n"
            "  agent-immunity init --catalog catalog.json --tool get_current_time --output draft.json\n"
            "  agent-immunity config --help\n"
            "  agent-immunity upgrade --help\n"
            "  agent-immunity proxy --policy examples/policy.json -- python ../local_tools.py\n"
            "  agent-immunity --policy examples/policy.json -- python ../local_tools.py\n")


def _prepare_streams(args):
    text_commands = {"demo", "init", "config", "explain", "upgrade", "-h", "--help"}
    configure_cli_output(None, protocol=bool(args) and args[0] not in text_commands)
    if (args[:1] == ["init"] and "--interactive" in args and isinstance(sys.stdin, io.TextIOWrapper)
            and not sys.stdin.isatty()):
        sys.stdin.reconfigure(encoding="utf-8", errors="strict")


@cli_command(prepare_streams=_prepare_streams)
def main(argv=None):
    arguments = argv
    if not arguments:
        sys.stderr.write(usage())
        return 2
    if arguments[0] in ("-h", "--help"):
        sys.stdout.write(usage())
        return 0
    command = arguments[0]
    if command == "demo":
        from .demo import main as demo_main
        return demo_main(arguments[1:])
    if command == "upgrade":
        from .upgrade import main as upgrade_main
        return upgrade_main(arguments[1:])
    if command == "explain":
        from .explain import main as explain_main
        return explain_main(arguments[1:])
    if command == "config":
        from .client_config import main as config_main
        return config_main(arguments[1:])
    if command == "init":
        from .scaffold import main as init_main
        return init_main(arguments[1:])
    if command == "proxy":
        arguments = arguments[1:]
        if not arguments:
            sys.stderr.write(usage())
            return 2
    # Existing client configs can call the proxy without naming the subcommand.
    from .mcp_stdio import main as proxy_main
    return proxy_main(arguments)


if __name__ == "__main__":
    raise SystemExit(main())
