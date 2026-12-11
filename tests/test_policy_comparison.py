"""Check comparison direction, output boundaries and failure precedence through the offline CLI."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from agent_immunity import Policy, PolicyError
from agent_immunity.doctor import main
from tests.support import temporary_directory


PRIVATE_TOOL = "removed_private_tool_713"
PRIVATE_VALUE = "SYNTHETIC_PRIVATE_ARGUMENT_814"
PRIVATE_URL = "https://private-comparison.example.invalid"
PRIVATE_DIR = "private_docs_405"
SCOPE = ("added_tools_capabilities_roots_origins_execute_allowlist_checked_fields_"
         "parameters_state_transitions_and_limits")
NOT_COMPARED = [
    "output_untrusted: recorded as a taint tag and not used in policy decisions",
    "Tool descriptions and results: the policy does not interpret them and the proxy does not sanitize them",
    "Upstream behavior outside policy declarations: this check compares the two policies only",
]


def comparison(status):
    return {"scope": SCOPE, "status": status, "not_compared": NOT_COMPARED}


def file_tool(*capabilities, roots=(".",)):
    return {"capabilities": list(capabilities), "parameters": {"path": "string"},
            "path_fields": ["path"], "roots": list(roots)}


def network_tool(*origins, capabilities=("network",)):
    return {"capabilities": list(capabilities), "parameters": {"url": "string"},
            "url_fields": ["url"], "origins": list(origins)}


class PolicyComparisonTests(unittest.TestCase):
    def setUp(self):
        fixture = temporary_directory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.baseline = self.root / "installed" / "policy.json"
        self.candidate = self.root / "upgrade" / "policy.json"
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        for path in (self.baseline, self.candidate):
            path.parent.mkdir()

    def write_policy(self, path, tools, workspace="../workspace"):
        policy = {"version": 1, "workspace": workspace, "tools": tools}
        path.write_text(json.dumps(policy), encoding="utf-8")

    def invoke(self, *extra, compare=True, as_json=True):
        args = ["--policy", str(self.candidate)]
        if compare:
            args.extend(["--baseline", str(self.baseline)])
        if as_json:
            args.append("--json")
        stdout, stderr = io.StringIO(), io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(redirect_stdout(stdout))
            stack.enter_context(redirect_stderr(stderr))
            for target in ("socket.socket", "socket.getaddrinfo", "subprocess.Popen"):
                stack.enter_context(patch(target, side_effect=AssertionError("策略对比必须离线运行")))
            code = main(args + list(extra))
        for private in (PRIVATE_TOOL, PRIVATE_URL, PRIVATE_VALUE, PRIVATE_DIR, self.root.name,
                        ".invalid", "192.0.2.17", "51029"):
            self.assertNotIn(private, stdout.getvalue() + stderr.getvalue())
        return code, json.loads(stdout.getvalue()) if as_json else stdout.getvalue()

    def test_only_candidate_additions_are_reported_in_sorted_order(self):
        new_name = "a-new\nline\x1b"
        self.write_policy(self.baseline, {
            PRIVATE_TOOL: {"capabilities": ["compute"]},
            "storage": file_tool("compute", "read"),
        })
        self.write_policy(self.candidate, {
            "storage": file_tool("write", "read"),
            new_name: {"capabilities": ["network", "compute"], "parameters": {"url": "string"},
                       "url_fields": ["url"], "origins": [PRIVATE_URL]},
        })
        inputs = {path: path.read_bytes() for path in (self.baseline, self.candidate)}
        code, report = self.invoke()
        self.assertEqual((code, report["status"]), (2, "review"))
        self.assertEqual(report["comparison"], comparison("compared"))
        self.assertEqual(
            [(f["tool"], f["code"], f["capabilities"], f["severity"]) for f in report["findings"]],
            [(new_name, "POLICY_TOOL_ADDED", ["compute", "network"], "review"),
             ("storage", "POLICY_CAPABILITIES_ADDED", ["write"], "review")],
        )
        code, output = self.invoke(as_json=False)
        self.assertEqual(code, 2)
        self.assertIn(json.dumps(new_name), output)
        self.assertNotIn(new_name, output)
        for path, content in inputs.items():
            self.assertEqual(path.read_bytes(), content)

    def test_unchanged_reordered_reduced_or_removed_changes_pass(self):
        def execute_tool(*values):
            return {"capabilities": ["execute"], "parameters": {"value": "string"},
                    "allowed_arguments": [{"value": value} for value in values]}

        self.write_policy(self.baseline, {
            PRIVATE_TOOL: file_tool("write"), "ordered": file_tool("write", "read"),
            "unchanged": file_tool("read"), "reduce": file_tool("compute", "read"),
            "run": execute_tool("old", "kept"),
        })
        self.write_policy(self.candidate, {
            "ordered": file_tool("read", "write"), "unchanged": file_tool("read"),
            "reduce": file_tool("read"), "run": execute_tool("kept"),
        })
        code, report = self.invoke()
        self.assertEqual((code, report["status"], report["findings"]), (0, "pass", []))
        self.assertEqual(report["comparison"], comparison("compared"))
        code, single = self.invoke(compare=False)
        self.assertEqual(code, 0)
        self.assertEqual(single, {"schema_version": 1, "scope": "policy", "status": "pass",
                                  "registered_tools": 4, "hidden_tools": None, "findings": []})

    def test_removed_capability_can_leave_the_same_arguments_unchecked(self):
        (self.workspace / PRIVATE_DIR).mkdir()
        run = {"capabilities": ["execute", "compute"], "parameters": {"value": "string"},
               "allowed_arguments": [{"value": PRIVATE_VALUE}]}
        for capability, old, arguments in (
            ("read", file_tool("read", "compute", roots=[PRIVATE_DIR]), {"path": "outside.txt"}),
            ("write", file_tool("write", "compute", roots=[PRIVATE_DIR]), {"path": "outside.txt"}),
            ("network", network_tool(PRIVATE_URL, capabilities=("network", "compute")),
             {"url": "https://192.0.2.17:51029"}),
            ("execute", run, {"value": "other"}),
        ):
            with self.subTest(capability=capability):
                # Retain the tool and parameter signature while removing risky capabilities and their constraints.
                new = {"capabilities": ["compute"], "parameters": old["parameters"]}
                self.write_policy(self.baseline, {"worker": old})
                self.write_policy(self.candidate, {"worker": new})
                before, after = Policy.load(self.baseline), Policy.load(self.candidate)
                with self.assertRaises(PolicyError):
                    before.validate_arguments(before.tools["worker"], arguments)
                self.assertEqual(after.validate_arguments(after.tools["worker"], arguments), arguments)
                code, report = self.invoke()
                self.assertEqual((code, report["status"]), (2, "review"))
                expected = [("POLICY_CAPABILITIES_REMOVED", "worker", [capability], "review")]
                if capability in {"read", "write"}:
                    expected.append(("POLICY_PATH_FIELDS_REDUCED", "worker", None, "review"))
                elif capability == "network":
                    expected.append(("POLICY_URL_FIELDS_REDUCED", "worker", None, "review"))
                self.assertCountEqual([(f["code"], f["tool"], f.get("capabilities"), f["severity"])
                                       for f in report["findings"]], expected)
                code, output = self.invoke(as_json=False)
                self.assertEqual(code, 2)
                self.assertIn("POLICY_CAPABILITIES_REMOVED", output)

    def test_mixed_capability_changes_separate_additions_from_risky_removals(self):
        old = dict(file_tool("write", "compute", "read"), parameters={"path": "string", "url": "string"})
        # Retain path checks to isolate the capability change. Removing compute alone is not a risky capability change.
        new = dict(network_tool(PRIVATE_URL), parameters=old["parameters"], path_fields=["path"], roots=["."])
        self.write_policy(self.baseline, {"worker": old})
        self.write_policy(self.candidate, {"worker": new})
        code, report = self.invoke()
        self.assertEqual((code, report["status"]), (2, "review"))
        self.assertCountEqual([(f["code"], f.get("capabilities")) for f in report["findings"]], [
            ("POLICY_CAPABILITIES_ADDED", ["network"]),
            ("POLICY_CAPABILITIES_REMOVED", ["read", "write"]),
        ])

    def test_compute_only_tools_still_enforce_path_and_url_fields(self):
        (self.workspace / PRIVATE_DIR).mkdir()
        old = dict(file_tool("compute", roots=[PRIVATE_DIR]), parameters={"path": "string", "url": "string"},
                   url_fields=["url"], origins=[PRIVATE_URL])
        self.write_policy(self.baseline, {"worker": old})
        before = Policy.load(self.baseline)
        arguments = {"path": "outside.txt", "url": "https://192.0.2.17"}
        for allowed in ({"path": PRIVATE_DIR}, {"url": PRIVATE_URL}):
            with self.assertRaises(PolicyError):
                before.validate_arguments(before.tools["worker"], {**arguments, **allowed})
        for new, issues in (
            (dict(old, roots=["."], origins=[PRIVATE_URL, "https://192.0.2.17"]),
             [("POLICY_FILE_ROOTS_EXPANDED", None), ("POLICY_NETWORK_ORIGINS_EXPANDED", None)]),
            (dict(old, path_fields=[], url_fields=[]),
             [("POLICY_PATH_FIELDS_REDUCED", "path"), ("POLICY_URL_FIELDS_REDUCED", "url")]),
        ):
            with self.subTest(issues=issues):
                self.write_policy(self.candidate, {"worker": new})
                after = Policy.load(self.candidate)
                after.validate_arguments(after.tools["worker"], arguments)
                code, report = self.invoke()
                self.assertEqual((code, report["status"]), (2, "review"))
                self.assertCountEqual([(f["code"], f.get("field")) for f in report["findings"]], issues)
                for finding in report["findings"]:
                    self.assertNotIn("capabilities", finding)

    def test_added_execute_allowlist_entries_are_reported_as_a_count(self):
        # Only counts are public because allowlist entries can contain commands and paths.
        def execute_tool(*values):
            return {"capabilities": ["execute"], "parameters": {"value": "string"},
                    "allowed_arguments": [{"value": value} for value in values]}

        self.write_policy(self.baseline, {"run": execute_tool("old")})
        self.write_policy(self.candidate, {"run": execute_tool("old", PRIVATE_VALUE, "second")})
        code, report = self.invoke()
        self.assertEqual((code, report["status"]), (2, "review"))
        self.assertEqual([(f["code"], f["tool"], f["capabilities"], f["count"]) for f in report["findings"]],
                         [("POLICY_EXEC_ARGUMENTS_ADDED", "run", ["execute"], 2)])
        code, output = self.invoke(as_json=False)
        self.assertEqual(code, 2)
        self.assertIn("2 entries", output)

    def test_fields_that_lose_their_check_are_reported_only_while_still_accepted(self):
        base = {"capabilities": ["read", "write", "network"], "roots": ["."],
                "parameters": {"path": "string", "dest": "string", "url": "string", "callback": "string"},
                "required": ["path", "dest", "url", "callback"],
                "path_fields": ["path", "dest"], "url_fields": ["url", "callback"],
                "origins": [PRIVATE_URL], "sensitive_fields": ["dest"]}
        loosened = dict(base, path_fields=["path"], url_fields=["url"], sensitive_fields=[])
        dropped = {"capabilities": ["read", "write", "network"], "roots": ["."],
                   "parameters": {"path": "string", "url": "string"},
                   "path_fields": ["path"], "url_fields": ["url"], "origins": [PRIVATE_URL],
                   # sensitive_fields applies to result keys regardless of whether the corresponding parameters still exist.
                   "sensitive_fields": ["dest"]}
        for candidate, expected in (
            (loosened, [("POLICY_PATH_FIELDS_REDUCED", "dest", ["read", "write"]),
                        ("POLICY_URL_FIELDS_REDUCED", "callback", ["network"]),
                        ("POLICY_SENSITIVE_FIELDS_REDUCED", "dest", None)]),
            # Removing those parameters also removes both requirements; their path and URL checks need no separate findings.
            (dropped, [("POLICY_REQUIRED_REDUCED", "callback", None),
                       ("POLICY_REQUIRED_REDUCED", "dest", None)]),
        ):
            with self.subTest(candidate=sorted(candidate)):
                self.write_policy(self.baseline, {"docs": base})
                self.write_policy(self.candidate, {"docs": candidate})
                code, report = self.invoke()
                self.assertEqual(code, 2 if expected else 0)
                self.assertEqual([(f["code"], f.get("field"), f.get("capabilities")) for f in report["findings"]],
                                 expected)

    def test_parameter_shape_changes_are_reported(self):
        def tool(parameters, required):
            return {"capabilities": ["compute"], "parameters": parameters, "required": required}

        for old, old_required, new, new_required, expected in (
            ({"count": "integer"}, ["count"],
             {"count": "integer", "mode": "string"}, ["count"], [("POLICY_PARAMETER_ADDED", "mode")]),
            ({"count": "integer"}, ["count"],
             {"count": "number"}, ["count"], [("POLICY_PARAMETER_TYPE_CHANGED", "count")]),
            # Restricting number to integer narrows the accepted set.
            ({"count": "number"}, ["count"],
             {"count": "integer"}, ["count"], []),
            ({"count": "integer", "mode": "string"}, ["count", "mode"],
             {"count": "integer", "mode": "string"}, ["count"], [("POLICY_REQUIRED_REDUCED", "mode")]),
            # Removing an optional parameter cannot admit calls previously rejected for omitting it.
            ({"count": "integer", "mode": "string"}, ["count"],
             {"count": "integer"}, ["count"], []),
        ):
            with self.subTest(old=old, new=new):
                self.write_policy(self.baseline, {"calc": tool(old, old_required)})
                self.write_policy(self.candidate, {"calc": tool(new, new_required)})
                code, report = self.invoke()
                self.assertEqual(code, 2 if expected else 0)
                self.assertEqual([(f["code"], f.get("field")) for f in report["findings"]], expected)

    def test_deleting_required_parameter_allows_a_previously_rejected_call(self):
        # With no explicit required list, all declared parameters are required.
        old = {"capabilities": ["compute"], "parameters": {"count": "integer", "mode": "string"}}
        new = dict(old, parameters={"count": "integer"})
        self.write_policy(self.baseline, {"calc": old})
        self.write_policy(self.candidate, {"calc": new})
        before, after = Policy.load(self.baseline), Policy.load(self.candidate)
        arguments = {"count": 1}
        with self.assertRaises(PolicyError):
            before.validate_arguments(before.tools["calc"], arguments)
        self.assertEqual(after.validate_arguments(after.tools["calc"], arguments), arguments)
        code, report = self.invoke()
        self.assertEqual((code, report["status"]), (2, "review"))
        self.assertEqual([(f["code"], f["tool"], f["field"], f["severity"]) for f in report["findings"]],
                         [("POLICY_REQUIRED_REDUCED", "calc", "mode", "review")])

    def test_state_and_transition_loosening_are_reported(self):
        def write(path, tools, transitions):
            policy = {"version": 1, "workspace": "../workspace", "tools": tools, "transitions": transitions}
            path.write_text(json.dumps(policy), encoding="utf-8")

        gated = {"capabilities": ["compute"], "state": "gate"}
        opened = {"capabilities": ["compute"], "state": "open"}
        both = {"docs": gated, "other": opened}
        cases = (
            # The baseline restricts START to gate; an empty candidate table allows all transitions.
            (both, {"START": ["gate"]}, both, {}, ["POLICY_TRANSITIONS_EXPANDED"]),
            # The candidate adds a transition target for an existing state.
            (both, {"START": ["gate"]}, both, {"START": ["gate", "open"]}, ["POLICY_TRANSITIONS_EXPANDED"]),
            # Remapping a state can admit a call from a state the baseline forbids.
            (both, {"START": ["gate"]}, {"docs": opened, "other": opened}, {"START": ["open"]},
             ["POLICY_STATE_CHANGED", "POLICY_TRANSITIONS_EXPANDED"]),
            # An empty baseline table is unrestricted; adding a table or changing state names cannot expand access.
            (both, {}, {"docs": opened, "other": opened}, {"START": ["open"]}, []),
            # Removing a transition target narrows access.
            (both, {"START": ["gate"], "gate": ["gate"]}, both, {"START": ["gate"]}, []),
        )
        for old_tools, old_transitions, new_tools, new_transitions, expected in cases:
            with self.subTest(old=old_transitions, new=new_transitions):
                write(self.baseline, old_tools, old_transitions)
                write(self.candidate, new_tools, new_transitions)
                code, report = self.invoke()
                self.assertEqual(code, 2 if expected else 0)
                self.assertEqual([f["code"] for f in report["findings"]], expected)

    def test_raised_limits_are_reported_by_name(self):
        def write(path, **limits):
            policy = {"version": 1, "workspace": "../workspace",
                      "tools": {"calc": {"capabilities": ["compute"]}}}
            policy.update(limits)
            path.write_text(json.dumps(policy), encoding="utf-8")

        write(self.baseline)
        write(self.candidate, max_bytes=524288, max_secrets=256)
        code, report = self.invoke()
        self.assertEqual((code, report["status"]), (2, "review"))
        self.assertEqual([(f["code"], f["field"]) for f in report["findings"]],
                         [("POLICY_LIMITS_RAISED", "max_bytes"), ("POLICY_LIMITS_RAISED", "max_secrets")])
        # The same or lower limit does not generate a finding.
        write(self.candidate, max_bytes=1024, max_secrets=8, max_events=16)
        code, report = self.invoke()
        self.assertEqual((code, report["findings"]), (0, []))
        # max_events controls retained history. Decisions do not consult it.
        write(self.candidate, max_events=4096)
        code, report = self.invoke()
        self.assertEqual((code, report["findings"]), (0, []))

    def test_sensitive_text_and_text_field_are_distinct_protections(self):
        enabled = {"sensitive_text": True}
        by_key = {"sensitive_fields": ["text"]}
        disabled = [("POLICY_SENSITIVE_TEXT_DISABLED", "sensitive_text")]
        for old, new, expected in (
            (enabled, {}, disabled),
            (enabled, {"sensitive_text": False}, disabled),
            (enabled, by_key, disabled),
            (by_key, enabled, [("POLICY_SENSITIVE_FIELDS_REDUCED", "text")]),
            (enabled, enabled, []),
            ({}, enabled, []),
            ({"sensitive_text": False}, {}, []),
        ):
            with self.subTest(old=old, new=new):
                self.write_policy(self.baseline, {"docs": {"capabilities": ["compute"], **old}})
                self.write_policy(self.candidate, {"docs": {"capabilities": ["compute"], **new}})
                code, report = self.invoke()
                self.assertEqual(code, 2 if expected else 0)
                self.assertEqual([(f["code"], f.get("field")) for f in report["findings"]], expected)

    def test_sensitive_text_roots_compare_coverage_without_exposing_paths(self):
        child, sibling = PRIVATE_DIR + "/child", PRIVATE_DIR + "-archive"
        for name in (child, sibling):
            (self.workspace / name).mkdir(parents=True)
        enabled = {"sensitive_text": True}
        partial = {"sensitive_text_roots": [PRIVATE_DIR]}
        full = {"sensitive_text_roots": ["."]}
        narrow = {"sensitive_text_roots": [child]}
        reduced = [("POLICY_SENSITIVE_TEXT_ROOTS_REDUCED", "sensitive_text_roots")]
        disabled = [("POLICY_SENSITIVE_TEXT_DISABLED", "sensitive_text")]
        for old, new, expected in (
            (enabled, partial, disabled),
            (enabled, full, []),
            (partial, enabled, []),
            (partial, full, []),
            (partial, partial, []),
            (partial, {}, reduced),
            (partial, narrow, reduced),
            (partial, {"sensitive_text_roots": [sibling]}, reduced),
            (narrow, partial, []),
            ({"sensitive_text_roots": [child, sibling]}, partial, reduced),
            ({"sensitive_text_roots": [child, sibling]}, {"sensitive_text_roots": [sibling, PRIVATE_DIR]}, []),
        ):
            with self.subTest(old=old, new=new):
                self.write_policy(self.baseline, {"docs": {**file_tool("read"), **old}})
                self.write_policy(self.candidate, {"docs": {**file_tool("read"), **new}})
                code, report = self.invoke()
                self.assertEqual(code, 2 if expected else 0)
                self.assertEqual([(f["code"], f.get("field")) for f in report["findings"]], expected)
                if expected:
                    code, output = self.invoke(as_json=False)
                    self.assertEqual(code, 2)
                    self.assertIn(expected[0][0], output)

    def test_sensitive_text_roots_compare_all_trigger_fields(self):
        (self.workspace / PRIVATE_DIR).mkdir()

        def tool(fields):
            return {**file_tool("read"), "parameters": {"left": "string", "right": "string"},
                    "path_fields": fields, "sensitive_text_roots": [PRIVATE_DIR]}

        for old, new, reduced in (
            (["left", "right"], ["right"], True),
            (["left"], ["right"], True),
            (["left"], ["right", "left"], False),
            (["left", "right"], ["right", "left"], False),
        ):
            with self.subTest(old=old, new=new):
                self.write_policy(self.baseline, {"docs": tool(old)})
                self.write_policy(self.candidate, {"docs": tool(new)})
                code, report = self.invoke()
                self.assertEqual(code, 2 if reduced else 0)
                self.assertCountEqual([f["code"] for f in report["findings"]],
                                      ["POLICY_PATH_FIELDS_REDUCED", "POLICY_SENSITIVE_TEXT_ROOTS_REDUCED"]
                                      if reduced else [])

        self.write_policy(self.baseline, {"docs": tool(["left", "right"])})
        candidate = tool(["right"])
        del candidate["parameters"]["left"]
        self.write_policy(self.candidate, {"docs": candidate})
        code, report = self.invoke()
        self.assertEqual(code, 2)
        self.assertCountEqual([f["code"] for f in report["findings"]],
                              ["POLICY_REQUIRED_REDUCED", "POLICY_SENSITIVE_TEXT_ROOTS_REDUCED"])

    def test_sensitive_fields_already_tracked_at_runtime_are_not_reported(self):
        def tool(fields):
            return {"capabilities": ["compute"], "sensitive_fields": fields}

        for old, new, expected in (
            # Built-in names remain tracked when removed from the policy.
            (["api_key", "password"], [], []),
            # Names are matched in lowercase, so changing case preserves behavior.
            (["Custom_Tok"], ["custom_tok"], []),
            (["dest"], ["dest"], []),
            # Report names that actually lose tracking.
            (["dest"], [], [("POLICY_SENSITIVE_FIELDS_REDUCED", "dest")]),
            (["dest", "api_key"], ["api_key"], [("POLICY_SENSITIVE_FIELDS_REDUCED", "dest")]),
        ):
            with self.subTest(old=old, new=new):
                self.write_policy(self.baseline, {"docs": tool(old)})
                self.write_policy(self.candidate, {"docs": tool(new)})
                code, report = self.invoke()
                self.assertEqual(code, 2 if expected else 0)
                self.assertEqual([(f["code"], f.get("field")) for f in report["findings"]], expected)

    def test_expansion_compares_directory_trees_for_each_retained_file_capability(self):
        child = PRIVATE_DIR + "/child"
        sibling = PRIVATE_DIR + "-archive"
        for name in (child, sibling):
            (self.workspace / name).mkdir(parents=True)
        for old, new, expanded in (
            ([child], [PRIVATE_DIR], True),
            ([PRIVATE_DIR], [child, sibling], True),
            ([child, sibling], [PRIVATE_DIR, "."], True),
            ([PRIVATE_DIR, sibling], [sibling, child], False),
            ([PRIVATE_DIR], [child, PRIVATE_DIR], False),
        ):
            with self.subTest(old=old, new=new):
                self.write_policy(self.baseline, {"docs": file_tool("compute", "read", "write", roots=old)})
                self.write_policy(self.candidate, {"docs": file_tool("write", "compute", "read", roots=new)})
                code, report = self.invoke()
                self.assertEqual((code, report["status"]), (2, "review") if expanded else (0, "pass"))
                self.assertEqual([(f["code"], f["tool"], f["capabilities"]) for f in report["findings"]],
                                 [("POLICY_FILE_ROOTS_EXPANDED", "docs", ["read", "write"])] if expanded else [])
                if expanded:
                    code, output = self.invoke(as_json=False)
                    self.assertEqual(code, 2)
                    self.assertIn("POLICY_FILE_ROOTS_EXPANDED", output)

    def test_directory_alias_and_its_target_cover_the_same_files(self):
        target = self.workspace / PRIVATE_DIR
        target.mkdir()
        alias = self.workspace / "local-alias"
        try:
            alias.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前宿主不允许创建符号链接")
        self.write_policy(self.baseline, {"docs": file_tool("read", roots=[target.name])})
        self.write_policy(self.candidate, {"docs": file_tool("read", roots=[alias.name])})
        code, report = self.invoke()
        self.assertEqual((code, report["status"], report["findings"]), (0, "pass", []))

    def test_identical_relative_roots_in_different_workspaces_require_review(self):
        for path in (self.baseline, self.candidate):
            (path.parent / PRIVATE_DIR).mkdir()
            self.write_policy(path, {"docs": file_tool("write")}, workspace=PRIVATE_DIR)
        catalog = self.root / "catalog.json"
        catalog.write_text('{"tools":[]}', encoding="utf-8")
        code, report = self.invoke("--catalog", str(catalog))
        self.assertEqual((code, report["status"]), (1, "error"))
        self.assertEqual([(f["code"], f["severity"], f.get("capabilities")) for f in report["findings"]],
                         [("POLICY_FILE_ROOTS_EXPANDED", "review", ["write"]), ("TOOL_MISSING", "error", None)])

    def test_new_file_capabilities_are_separate_from_changes_to_retained_roots(self):
        (self.workspace / PRIVATE_DIR).mkdir()
        self.write_policy(self.baseline, {
            "docs": file_tool("read", roots=[PRIVATE_DIR]), "worker": {"capabilities": ["compute"]},
        })
        self.write_policy(self.candidate, {
            "docs": file_tool("read", "write"), "worker": file_tool("compute", "read"),
            "new": file_tool("write"),
        })
        code, report = self.invoke()
        self.assertEqual((code, report["status"]), (2, "review"))
        self.assertCountEqual([(f["code"], f["tool"], f.get("capabilities")) for f in report["findings"]], [
            ("POLICY_CAPABILITIES_ADDED", "docs", ["write"]), ("POLICY_FILE_ROOTS_EXPANDED", "docs", ["read"]),
            ("POLICY_CAPABILITIES_ADDED", "worker", ["read"]), ("POLICY_PARAMETER_ADDED", "worker", None),
            ("POLICY_TOOL_ADDED", "new", ["write"]),
        ])

    def test_network_comparison_uses_runtime_origin_identity(self):
        ip = "https://192.0.2.17"
        host = "https://bücher.example.invalid"
        for old, new, expanded in (
            ([host], [host, ip, PRIVATE_URL], True),
            ([host], [ip], True),
            ([ip], ["http://192.0.2.17:443"], True),
            ([ip], [ip + ":51029"], True),
            ([host, ip], [host], False),
            ([host, ip], [ip, "https://XN--BCHER-KVA.EXAMPLE.INVALID:443/"], False),
        ):
            with self.subTest(old=old, new=new):
                self.write_policy(self.baseline, {"fetch": network_tool(*old)})
                self.write_policy(self.candidate, {"fetch": network_tool(*new)})
                code, report = self.invoke()
                self.assertEqual((code, report["status"]), (2, "review") if expanded else (0, "pass"))
                self.assertEqual([(f["code"], f["tool"], f["capabilities"], f["severity"]) for f in report["findings"]],
                                 [("POLICY_NETWORK_ORIGINS_EXPANDED", "fetch", ["network"], "review")] if expanded else [])
                if expanded:
                    code, output = self.invoke(as_json=False)
                    self.assertEqual(code, 2)
                    self.assertIn("POLICY_NETWORK_ORIGINS_EXPANDED", output)

    def test_only_retained_url_fields_get_an_origin_finding(self):
        ip = "https://192.0.2.17:51029"
        self.write_policy(self.baseline, {
            "fetch": network_tool(PRIVATE_URL), "worker": {"capabilities": ["compute"]},
            "parse": network_tool(PRIVATE_URL, capabilities=("compute",)),
        })
        self.write_policy(self.candidate, {
            "fetch": network_tool(ip), "worker": network_tool(ip, capabilities=("compute", "network")),
            "new": network_tool(ip), "parse": network_tool(ip, capabilities=("compute",)),
        })
        catalog = self.root / "catalog.json"
        catalog.write_text('{"tools":[]}', encoding="utf-8")
        code, report = self.invoke("--catalog", str(catalog))
        self.assertEqual((code, report["status"]), (1, "error"))
        self.assertCountEqual([(f["code"], f["tool"], f.get("capabilities")) for f in report["findings"]
                               if f["severity"] == "review"], [
            ("POLICY_NETWORK_ORIGINS_EXPANDED", "fetch", ["network"]),
            ("POLICY_NETWORK_ORIGINS_EXPANDED", "parse", None),
            ("POLICY_CAPABILITIES_ADDED", "worker", ["network"]),
            ("POLICY_PARAMETER_ADDED", "worker", None),
            ("POLICY_TOOL_ADDED", "new", ["network"]),
        ])
        self.assertIn("TOOL_MISSING", [f["code"] for f in report["findings"]])

    def test_unreadable_or_unsupported_policy_identifies_its_role_without_partial_diff(self):
        malformed = b'{"tools":'
        unsupported = json.dumps({"version": 2, PRIVATE_VALUE: True}).encode()
        for candidate, baseline, role, issue in (
            (None, malformed, "baseline", "POLICY_INVALID"),
            (None, unsupported, "baseline", "POLICY_VERSION_UNSUPPORTED"),
            (malformed, None, "candidate", "POLICY_INVALID"),
            (unsupported, malformed, "candidate", "POLICY_VERSION_UNSUPPORTED"),
        ):
            with self.subTest(role=role, issue=issue):
                self.write_policy(self.candidate, {"new": {"capabilities": ["compute"]}})
                self.write_policy(self.baseline, {})
                for path, data in ((self.candidate, candidate), (self.baseline, baseline)):
                    if data is not None:
                        path.write_bytes(data)
                code, report = self.invoke()
                self.assertEqual((code, report["status"]), (1, "error"))
                self.assertEqual(report["comparison"], comparison("not_compared"))
                self.assertEqual([(f["code"], f["policy_role"], f["severity"]) for f in report["findings"]],
                                 [(issue, role, "error")])

    def test_invalid_baseline_preserves_catalog_findings_for_valid_candidate(self):
        self.write_policy(self.candidate, {"lookup": {"capabilities": ["compute"]}})
        self.baseline.write_text("{}", encoding="utf-8")
        catalog = self.root / "catalog.json"
        catalog.write_text('{"tools":[]}', encoding="utf-8")
        code, report = self.invoke("--catalog", str(catalog))
        self.assertEqual((code, report["status"]), (1, "error"))
        self.assertEqual(report["comparison"], comparison("not_compared"))
        self.assertEqual({f["code"] for f in report["findings"]}, {"POLICY_INVALID", "TOOL_MISSING"})
        for finding in report["findings"]:
            self.assertEqual(finding["severity"], "error")
            if finding["code"] == "POLICY_INVALID":
                self.assertEqual(finding["policy_role"], "baseline")
            else:
                self.assertEqual(finding["tool"], "lookup")

    def test_candidate_static_and_catalog_errors_take_priority_over_additions(self):
        self.write_policy(self.baseline, {})
        self.write_policy(self.candidate, {"run": {
            "capabilities": ["execute"], "parameters": {"count": "integer"},
            "allowed_arguments": [{"count": PRIVATE_VALUE}],
        }})
        catalog = self.root / "catalog.json"
        catalog.write_text('{"tools":[]}', encoding="utf-8")
        code, report = self.invoke("--catalog", str(catalog))
        self.assertEqual((code, report["status"]), (1, "error"))
        self.assertEqual(report["comparison"], comparison("compared"))
        self.assertEqual({(f["code"], f["severity"]) for f in report["findings"]},
                         {("EXEC_ARGUMENTS_INVALID", "error"), ("TOOL_MISSING", "error"),
                          ("POLICY_TOOL_ADDED", "review")})
