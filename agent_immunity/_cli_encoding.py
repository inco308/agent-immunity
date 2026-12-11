"""为命令行的帮助、报告和诊断提供可重定向的 UTF-8 文本。"""
import io
import sys


def configure_cli_output(argv, *, protocol=False):
    # 显式传参的嵌入调用和调用方自行替换的流保持原样。
    if argv is not None:
        return
    if sys.stderr is sys.__stderr__ and isinstance(sys.stderr, io.TextIOWrapper):
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    if protocol:
        # 代理正常运行时 stdout 只承载协议；分隔符后的帮助选项属于上游。
        args = sys.argv[1:]
        prefix = args[:args.index("--")] if "--" in args else args
        if not any(option in prefix for option in ("-h", "--help")):
            return
    if sys.stdout is sys.__stdout__ and isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
