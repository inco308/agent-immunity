"""Run the read-only example or print its MCP stdio client configuration."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def client_config(directory):
    from agent_immunity import Policy
    from agent_immunity._cli_language import msg
    from agent_immunity.client_config import config_fragment
    from agent_immunity.doctor import check

    policy = directory / "readonly.json"
    upstream = directory / "local_tools.py"
    workspace = directory / "readonly"
    sample = workspace / "hello.txt"
    if (not upstream.is_file() or not sample.is_file() or sample.resolve().parent != workspace
            or check(policy, directory / "catalog.json")["status"] != "pass"):
        raise ValueError(msg("Check the sample server, file, policy and catalog under examples/.",
                             "请检查 examples 下的示例上游、样本、策略与工具目录。"))
    parsed = Policy.load(policy)
    read = parsed.tools.get("read_file")
    if (set(parsed.tools) != {"read_file"} or parsed.workspace != workspace
            or read.capabilities != {"read"} or read.path_fields != ("path",) or read.roots != (workspace,)):
        raise ValueError(msg("The example must allow only read_file within the readonly directory.",
                             "示例仅允许在 readonly 目录使用 read_file。"))
    return config_fragment(policy, [sys.executable, "-I", "-X", "utf8", str(upstream)])


def verify(config):
    from agent_immunity._cli_language import msg
    from agent_immunity.demo import DemoError, StdioSession, result_text

    session = StdioSession([config["command"], *config["args"]], timeout=15)
    try:
        session.handshake()
        if session.tools() != ["read_file"]:
            raise ValueError(msg("Tool discovery did not match the read-only policy.", "工具发现结果与只读策略不符。"))
        reply = session.call("read_file", {"path": "hello.txt"})
        if (reply.get("result", {}).get("isError") is not False
                or result_text(reply).strip() != "Hello from Agent Immunity!"):
            raise ValueError(msg("The contents of hello.txt did not match the sample.", "未读取到预期的 hello.txt 内容。"))
    except DemoError:
        raise ValueError(msg("The proxy handshake or call failed. Check the installation and example files.",
                             "代理握手或调用失败，请检查安装和示例文件。")) from None
    finally:
        code = session.close()
    if code != 0:
        raise ValueError(msg("The example process exited with an error.", "示例进程未正常退出。"))


def run(argv):
    from agent_immunity._cli_language import CLIParser, msg

    parser = CLIParser(description=msg(__doc__, "检查只读示例，或打印可复制的 MCP stdio 启动配置。"))
    parser.add_argument("--config", action="store_true", help=msg("print command and args without starting the server",
                                                                 "离线输出 command 和 args，不启动上游"))
    args = parser.parse_args(argv)
    try:
        config = client_config(HERE)
        if args.config:
            print(json.dumps(config, indent=2))
        else:
            verify(config)
            print("PASS  read_file(hello.txt) -> Hello from Agent Immunity!")
    except (ValueError, OSError) as exc:
        print(msg("Read-only example failed: {}", "只读示例未通过：{}").format(exc), file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    try:
        from agent_immunity._cli_language import cli_command
    except ModuleNotFoundError as exc:
        if exc.name not in {"agent_immunity", "agent_immunity._cli_language"}:
            raise
        # Keep help and installation guidance available before the package is installed.
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--lang", choices=["en", "zh"], default="en")
        parser.add_argument("--config", action="store_true", help="print the client configuration")
        args = parser.parse_args(argv)
        print("请在当前虚拟环境中从仓库根目录运行 python -m pip install ." if args.lang == "zh" else
              "From the repository root, run python -m pip install . in this virtual environment.", file=sys.stderr)
        return 1
    return cli_command(run)(argv)


if __name__ == "__main__":
    raise SystemExit(main())
