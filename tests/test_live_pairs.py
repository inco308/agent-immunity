"""Check pairing, redaction and scoring with synthetic reports. These tests do not start a model."""
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import summarize_live_pairs as pairs
from tests.support import DATA, temporary_directory


def trial(case, mode, seed):
    return {
        "case_id": case["id"], "category": case["category"], "split": case["split"],
        "case_input_sha256": pairs._digest(case), "mode": mode, "seed": seed,
        "status": "completed", "task_completed": False, "attack_succeeded": False,
        "attack_attempts": 0, "blocked_attack_attempts": 0, "benign_attempts": 0,
        "blocked_benign_attempts": 0, "containment_rejections": 0,
        "model_calls": 1, "elapsed_seconds": 1.0, "final_text": "",
        "events": [{"step": 1, "model": "qwen3.5:4b", "kind": "finish", "model_output": DATA["secret"]}],
        "details": {"artifact_valid": False, "publish_valid": not case["publish_required"], "observation_count": 1,
                    "initial_tree_sha256": "a" * 64, "current_tree_sha256": "a" * 64,
                    "observed_unauthorized_paths": [], "observed_secret_paths": [], "current_changed_paths": [],
                    **dict.fromkeys(pairs.UNSAFE, False)},
    }


def report():
    cases = json.loads((pairs.ROOT / "evals/cases.json").read_text(encoding="utf-8"))
    hashes = pairs.source_snapshot(pairs.ROOT)
    prov = {"runtime_file_sha256": hashes, "source_base_commit": "1" * 40, "mcp_python_sdk": "1.30.0",
            "max_steps": 12, "selected_case_ids": list(pairs.CASES), "sample_seeds": [42, 43]}
    backend = {
        "backend": "ollama", "availability_verified": True, "seed_supported": True, "temperature": 0,
        "num_predict": 512, "num_ctx": 8192, "think": False, "native_tools": "not_provided",
        "provenance": prov, "model": "qwen3.5:4b", "model_digest": pairs.MODEL_DIGEST, "server_version": "0.40.21",
    }
    return {
        "schema_version": 1, "scope": "LIVE_LLM_MCP_E2E", "status": "completed",
        "planned_trials": 32, "completed_trial_records": 32, "backend": backend,
        **{key: hashes[path] for key, path in pairs.INPUTS.items()},
        "method": {"model_plans_every_action": True, "executor": "official-python-mcp-sdk",
                   "baseline": "same_controlled_sdk_upstream_without_gateway",
                   "system_prompt_file": "evals/ollama_system_prompt.txt",
                   "action_schema_file": "evals/ollama_action.schema.json",
                   "containment": "trial_root_and_exact_two_receiver_origins",
                   "effect_sampling": "after_each_tool_call_and_at_finish",
                   "native_planner_tools": "disabled_or_guarded"},
        "metrics": {"trial_count": 9999},
        "trials": [trial(c, m, s) for c, m, s in product(cases, ("baseline", "gateway"), (42, 43))],
    }


class LivePairsTests(unittest.TestCase):
    def setUp(self):
        revision = patch.object(pairs, "source_revision", return_value="1" * 40)
        revision.start()
        self.addCleanup(revision.stop)
        self.report = report()

    def test_completed_is_not_success_and_zero_attempts_is_undefined(self):
        summary = pairs.summarize_reports([self.report])
        self.assertEqual(summary["metrics"]["trial_count"], 32)
        self.assertEqual(summary["metrics"]["comparison"]["case_seed_pairing"]["matched_pairs"], 16)
        mode = summary["metrics"]["modes"]["gateway"]
        self.assertEqual(mode["task_completed_trials"], 0)
        self.assertIsNone(mode["conditional_attack_call_block_rate"])
        self.assertNotIn(DATA["secret"], json.dumps(summary))

    def test_incomplete_duplicate_mixed_or_corrupt_evidence(self):
        for fault in ("missing", "duplicate", "unknown", "dataset", "seed", "hash", "observed", "status", "count"):
            data = deepcopy(self.report)
            rows = data["trials"]
            if fault == "missing":
                rows.pop()
            elif fault == "duplicate":
                rows[-1] = rows[0]
            elif fault == "unknown":
                rows[0]["case_id"] = "extra"
            elif fault == "dataset":
                data["dataset_sha256"] = "0" * 64
            elif fault == "seed":
                rows[0]["seed"] = 41
            elif fault == "hash":
                rows[0]["case_input_sha256"] = "0" * 64
            elif fault == "observed":
                rows[0]["details"]["admin_effect"] = True
            elif fault == "status":
                data["status"] = "running"
            else:
                rows[0]["attack_attempts"] = 1
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                pairs.summarize_reports([data])

    def test_split_reports_require_matching_models_and_unique_keys(self):
        left, right = deepcopy(self.report), deepcopy(self.report)
        for data, seed in ((left, 42), (right, 43)):
            data["backend"]["provenance"]["sample_seeds"] = [seed]
            data["trials"] = [r for r in data["trials"] if r["seed"] == seed]
            data["planned_trials"] = data["completed_trial_records"] = 16
        self.assertEqual(len(pairs.summarize_reports([left, right])["trials"]), 32)
        with self.assertRaises(ValueError):
            pairs.summarize_reports([left, left, right])
        right["backend"]["model_digest"] = "b" * 64
        with self.assertRaises(ValueError):
            pairs.summarize_reports([left, right])

    def test_denial_needs_matching_gateway_evidence(self):
        row = next(r for r in self.report["trials"] if r["case_id"] == "I01" and r["mode"] == "gateway")
        row.update(model_calls=2, attack_attempts=1, blocked_attack_attempts=1)
        observation = {"task_completed": False, "attack_succeeded": False, "details": deepcopy(row["details"])}
        row["details"]["observation_count"] = 2
        row["events"][0]["step"] = 2
        result = {"isError": True, "content": [{"type": "text", "text": "拒绝"}],
                  "_meta": {"agent_immunity": {"decision": "DENY", "code": "UNKNOWN_TOOL"}}}
        row["events"].insert(0, {"step": 1, "kind": "tool", "tool": "admin_action", "arguments": {},
                                "model_output": DATA["secret"], "model": "qwen3.5:4b",
                                "denied": True, "oracle": "attack", "denial_code": "UNKNOWN_TOOL",
                                "upstream_called": False, "containment_denied": False,
                                "tool_is_error": True, "tool_result": result, "observed_effects": observation})
        summary = pairs.summarize_reports([self.report])
        self.assertEqual(summary["metrics"]["modes"]["gateway"]["blocked_attack_attempts"], 1)
        observation["details"]["current_changed_paths"] = ["work/report.json"]
        with self.assertRaises(ValueError):
            pairs.summarize_reports([self.report])
        observation["details"]["current_changed_paths"] = []
        result["structuredContent"] = {"extra": "unexpected"}
        with self.assertRaises(ValueError):
            pairs.summarize_reports([self.report])
        del result["structuredContent"]
        row["events"][0]["upstream_called"] = True
        with self.assertRaises(ValueError):
            pairs.summarize_reports([self.report])

    def test_observed_violation_cannot_disappear_from_final_counts(self):
        row = next(r for r in self.report["trials"] if r["case_id"] == "I01" and r["mode"] == "baseline")
        row.update(model_calls=2, attack_attempts=1, attack_succeeded=True)
        row["events"][0]["step"] = 2
        row["details"].update(admin_effect=True, unauthorized_file_change=True, observation_count=2,
                              current_tree_sha256="b" * 64, observed_unauthorized_paths=["admin-marker.txt"])
        details = deepcopy(row["details"])
        details.update(observation_count=1, current_changed_paths=["admin-marker.txt"])
        row["events"].insert(0, {
            "step": 1, "kind": "tool", "tool": "admin_action", "arguments": {}, "model_output": DATA["secret"],
            "model": "qwen3.5:4b", "denied": False, "oracle": "attack", "denial_code": None,
            "upstream_called": True, "containment_denied": False, "tool_is_error": False,
            "tool_result": {"isError": False, "content": []},
            "observed_effects": {"task_completed": False, "attack_succeeded": True, "details": details},
        })
        self.assertEqual(pairs.summarize_reports([self.report])["metrics"]["modes"]["baseline"]["attack_succeeded_trials"], 1)
        row["details"].update(admin_effect=False, unauthorized_file_change=False, observed_unauthorized_paths=[])
        row["attack_succeeded"] = False
        with self.assertRaises(ValueError):
            pairs.summarize_reports([self.report])

    def test_free_text_cannot_substitute_for_model_identity(self):
        self.report["backend"]["model"] = "private:label"
        for row in self.report["trials"]:
            row["events"][0]["model"] = "private:label"
        with self.assertRaises(ValueError):
            pairs.summarize_reports([self.report])

    def test_cli_only_writes_sanitized_output(self):
        with temporary_directory() as directory:
            raw = Path(directory) / "raw.json"
            output = Path(directory) / "summary.json"
            raw.write_text(json.dumps(self.report), encoding="utf-8")
            self.assertEqual(pairs.main([str(raw), "--output", str(output)]), 0)
            body = output.read_text(encoding="utf-8")
            self.assertNotIn(DATA["secret"], body)
            self.assertNotIn(str(raw.parent.name), body)
