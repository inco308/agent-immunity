"""检查只读示例，或打印可复制的 MCP stdio 启动配置。"""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def client_config(directory):
    from agent_immunity import Policy
    from agent_immunity.doctor import check

    policy = directory / "readonly.json"
    upstream = directory / "local_tools.py"
    workspace = directory / "readonly"
    sample = workspace / "hello.txt"
    if (not upstream.is_file() or not sample.is_file() or sample.resolve().parent != workspace
            or check(policy, directory / "catalog.json")["status"] != "pass"):
        raise ValueError("请检查 examples 下的示例上游、样本、策略与工具目录。")
    parsed = Policy.load(policy)
    read = parsed.tools.get("read_file")
    if (set(parsed.tools) != {"read_file"} or parsed.workspace != workspace
            or read.capabilities != {"read"} or read.path_fields != ("path",) or read.roots != (workspace,)):
        raise ValueError("示例仅允许在 readonly 目录使用 read_file。")
    # 保留虚拟环境的解释器路径。解析符号链接可能会切回系统 Python。
    python = sys.executable
    return {"command": python, "args": [
        "-I", "-X", "utf8", "-m", "agent_immunity.mcp_stdio", "--policy", str(policy),
        "--", python, "-I", "-X", "utf8", str(upstream),
    ]}


def verify(config):
    from agent_immunity.demo import DemoError, StdioSession, result_text

    session = StdioSession([config["command"], *config["args"]], timeout=15)
    try:
        session.handshake()
        if session.tools() != ["read_file"]:
            raise ValueError("工具发现结果与只读策略不符。")
        reply = session.call("read_file", {"path": "hello.txt"})
        if (reply.get("result", {}).get("isError") is not False
                or result_text(reply).strip() != "Hello from Agent Immunity!"):
            raise ValueError("未读取到预期的 hello.txt 内容。")
    except DemoError:
        raise ValueError("代理握手或调用失败，请检查安装和示例文件。") from None
    finally:
        code = session.close()
    if code != 0:
        raise ValueError("示例进程未正常退出。")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="store_true", help="离线输出 command 和 args，不启动上游")
    args = parser.parse_args(argv)
    try:
        config = client_config(HERE)
        if args.config:
            print(json.dumps(config, indent=2))
        else:
            verify(config)
            print("PASS  read_file(hello.txt) -> Hello from Agent Immunity!")
    except ImportError:
        print("请在同一个虚拟环境中从仓库根目录运行 python -m pip install .", file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        print(f"只读示例未通过：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
