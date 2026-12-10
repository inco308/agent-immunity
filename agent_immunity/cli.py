"""`agent-immunity` 命令入口：分发到演示、策略生成、客户端配置、排障或 stdio 代理。

没写子命令时按 0.2 及更早版本的用法处理（`agent-immunity --policy ... -- 上游命令`），
因此已有客户端配置无需改动。
"""
import io
import sys

USAGE = """\
usage: agent-immunity <command> [options]

commands:
  demo    零依赖演示：经真实代理发出六次调用，验证拒绝没有产生副作用
  init    离线生成未授权草稿，或用 --interactive 逐项授权
  config  离线体检后输出 MCP 客户端的 command 和 args
  upgrade 对两个受信上游执行固定调用并严格核对升级结果
  explain 离线查询代理错误码与处理建议
  proxy   启动 MCP stdio 策略代理（未写子命令时的默认行为）

examples:
  agent-immunity demo
  agent-immunity init --catalog catalog.json --tool get_current_time --output draft.json
  agent-immunity config --help
  agent-immunity upgrade --help
  agent-immunity explain ARGUMENTS_DENIED
  agent-immunity proxy --policy examples/policy.json -- python ../local_tools.py
  agent-immunity --policy examples/policy.json -- python ../local_tools.py

完整代理选项见 `agent-immunity proxy --help`。
"""


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    # 仅对非协议命令固定输出编码，避免西文管道在文件写完后报错。
    if (argv is None and arguments and arguments[0] in ("init", "config", "explain", "upgrade", "-h", "--help")
            and isinstance(sys.stdout, io.TextIOWrapper)):
        sys.stdout.reconfigure(encoding="utf-8")
    if not arguments:
        sys.stderr.write(USAGE)
        return 2
    if arguments[0] in ("-h", "--help"):
        sys.stdout.write(USAGE)
        return 0
    command = arguments[0]
    if command == "demo":
        from .demo import main as demo_main
        return _with_argv(arguments[1:], demo_main)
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
        # 重定向的授权数据约定为 UTF-8；解码失败不得把替换字符写进白名单。
        if (argv is None and "--interactive" in arguments and isinstance(sys.stdin, io.TextIOWrapper)
                and not sys.stdin.isatty()):
            sys.stdin.reconfigure(encoding="utf-8", errors="strict")
        return init_main(arguments[1:])
    if command == "proxy":
        arguments = arguments[1:]
        if not arguments:
            sys.stderr.write(USAGE)
            return 2
        return _with_argv(arguments, _proxy_main)
    # 兼容旧用法：没有子命令时整体交给代理解析。
    return _with_argv(arguments, _proxy_main)


def _proxy_main():
    from .mcp_stdio import main as proxy_main
    return proxy_main()


def _with_argv(arguments, entry):
    """子命令模块都直接读 sys.argv；这里临时替换并在返回后还原。"""
    original = sys.argv
    sys.argv = [original[0] if original else "agent-immunity", *arguments]
    try:
        return entry()
    finally:
        sys.argv = original


if __name__ == "__main__":
    raise SystemExit(main())
