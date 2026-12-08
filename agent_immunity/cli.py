"""`agent-immunity` 命令入口：分发到演示或 stdio 代理。

没写子命令时按 0.2 及更早版本的用法处理（`agent-immunity --policy ... -- 上游命令`），
因此已有客户端配置无需改动。
"""
import sys

USAGE = """\
usage: agent-immunity <command> [options]

commands:
  demo   零依赖演示：经真实代理发出六次调用，验证拒绝没有产生副作用
  proxy  启动 MCP stdio 策略代理（未写子命令时的默认行为）

examples:
  agent-immunity demo
  agent-immunity proxy --policy examples/policy.json -- python ../local_tools.py
  agent-immunity --policy examples/policy.json -- python ../local_tools.py

完整代理选项见 `agent-immunity proxy --help`。
"""


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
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
