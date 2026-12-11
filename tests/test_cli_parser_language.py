"""Keep argparse's human guidance local to the language and parser that own a command."""
import argparse
from contextlib import redirect_stderr
from io import StringIO
import unittest

from agent_immunity._cli_language import CLIParser, language_scope


class ParserLanguageTests(unittest.TestCase):
    def error_text(self, parser, args):
        errors = StringIO()
        with redirect_stderr(errors), self.assertRaises(SystemExit) as caught:
            parser.parse_args(args)
        self.assertEqual(caught.exception.code, 2)
        return errors.getvalue()

    def test_localized_usage_and_syntax_leave_values_and_choices_intact(self):
        marker = "需要 unrecognized arguments: --option"
        for lang, prefix in (("en", "usage: "), ("zh", "用法：")):
            with self.subTest(lang=lang), language_scope(lang):
                parser = CLIParser(prog="sample")
                parser.add_argument("--count", required=True, type=int)
                parser.add_argument("--mode", choices=["first value", "中文选项"])
                self.assertTrue(parser.format_help().startswith(prefix + "sample"))
                cases = [
                    ([], "缺少必填参数", "required", "--count"),
                    (["--count"], "需要一个值", "expected one argument", "--count"),
                    (["--count", marker], "有效的整数", "invalid int", marker),
                    (["--count", "3", "--mode", marker], "不在可选范围", "invalid choice", marker),
                    (["--count", "3", "--unknown", marker], "无法识别的参数", "unrecognized arguments",
                     "--unknown " + marker),
                ]
                for args, zh, en, data in cases:
                    with self.subTest(args=args):
                        text = self.error_text(parser, args)
                        self.assertTrue(text.startswith(prefix + "sample"))
                        self.assertIn(zh if lang == "zh" else en, text)
                        self.assertIn(data, text)
                text = self.error_text(parser, ["--count", "3", "--mode", marker])
                self.assertIn("first value", text)
                self.assertIn("中文选项", text)

    def test_unknown_framework_message_and_custom_error_keep_their_original_detail(self):
        class CommandFailure(Exception):
            pass

        class CustomParser(CLIParser):
            def _report_error(self, message):
                raise CommandFailure(message)

        with language_scope("zh"):
            parser = CustomParser(prog="example", formatter_class=argparse.RawDescriptionHelpFormatter,
                                  description="example input\n  verbatim")
            parser.add_argument("--pair", nargs=2)
            self.assertIn("example input\n  verbatim", parser.format_help())
            self.assertTrue(parser.format_usage().startswith("用法：example"))
            with self.assertRaises(CommandFailure) as syntax:
                parser.parse_known_args(["--pair", "one"])
            self.assertIn("--help", str(syntax.exception))
            self.assertIn("--pair", str(syntax.exception))
            self.assertIn("2", str(syntax.exception))

            original = "unrecognized arguments: own diagnostic 中文"
            with self.assertRaises(CommandFailure) as own:
                parser.error(original)
            self.assertEqual(str(own.exception), original)
