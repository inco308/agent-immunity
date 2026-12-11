"""Interactive authorization requires explicit consent and validates the actual policy boundaries."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
import subprocess
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

from agent_immunity import Policy, PolicyError
from agent_immunity.cli import main
from agent_immunity.doctor import check
from tests.support import temporary_directory


def tool(name, *fields):
    return {
        "name": name, "description": "private-description",
        "inputSchema": {
            "type": "object", "required": list(fields),
            "properties": {key: {"type": "string", "default": "private-default"} for key in fields},
        },
    }


class InteractiveTests(unittest.TestCase):
    def setUp(self):
        directory = temporary_directory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.catalog = self.root / "private-catalog.json"
        self.output = self.root / "private-policy.json"
        (self.root / "workspace" / "files").mkdir(parents=True)
        self.write_catalog(tool("lookup", "value"))

    def write_catalog(self, *tools):
        self.catalog.write_text(json.dumps({"tools": tools}), encoding="utf-8")

    def invoke(self, *answers, expected=1, selected=None):
        args = ["init", "--interactive", "--catalog", str(self.catalog), "--output", str(self.output)]
        if selected is not None:
            args.extend(["--tool", selected])
        before = self.output.read_bytes() if self.output.exists() else None
        with patch("builtins.input", side_effect=answers) as prompt, \
                redirect_stdout(StringIO()) as stdout, redirect_stderr(StringIO()) as stderr:
            code = main(args)
        self.assertEqual(code, expected)
        self.assertNotIn("private-", str(prompt.call_args_list) + stdout.getvalue() + stderr.getvalue())
        if expected:
            if before is None:
                self.assertFalse(self.output.exists())
            else:
                self.assertEqual(self.output.read_bytes(), before)
        else:
            self.assertEqual(prompt.call_count, len(answers))
            self.assertEqual(check(self.output, self.catalog)["status"], "pass")

    def test_localized_prompts_keep_the_same_consent_and_result(self):
        saved = []
        for options, warning, confirmation in (([], "Verify what the upstream tool actually does", "Type YES"),
                                               (["--lang", "zh"], "请先核实上游的真实行为", "确认保存请输入 YES")):
            with self.subTest(options=options):
                args = ["init", *options, "--interactive", "--catalog", str(self.catalog), "--output", str(self.output)]
                with patch("builtins.input", side_effect=["workspace", "compute", "YES"]) as prompts, \
                        redirect_stdout(StringIO()) as out:
                    self.assertEqual(main(args), 0)
                self.assertIn(warning, out.getvalue())
                self.assertEqual(prompts.call_count, 3)
                self.assertIn(confirmation, prompts.call_args_list[-1].args[0])
                saved.append(self.output.read_bytes())
                self.output.unlink()
        self.assertEqual(saved[0], saved[1])

    def test_sensitive_text_requires_explicit_selection_and_confirmation(self):
        self.write_catalog(tool("lookup"), tool("vault", "path"))
        args = ["init", "--catalog", str(self.catalog), "--output", str(self.output),
                "--sensitive-text", "vault"]
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            for extra in (["--tool", "lookup"], ["--sensitive-text", "vault"],
                          ["--sensitive-text", "private-unknown"]):
                self.assertEqual(main(args + extra), 1)
                self.assertFalse(self.output.exists())
            self.assertNotIn("private-unknown", err.getvalue())
            with patch("builtins.input", side_effect=["workspace", "compute", ""]):
                self.assertEqual(main([*args, "--interactive"]), 1)
                self.assertFalse(self.output.exists())
            with patch("builtins.input", side_effect=["workspace", "compute", "read", "path", "files", "YES"]):
                self.assertEqual(main([*args, "--interactive"]), 0)
        self.assertIn("sensitive_text", out.getvalue())
        tools = Policy.load(self.output).tools
        self.assertTrue(tools["vault"].sensitive_text)
        self.assertFalse(tools["lookup"].sensitive_text)

    def test_sensitive_text_draft_grants_no_capability(self):
        with redirect_stdout(StringIO()):
            self.assertEqual(main(["init", "--catalog", str(self.catalog), "--output", str(self.output),
                                   "--sensitive-text", "lookup"]), 0)
        spec = json.loads(self.output.read_text(encoding="utf-8"))["tools"]["lookup"]
        self.assertIs(spec["sensitive_text"], True)
        self.assertEqual(spec["capabilities"], [])
        with self.assertRaises(PolicyError):
            Policy.load(self.output)

    def test_sorted_selection_and_multiple_boundaries(self):
        self.write_catalog(tool("skip"), tool("run", "command"), tool("copy", "src", "dst", "url", "mirror"))
        self.invoke("workspace", "read,write,network", "src,dst", "files", "url,mirror",
                    "https://allowed.example", "execute", '{"command":"private-value"}', "", "YES", expected=0)
        policy = Policy.load(self.output)
        self.assertEqual(policy.workspace, (self.root / "workspace").resolve())
        self.assertEqual(set(policy.tools), {"copy", "run"})
        self.assertEqual(check(self.output, self.catalog)["hidden_tools"], 1)
        data = self.output.read_text(encoding="utf-8")
        self.assertNotIn("private-description", data)
        self.assertNotIn("private-default", data)
        spec = policy.tools["copy"]
        self.assertEqual(spec.capabilities, {"read", "write", "network"})
        self.assertTrue(spec.output_untrusted)
        args = {"src": "files/a", "dst": "files/b", "url": "https://allowed.example/a",
                "mirror": "https://allowed.example/b"}
        policy.validate_arguments(spec, args)
        for key in args:
            other = "outside" if key in ("src", "dst") else "https://other.example"
            with self.subTest(key=key), self.assertRaises(PolicyError):
                policy.validate_arguments(spec, {**args, key: other})
        run = policy.tools["run"]
        policy.validate_arguments(run, {"command": "private-value"})
        with self.assertRaises(PolicyError):
            policy.validate_arguments(run, {"command": "different"})

    def test_empty_workspace_uses_output_directory(self):
        self.invoke("", "compute", "YES", expected=0)
        policy = Policy.load(self.output)
        self.assertEqual(policy.workspace, self.root.resolve())
        self.assertEqual(policy.tools["lookup"].capabilities, {"compute"})

    def test_prompt_only_for_selected_tool(self):
        self.write_catalog(tool("write_file", "path"), tool("read_file", "path"))
        self.invoke("workspace", "read", "path", ".", "YES", selected="read_file", expected=0)
        policy = Policy.load(self.output)
        self.assertEqual(set(policy.tools), {"read_file"})
        self.assertEqual(policy.tools["read_file"].capabilities, {"read"})

    def test_skip_cancel_and_interrupt_leave_no_policy(self):
        self.invoke("", "")
        for answer in ("", "yes", "NO", EOFError(), KeyboardInterrupt()):
            with self.subTest(answer=answer):
                self.invoke("", "compute", answer)
        self.invoke("workspace", "read", EOFError())
        self.invoke(KeyboardInterrupt())

    def test_invalid_input_is_rejected_without_echo(self):
        for answers in (
            ("private-unknown", "compute"), ("", "private-unsupported"),
            ("", "read", "private-unknown", "."), ("", "read", "value", "private-missing"),
            ("", "network", "value", "https://example.org/private-path"),
            ("", "execute", "private-invalid"), ("", "execute", '["private-value"]'),
            ("", "read,network", "value", ".", "value"),
            ("", "execute", '{"value":1e999}'),
            ("", "execute", '{}'), ("", "execute", '{"value":42}'),
            ("", "execute", '{"value":"private-one","value":"private-two"}'),
        ):
            with self.subTest(answers=answers):
                self.invoke(*answers, "YES")

    def test_write_scope_cannot_include_new_policy(self):
        self.invoke("", "write", "value", ".", "YES")

    def test_field_diagnostic_uses_selected_language_and_redacts_root(self):
        for options, prefix in (([], "Policy not saved"), (["--lang", "zh"], "未保存策略")):
            with self.subTest(options=options):
                args = ["init", *options, "--interactive", "--catalog", str(self.catalog), "--output", str(self.output)]
                with (
                    patch("builtins.input", side_effect=["workspace", "read", "value", "private-missing"]),
                    redirect_stdout(StringIO()),
                    redirect_stderr(StringIO()) as err,
                ):
                    self.assertEqual(main(args), 1)
                self.assertIn(prefix, err.getvalue())
                self.assertIn("roots", err.getvalue())
                self.assertNotIn("private-missing", err.getvalue())
                if not options:
                    self.assertNotRegex(err.getvalue(), r"[\u4e00-\u9fff]")
                self.assertFalse(self.output.exists())

    def test_existing_policy_is_unchanged(self):
        self.output.write_bytes(b"existing")
        self.invoke("", "compute", "YES")

    def test_redirected_input_requires_utf8_and_preserves_exact_arguments(self):
        args = [sys.executable, "-m", "agent_immunity.cli", "init", "--interactive",
                "--catalog", str(self.catalog), "--output", str(self.output)]
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        answers = '.\nexecute\n{"value":"café"}\nYES\n'
        bad = subprocess.run(args, env=env, input=answers.encode("cp1252"), capture_output=True,
                             check=False, timeout=20)
        self.assertEqual(bad.returncode, 1)
        self.assertNotIn(b"Traceback", bad.stderr)
        self.assertFalse(self.output.exists())
        ok = subprocess.run(args, env=env, input=answers.encode(), capture_output=True, check=True, timeout=20)
        self.assertNotIn("café", ok.stdout.decode())
        policy = Policy.load(self.output)
        policy.validate_arguments(policy.tools["lookup"], {"value": "café"})
        report = subprocess.run([sys.executable, "-m", "agent_immunity.doctor", "--policy", str(self.output)],
                                env=env, capture_output=True, check=True, timeout=20)
        self.assertIn("PASS", report.stdout.decode("utf-8"))

    def test_missing_root_after_confirmation_prevents_creation(self):
        answers = iter(["workspace", "read", "value", "files"])

        def answer(prompt):
            if "YES" in prompt:
                (self.root / "workspace" / "files").rmdir()
                return "YES"
            return next(answers)

        with patch("builtins.input", side_effect=answer), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            status = main(["init", "--interactive", "--catalog", str(self.catalog), "--output", str(self.output)])
        self.assertEqual(status, 1)
        self.assertFalse(self.output.exists())
