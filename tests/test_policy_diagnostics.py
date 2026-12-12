"""Verify the error contract for loading policies and locating invalid configuration.

File and validation failures surface as PolicyError. Diagnostics identify fields, tools or states
without echoing argument values, including commands stored in allowed_arguments.
"""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

from agent_immunity import Policy, PolicyError
from agent_immunity import doctor
from agent_immunity import mcp_stdio
from tests.support import temporary_directory

BASE_POLICY = {
    "version": 1,
    "workspace": ".",
    "tools": {"convert_time": {"capabilities": ["compute"], "parameters": {"time": "string"}}},
}


def policy_dict(**overrides):
    data = json.loads(json.dumps(BASE_POLICY))
    data.update(overrides)
    return data


class LoadContractTests(unittest.TestCase):
    """File-level failures must also surface as PolicyError."""

    def setUp(self):
        self.directory = temporary_directory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def load_text(self, text, name="policy.json"):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return Policy.load(path)

    def test_sensitive_text_is_opt_in_and_not_exposed_as_an_argument(self):
        data = policy_dict()
        original = self.load_text(json.dumps(data)).tools["convert_time"]
        self.assertIs(original.sensitive_text, False)
        for enabled in (True, False):
            data["tools"]["convert_time"]["sensitive_text"] = enabled
            spec = self.load_text(json.dumps(data)).tools["convert_time"]
            self.assertIs(spec.sensitive_text, enabled)
            self.assertEqual(spec.input_schema(), original.input_schema())

    def test_missing_file_raises_policy_error(self):
        with self.assertRaises(PolicyError) as caught:
            Policy.load(self.root / "absent.json")
        self.assertIn("无法读取", str(caught.exception))

    def test_invalid_json_raises_policy_error_not_value_error(self):
        with self.assertRaises(PolicyError) as caught:
            self.load_text("{not json")
        self.assertIn("JSON", str(caught.exception))

    def test_non_object_json_raises_policy_error(self):
        with self.assertRaises(PolicyError) as caught:
            self.load_text("[1, 2, 3]")
        self.assertIn("JSON 对象", str(caught.exception))

    def test_missing_workspace_directory_raises_policy_error_not_oserror(self):
        with self.assertRaises(PolicyError) as caught:
            self.load_text(json.dumps(policy_dict(workspace="no-such-dir")))
        message = str(caught.exception)
        self.assertIn("workspace 目录不存在", message)
        self.assertNotIn("no-such-dir", message)

    def test_oversized_file_raises_policy_error(self):
        with self.assertRaises(PolicyError) as caught:
            self.load_text(" " * (1048576 + 1))
        self.assertIn("过大", str(caught.exception))


class MessageSpecificityTests(unittest.TestCase):
    """Each error should identify the relevant configuration field."""

    def setUp(self):
        self.directory = temporary_directory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def reason(self, data):
        with self.assertRaises(PolicyError) as caught:
            Policy.from_dict(data, self.root)
        return str(caught.exception)

    def assert_reason(self, data, *expected):
        message = self.reason(data)
        for fragment in expected:
            self.assertIn(fragment, message)
        return message

    def test_unknown_top_level_field_is_named(self):
        self.assert_reason(policy_dict(extra_field=1), "不支持的顶层字段", "extra_field")

    def test_unsupported_version_names_field_without_echoing_value(self):
        message = self.assert_reason(policy_dict(version=2), "version=1")
        self.assertNotIn("当前为", message)

    def test_missing_workspace_is_named(self):
        data = policy_dict()
        data.pop("workspace")
        self.assert_reason(data, "workspace")

    def test_unknown_tool_field_is_named_with_tool(self):
        data = policy_dict()
        data["tools"]["convert_time"]["typo_field"] = 1
        self.assert_reason(data, "convert_time", "typo_field")

    def test_missing_capabilities_names_tool(self):
        self.assert_reason(policy_dict(tools={"read_file": {"parameters": {}}, "x": {}}), "read_file")

    def test_unsupported_capability_is_located_without_echoing_its_value(self):
        data = policy_dict()
        data["tools"]["convert_time"]["capabilities"] = ["compute", "teleport"]
        message = self.assert_reason(data, "convert_time", "capabilities", "第 2 项", "read", "network")
        self.assertNotIn("teleport", message)

    def test_unknown_constraint_fields_are_located_by_index(self):
        for key in ("url_fields", "path_fields"):
            data = policy_dict()
            data["tools"]["convert_time"][key] = ["private-value"]
            message = self.assert_reason(data, "convert_time", key, "第 1 项", "parameters")
            self.assertNotIn("private-value", message)

    def test_nonfinite_whitelist_entry_is_a_policy_error(self):
        data = policy_dict(tools={"run": {"capabilities": ["execute"],
                                          "allowed_arguments": [{"private-command": float("inf")}]}})
        message = self.assert_reason(data, "run", "allowed_arguments", "第 1 项")
        self.assertNotIn("private-command", message)

    def test_parameter_type_names_tool_and_parameter_without_echoing_type(self):
        data = policy_dict()
        data["tools"]["convert_time"]["parameters"] = {"time": "datetime"}
        message = self.assert_reason(data, "convert_time", "time", "可用类型")
        self.assertNotIn("datetime", message)

    def test_required_not_declared_is_named(self):
        data = policy_dict()
        data["tools"]["convert_time"]["required"] = ["time", "ghost"]
        self.assert_reason(data, "convert_time", "ghost")

    def test_path_field_must_be_required_string(self):
        data = policy_dict(tools={"write_file": {
            "capabilities": ["write"], "parameters": {"path": "integer"},
            "path_fields": ["path"], "roots": ["."]}})
        self.assert_reason(data, "write_file", "path", "string")

    def test_path_field_must_be_in_required(self):
        data = policy_dict(tools={"write_file": {
            "capabilities": ["write"], "parameters": {"path": "string", "other": "string"},
            "required": ["other"], "path_fields": ["path"], "roots": ["."]}})
        self.assert_reason(data, "write_file", "path", "必填")

    def test_missing_root_names_tool(self):
        data = policy_dict(tools={"write_file": {
            "capabilities": ["write"], "parameters": {"path": "string"},
            "path_fields": ["path"], "roots": ["no-such-root"]}})
        self.assert_reason(data, "write_file", "roots")

    def test_network_without_origins_names_tool(self):
        data = policy_dict(tools={"post": {
            "capabilities": ["network"], "parameters": {"url": "string"},
            "url_fields": ["url"]}})
        self.assert_reason(data, "post", "network")

    def test_origin_with_path_names_tool(self):
        data = policy_dict(tools={"post": {
            "capabilities": ["network"], "parameters": {"url": "string"},
            "url_fields": ["url"], "origins": ["https://example.invalid/a"]}})
        self.assert_reason(data, "post", "origins")

    def test_execute_requires_allowed_arguments(self):
        data = policy_dict(tools={"run": {"capabilities": ["execute"], "parameters": {}}})
        self.assert_reason(data, "run", "allowed_arguments")

    def test_bad_state_names_tool(self):
        data = policy_dict()
        data["tools"]["convert_time"]["state"] = "START"
        self.assert_reason(data, "convert_time", "state")

    def test_undefined_transition_state_is_named(self):
        self.assert_reason(policy_dict(transitions={"NOWHERE": ["converted"]}), "NOWHERE")

    def test_undefined_transition_target_is_named(self):
        self.assert_reason(policy_dict(transitions={"START": ["missing_state"]}), "missing_state")

    def test_limit_out_of_range_names_key(self):
        self.assert_reason(policy_dict(max_secrets=0), "max_secrets")

    def test_allowed_arguments_error_does_not_echo_values(self):
        secret = "curl -H 'Authorization: Bearer sk-live-SHOULD-NOT-APPEAR'"
        data = policy_dict(tools={"run": {
            "capabilities": ["execute"], "parameters": {}, "allowed_arguments": [secret]}})
        message = self.reason(data)
        self.assertIn("allowed_arguments", message)
        self.assertNotIn("SHOULD-NOT-APPEAR", message)
        self.assertNotIn(secret, message)

    def test_long_names_are_truncated(self):
        data = policy_dict()
        data["tools"]["t" * 500] = {"capabilities": ["compute"], "parameters": {}}
        data["tools"]["t" * 500]["typo_field"] = 1
        message = self.reason(data)
        self.assertLessEqual(len(message), 200)


class DoctorSurfacingTests(unittest.TestCase):
    """Keep doctor's diagnostic code stable and put the specific reason in message."""

    def setUp(self):
        self.directory = temporary_directory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def write_policy(self, data):
        path = self.root / "policy.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_policy_invalid_carries_specific_reason(self):
        data = policy_dict()
        data["tools"]["convert_time"]["typo_field"] = 1
        report = doctor.check(self.write_policy(data))
        self.assertEqual(report["status"], "error")
        self.assertEqual(len(report["findings"]), 1)
        finding = report["findings"][0]
        self.assertEqual(finding["code"], "POLICY_INVALID")
        self.assertNotEqual(finding["message"], doctor.MESSAGES["POLICY_INVALID"])
        self.assertIn("typo_field", finding["message"])

    def test_sensitive_text_rejects_non_booleans_without_echoing_values(self):
        for value in (0, 1, None, "false", "private-value", [], {}):
            with self.subTest(value=value):
                data = policy_dict()
                data["tools"]["convert_time"]["sensitive_text"] = value
                report = doctor.check(self.write_policy(data))
                self.assertEqual(report["status"], "error")
                finding, = report["findings"]
                self.assertEqual((finding["code"], finding["tool"], finding["field"]),
                                 ("POLICY_INVALID", "convert_time", "sensitive_text"))
                self.assertNotIn("private-value", finding["message"])

    def test_unreadable_policy_keeps_generic_message_and_error_status(self):
        report = doctor.check(self.root / "absent.json")
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["findings"][0]["code"], "POLICY_INVALID")

    def test_cli_exit_code_stays_one(self):
        data = policy_dict(extra_field=1)
        with contextlib.redirect_stdout(io.StringIO()):
            code = doctor.main(["--policy", str(self.write_policy(data)), "--json"])
        self.assertEqual(code, 1)

    def test_incomplete_permissions_identify_the_first_setting_to_fix(self):
        file_tool = {"capabilities": ["read"], "parameters": {"path": "string"}, "path_fields": ["path"]}
        network = {"capabilities": ["network"], "parameters": {"url": "string"}, "url_fields": ["url"]}
        cases = (
            ({}, "capabilities", "实际"),
            ({"capabilities": []}, "capabilities", "实际"),
            ({"capabilities": ["read"]}, "path_fields", "roots"),
            ({"capabilities": ["write"], "roots": ["."]}, "path_fields", "路径参数"),
            (file_tool, "roots", "目录"),
            (dict(file_tool, capabilities=["write"], roots=[".."]), "roots", "workspace"),
            ({"capabilities": ["network"]}, "url_fields", "origins"),
            (dict(network, url_fields=[], origins=["https://private.invalid"]), "url_fields", "URL"),
            (network, "origins", "网络目标"),
            ({"capabilities": ["execute"]}, "allowed_arguments", "完整参数对象"),
            (dict(file_tool, required=[]), "path_fields", "required"),
            (dict(file_tool, parameters={"path": "number"}), "path_fields", "string"),
            (dict(network, required=[]), "url_fields", "required"),
            (dict(network, parameters={"url": "integer"}), "url_fields", "string"),
        )
        for spec, field, hint in cases:
            with self.subTest(spec=spec):
                report = doctor.check(self.write_policy(policy_dict(tools={"worker": spec})))
                self.assertEqual(report["status"], "error")
                finding, = report["findings"]
                self.assertEqual((finding["code"], finding["severity"]), ("POLICY_INVALID", "error"))
                self.assertEqual((finding.get("tool"), finding.get("field")), ("worker", field))
                self.assertIn(hint, finding["message"])

    def test_malformed_origins_keep_location_without_disclosing_values(self):
        for origin in ("https://private.invalid/path", "https://private.invalid:bad", "https://[private.invalid"):
            with self.subTest(origin=origin):
                spec = {"capabilities": ["network"], "parameters": {"target": "string"},
                        "url_fields": ["target"], "origins": [origin]}
                path = self.write_policy(policy_dict(tools={"send": spec}))
                with self.assertRaises(PolicyError):
                    Policy.load(path)
                report = doctor.check(path)
                finding, = report["findings"]
                self.assertEqual((finding["code"], finding.get("tool"), finding.get("field")),
                                 ("POLICY_INVALID", "send", "origins"))
                self.assertIn("https", finding["message"])
                self.assertNotIn("private.invalid", json.dumps(report))

    def test_cli_locates_invalid_policy_without_rewriting_or_echoing_private_inputs(self):
        name = "job\n\x1b" + "z" * 80 + "PRIVATE_TAIL"
        invalid = self.write_policy(policy_dict(tools={name: {
            "capabilities": ["read"], "path_fields": ["path"], "parameters": {"path": "string"},
            "roots": ["PRIVATE_DIRECTORY"], "allowed_arguments": [{"cmd": "PRIVATE_COMMAND"}],
        }}))
        valid = self.root / "valid.json"
        valid.write_text(json.dumps(BASE_POLICY), encoding="utf-8")
        inputs = {path: path.read_bytes() for path in (invalid, valid)}
        for role, candidate, baseline in (("candidate", invalid, valid), ("baseline", valid, invalid)):
            args = ["--policy", str(candidate), "--baseline", str(baseline)]
            if role == "candidate":
                # Skip catalog access when the candidate policy cannot be loaded.
                args += ["--catalog", str(self.root / "catalog.json")]
            for as_json in (True, False):
                stdout, stderr = io.StringIO(), io.StringIO()
                with self.subTest(role=role, as_json=as_json), mock.patch.object(
                    doctor, "read_catalog", side_effect=AssertionError("不应读取工具目录")
                ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    self.assertEqual(doctor.main(args + (["--json"] if as_json else [])), 1)
                    output = stdout.getvalue()
                    for private in ("PRIVATE_", self.root.name, "\x1b", "job\n"):
                        self.assertNotIn(private, output + stderr.getvalue())
                    if as_json:
                        report = json.loads(output)
                        self.assertEqual(report["comparison"]["status"], "not_compared")
                        finding, = report["findings"]
                        self.assertEqual((finding["code"], finding["policy_role"], finding.get("field")),
                                         ("POLICY_INVALID", role, "roots"))
                        self.assertTrue(finding["tool"].startswith("job") and finding["tool"].isprintable())
                        self.assertLessEqual(len(finding["tool"]), 33)
                    else:
                        self.assertIn("baseline policy" if role == "baseline" else "candidate policy", output)
                        self.assertIn("POLICY_INVALID", output)
                        self.assertIn('"roots"', output)
                        self.assertIn('"job', output)
                    for path, original in inputs.items():
                        self.assertEqual(path.read_bytes(), original)


class ProxyStartupTests(unittest.TestCase):
    """Report the specific reason when the proxy cannot start."""

    def test_proxy_reports_reason_and_exits_two(self):
        directory = temporary_directory()
        self.addCleanup(directory.cleanup)
        data = policy_dict()
        data["tools"]["convert_time"]["typo_field"] = 1
        path = Path(directory.name) / "policy.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        stderr = io.StringIO()
        argv = ["agent-immunity", "--policy", str(path), "--", "/bin/true"]
        with contextlib.redirect_stderr(stderr), mock.patch.object(sys, "argv", argv), \
                self.assertRaises(SystemExit) as caught:
            mcp_stdio.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("typo_field", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
