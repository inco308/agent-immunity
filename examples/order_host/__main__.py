"""Command-line entry point for the optional order host."""
import asyncio
from importlib.util import find_spec
from pathlib import Path
import sys

from agent_immunity._cli_language import CLIParser, cli_command, msg
from agent_immunity.core.policy import canonical
from .demo import SIMULATIONS, run_example
from .workflow import MAX_BYTES


@cli_command
def main(argv=None):
    parser = CLIParser(prog="python -I examples/run_orders.py", allow_abbrev=False, description=msg(
        "Run a scripted order workflow with a local MCP server and a loopback receiver. Requires the interop extra.",
        "用本地 MCP 服务和回环接收器演示订单汇总与交付。需要安装 interop 可选依赖。"))
    parser.add_argument("--input", type=Path, help=msg(
        "UTF-8 test orders (up to 64 KiB) to copy into a temporary workspace",
        "复制到临时工作区的 UTF-8 测试订单文件，最大 64 KiB"))
    parser.add_argument("--direct", action="store_true", help=msg(
        "Connect directly to the example service for comparison", "直连示例服务以便对照"))
    parser.add_argument("--simulate", choices=SIMULATIONS, help=msg(
        "Simulate a source change, a file mismatch or a lost receipt", "模拟来源变化、文件不一致或回执丢失"))
    parser.add_argument("--json", action="store_true", help=msg("Print a JSON result", "输出 JSON 结果"))
    args = parser.parse_args(argv)
    if find_spec("mcp") is None:
        print(msg("Install the interop extra from the same distribution to run the order example.",
                  "请从同一发行包安装 interop 可选依赖后运行订单示例。"), file=sys.stderr)
        return 1

    document = None
    if args.input is not None:
        try:
            if not args.input.is_file():
                raise ValueError("Expected a file")
            with args.input.open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("File too large")
            document = raw.decode("utf-8")
        except (OSError, ValueError):
            print(msg("Use a readable UTF-8 file of at most 64 KiB.",
                      "请使用可读的 UTF-8 文件，最大 64 KiB。"), file=sys.stderr)
            return 1
    try:
        result = asyncio.run(run_example(document=document, direct=args.direct, simulate=args.simulate))
    except Exception:
        print(msg("The local example could not finish. Check the interop installation and reconcile any effects.",
                  "本地示例未能完成。请检查 interop 安装并核对可能已发生的副作用。"), file=sys.stderr)
        return 1
    if args.json:
        print(canonical(result))
    else:
        print(msg("Mode", "模式"), result["mode"])
        print(msg("Status", "状态"), result["status"])
        if result["report"] is not None:
            print(msg("Computed report", "计算结果"), canonical(result["report"]))
        print(msg("Upstream calls", "上游调用次数"), len(result["calls"]))
        print(msg("Reports received", "实际收件数"), result["received"])
        if result["status"] == "invalid_source":
            print(msg("Check the order fields, IDs and integer units.", "请核对订单字段、编号及整数计量单位。"))
        elif result["status"] == "changed_before_write":
            print(msg("The source changed. Nothing was written or sent.", "来源已变更，未写入或发送报告。"))
        elif result["status"] in ("written_only", "changed_after_write"):
            print(msg("The report was written. Check the source before sending it.",
                      "报告已经写入，尚未发送。请先核对来源。"))
        elif result["status"] == "write_unconfirmed":
            print(msg("File verification failed. Nothing was sent.", "文件回读核对失败，未发送报告。"))
        elif result["status"] == "delivery_unknown":
            print(msg("Delivery was not acknowledged. Check the receiver before retrying.",
                      "未收到交付确认。重试前请核对收件端，避免重复发送。"))
        elif result["status"] != "complete":
            print(msg("Check the file and receiver before retrying.", "重试前请核对文件和收件情况。"))
    return 0 if result["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
