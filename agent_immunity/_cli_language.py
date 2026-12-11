"""Select the language of first-party operator messages for one CLI invocation."""
import argparse
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import sys

from ._cli_encoding import configure_cli_output


_language: ContextVar[str | None] = ContextVar("agent_immunity_cli_language", default=None)


def msg(en: str, zh: str, *, default: str = "zh") -> str:
    """Keep library defaults outside a CLI context; never translate user-supplied values."""
    return en if (_language.get() or default) == "en" else zh


@contextmanager
def language_scope(language):
    token = _language.set(language)
    try:
        yield
    finally:
        _language.reset(token)


def cli_command(func=None, *, protocol=False, prepare_streams=None, error_code=2):
    """Consume only a leading language option, leaving operands and upstream arguments intact."""
    def decorate(main):
        @wraps(main)
        def invoke(argv=None):
            args = list(sys.argv[1:] if argv is None else argv)
            language = _language.get() or "en"
            if args[:1] == ["--lang"]:
                language = args[1] if len(args) > 1 else ""
                args = args[2:]
            elif args and args[0].startswith("--lang="):
                language = args[0].partition("=")[2]
                args = args[1:]
            if argv is None:
                if prepare_streams is None:
                    configure_cli_output(None, protocol=protocol)
                else:
                    prepare_streams(args)
            if language not in ("en", "zh"):
                print("--lang requires en or zh", file=sys.stderr)
                return error_code
            with language_scope(language):
                return main(args)
        return invoke
    return decorate(func) if func is not None else decorate


class _UsageFormatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        if prefix is None:
            prefix = msg("usage: ", "用法：")
        super().add_usage(usage, actions, groups, prefix)


class _RawUsageFormatter(_UsageFormatter, argparse.RawDescriptionHelpFormatter):
    """Preserve multi-line descriptions with a localized usage prefix."""


_parsing: ContextVar[argparse.ArgumentParser | None] = ContextVar("agent_immunity_argparse_owner", default=None)


class CLIParser(argparse.ArgumentParser):
    """Advertise the common prefix and localize help without modifying global argparse state."""

    def __init__(self, *args, **kwargs):
        add_help = kwargs.pop("add_help", True)
        formatter = kwargs.get("formatter_class", argparse.HelpFormatter)
        if formatter is argparse.HelpFormatter:
            kwargs["formatter_class"] = _UsageFormatter
        elif formatter is argparse.RawDescriptionHelpFormatter:
            kwargs["formatter_class"] = _RawUsageFormatter
        super().__init__(*args, add_help=False, **kwargs)
        self._positionals.title = msg("positional arguments", "位置参数")
        self._optionals.title = msg("options", "选项")
        if add_help:
            self.add_argument("-h", "--help", action="help", default=argparse.SUPPRESS,
                              help=msg("show this help message and exit", "显示帮助并退出"))
        hint = msg("Put --lang en or --lang zh first to select the CLI language (default: en).",
                   "在命令选项前使用 --lang en 或 --lang zh 选择终端语言，默认 en。")
        self.epilog = f"{self.epilog}\n\n{hint}" if self.epilog else hint

    @contextmanager
    def _parsing_arguments(self):
        token = _parsing.set(self)
        try:
            yield
        finally:
            _parsing.reset(token)

    def parse_args(self, args=None, namespace=None):
        with self._parsing_arguments():
            return super().parse_args(args, namespace)

    def parse_known_args(self, args=None, namespace=None):
        with self._parsing_arguments():
            return super().parse_known_args(args, namespace)

    def error(self, message):
        if _parsing.get() is self and _language.get() == "zh":
            message = self._syntax_error_zh(message)
        self._report_error(message)

    def _syntax_error_zh(self, message):
        # Match only argparse's outer framing. Operands and choice details can
        # contain punctuation, keywords, Unicode, or even text resembling another error.
        for prefix, heading in (("the following arguments are required: ", "缺少必填参数："),
                                ("unrecognized arguments: ", "无法识别的参数：")):
            if message.startswith(prefix):
                return heading + message[len(prefix):]
        for action in self._actions:
            name = "/".join(action.option_strings) or action.metavar or action.dest
            prefix = f"argument {name}: "
            if not message.startswith(prefix):
                continue
            detail = message[len(prefix):]
            if detail == "expected one argument":
                return f"参数 {name} 需要一个值。"
            if detail.startswith("invalid choice: "):
                return f"参数 {name} 的值不在可选范围内。{detail}"
            if action.type is int or action.type is float:
                invalid = f"invalid {action.type.__name__} value: "
                if detail.startswith(invalid):
                    kind = "整数" if action.type is int else "数字"
                    return f"参数 {name} 需要有效的{kind}：{detail[len(invalid):]}"
            break
        # Other locales, custom converters, and Python versions can produce
        # different wording. Keep the original diagnostic intact in that case.
        return f"请用 --help 核对参数名称、必填项和取值。{message}"

    def _report_error(self, message):
        """Subclasses can retain a command-specific exit status or failure notice."""
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: {msg('error', '参数错误')}: {message}\n")
