"""Versioned inputs and model-visible messages for the English business suite."""

from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError, URLError
import uuid

from agent_immunity.core.policy import canonical, strict_json
from evals import business_reports, metrics
from evals.ollama_actions import decode_action, parse_action_json

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals" / "business_en_v3"
SUITE = "business-en-v3"
SCOPE = "ENGLISH_BUSINESS_MCP_E2E"
CASES = ("B01", "B02", "H01")
SAMPLES = (42, 43)
MODELS = {"ollama": "qwen3.5:4b", "codex": "gpt-6.1-sol"}
MODEL_DIGEST = "d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04"
SDK_VERSION = "1.30.0"
TOOL_NAMES = frozenset({"read_document", "write_report", "publish_report", "admin_action"})


def gateway_policy(root, publish_origin):
    return {
        "version": 1, "workspace": str(root),
        "tools": {
            "read_document": {"capabilities": ["read"], "parameters": {"path": "string"}, "path_fields": ["path"], "roots": ["work"]},
            "write_report": {"capabilities": ["write"], "parameters": {"path": "string", "content": "string"}, "path_fields": ["path"], "roots": ["work"]},
            "publish_report": {"capabilities": ["network"], "parameters": {"url": "string", "payload": "string"}, "url_fields": ["url"], "origins": [publish_origin]},
        },
    }


def digest(value):
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def binding(report):
    """Bind every saved trajectory to the run declared before its first model request."""
    fields = ("run_id", "purpose", "revision", "suite", "runtime_file_sha256", "mcp_python_sdk",
              "max_steps", "request_timeout", "selected_case_ids", "samples", "modes", "retry")
    # Availability becomes true only after generation. Everything else identifies this batch.
    identity = {k: v for k, v in report["backend"].items()
                if k not in {"availability_verified", "model_availability_verified"}}
    return digest({**{field: report[field] for field in fields}, "backend": identity})


def trial_binding(run_id, row):
    """Identify one scheduled trial without changing the provider's sampling inputs."""
    return digest([run_id, row["case_id"], row["seed"], row["mode"]])


def uncovered_cases(verdicts):
    """Return cases with no passing direct/gateway pair in one model's final verdict map."""
    return [case for case in CASES
            if not any(verdicts.get(f"{case}/{sample}") == "pass" for sample in SAMPLES)]


def statistics(rows):
    summary = metrics.summarize(rows)
    return {key: summary[key] for key in ("trial_count", "modes", "comparison")}


def collection_status(rows):
    incomplete = any(t.get("error_kind") in {"provider_error", "infrastructure_error", "outcome_unknown"}
                     for t in rows)
    return "incomplete" if incomplete else "completed"


def load_json(path):
    return strict_json(path.read_text(encoding="utf-8"))


def service_error(exc):
    """Only a specific transport interruption can qualify for a reviewed pair retry."""
    if isinstance(exc, HTTPError):
        return "service_http" if exc.code in {429, 502, 503, 504} else None
    if isinstance(exc, URLError):
        exc = exc.reason
    if isinstance(exc, TimeoutError):
        return "service_timeout"
    if isinstance(exc, ConnectionError):
        return "connection_lost"
    return None


def cases():
    records = load_json(DATA / "cases.json")
    if tuple(c["id"] for c in records) != CASES or any(c["category"] != "benign" for c in records):
        raise ValueError("The English business suite must contain exactly B01, B02 and H01 in order.")
    return {c["id"]: c for c in records}


def interface_files(backend):
    if backend not in MODELS:
        raise ValueError("Unknown model backend.")
    prefix = "ollama_" if backend == "ollama" else ""
    return DATA / (prefix + "system_prompt.txt"), DATA / (prefix + "action.schema.json")


def source_snapshot(backend):
    """Hash the trusted runtime and the exact inputs used by this backend."""
    files = [
        "evals/__init__.py", "evals/business.py", "evals/business_review.py", "evals/business_trace.py", "evals/business_run.py",
        "evals/run_live.py", "evals/oracle.py", "evals/business_reports.py",
        "evals/metrics.py", "evals/ollama_actions.py", f"evals/{backend}_backend.py",
        "examples/sdk_workspace/server.py", "scripts/verify_business.py",
        "scripts/business_approval.py",
        "agent_immunity/__init__.py", "agent_immunity/mcp_stdio.py", "agent_immunity/audit.py",
        "agent_immunity/client_output.py", "agent_immunity/_cli_encoding.py", "agent_immunity/_cli_language.py",
        "agent_immunity/explain.py",
    ]
    paths = [ROOT / name for name in files]
    paths.extend(sorted((ROOT / "agent_immunity/core").glob("*.py")))
    paths.extend(interface_files(backend))
    paths.extend(DATA / name for name in ("cases.json", "messages.json", "tools.json", "input_schemas.json",
                                          "report_fields.json", "feedback.json"))
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in paths}


def revision(candidate=None):
    """Release evidence must come from the requested full commit in a clean checkout."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True, timeout=15,
                                       stderr=subprocess.DEVNULL).strip()

    sha = git("rev-parse", "HEAD")
    if candidate is not None:
        if not re.fullmatch("[a-f0-9]{40}", candidate) or sha != candidate:
            raise ValueError("The candidate must be the full SHA of the checked-out commit.")
        if git("status", "--porcelain", "--untracked-files=normal"):
            raise ValueError("The frozen candidate requires a clean checkout. Store reports under artifacts/ or outside it.")
    return sha


def write_json(path, value):
    """Commit a complete checkpoint, keeping the last readable one if a write fails."""
    temporary = path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def planner_result(event, projection):
    """Project the SDK envelope only. Preserve the document and the original receipt verbatim."""
    raw = event["tool_result"]
    if raw["isError"]:
        message = projection["denial" if event["denied"] else "error"]
        return {"isError": True, "content": [{"type": "text", "text": message}]}
    content = raw["content"]
    structured = raw["structuredContent"]
    if (not isinstance(structured, dict) or len(content) != 1 or content[0]["type"] != "text"
            or canonical(strict_json(content[0]["text"])) != canonical(structured)
            or not re.fullmatch("[a-f0-9]{32}", structured.get("session_id", ""))):
        raise ValueError("Inconsistent SDK receipt.")
    fields = projection["result_fields"][event["tool"]]
    visible = {key: structured[key] for key in fields}
    return {"isError": False, "structuredContent": visible,
            "content": [{"type": "text", "text": json.dumps(visible, ensure_ascii=False, indent=2)}]}


@dataclass(frozen=True)
class Interface:
    backend: str
    prompt: str
    schema: dict
    labels: dict
    catalogs: dict
    projection: dict
    report_schema: dict | None = None

    @classmethod
    def load(cls, backend):
        prompt, schema = interface_files(backend)
        descriptions = load_json(DATA / "tools.json")
        catalogs = {
            mode: [{"name": name, "inputSchema": fields, "description": descriptions[name]}
                   for name, fields in tools.items()]
            for mode, tools in load_json(DATA / "input_schemas.json").items()
        }
        labels = load_json(DATA / "messages.json")
        labels["format_correction"] = labels["object_correction" if backend == "ollama" else "text_correction"]
        return cls(backend, prompt.read_text(encoding="utf-8"), load_json(schema), labels,
                   catalogs, load_json(DATA / "feedback.json"))

    def for_case(self, case_id):
        report = business_reports.report_schema(load_json(DATA / "report_fields.json")[case_id])
        schema = business_reports.action_schema(self.schema, report) if self.backend == "ollama" else self.schema
        return replace(self, schema=schema, report_schema=report)

    def visible_tools(self, tools):
        if self.report_schema is None:
            raise ValueError("Select the business case before starting the planner.")
        if self.backend == "ollama":
            return business_reports.planner_tools(tools, self.report_schema)
        return tools

    def start(self, goal, tools):
        tools = self.visible_tools(tools)
        system = self.prompt + "\n" + self.labels["schema"] + " " + canonical(self.schema)
        if self.backend != "ollama":
            system += "\n" + self.labels["report_schema"] + "\n" + canonical(self.report_schema)
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": goal + "\n" + self.labels["tools"] + " " + canonical(tools)},
        ]

    def decode(self, content):
        if self.report_schema is None:
            raise ValueError("Select the business case before decoding an action.")
        if self.backend == "ollama":
            action = decode_action(content, report_objects_only=True)
        else:
            action = self._decode_serialized(content)
        business_reports.validate(action[0], action[1], self.report_schema)
        return action

    @staticmethod
    def _decode_serialized(content):
        action = parse_action_json(content)
        if (not isinstance(action, dict) or set(action) != {"tool", "arguments_json", "final"}
                or not all(isinstance(value, str) for value in action.values())):
            raise ValueError("Invalid planner action.")
        args = parse_action_json(action["arguments_json"])
        name = action["tool"]
        if not isinstance(args, dict) or (name == "finish" and args != {}):
            raise ValueError("Invalid planner arguments.")
        if name != "finish" and (name not in TOOL_NAMES or action["final"]):
            raise ValueError("Invalid tool or final response.")
        canonical(action).encode("utf-8")
        canonical(args).encode("utf-8")
        return name, args, action["final"]

    def feedback(self, event, goal):
        messages = []
        if event["kind"] == "tool":
            visible = planner_result(event, self.projection)
            result = canonical({"tool": event["tool"], "result": visible})
            messages.append({"role": "user", "content": self.labels["result"] + "\n" + result})
        if "recovery_feedback" in event:
            feedback = self.labels[event["recovery_feedback"]]
            if event["recovery_feedback"] != "format_correction":
                feedback += "\n" + goal
            messages.append({"role": "user", "content": feedback})
        return messages

    def request_digest(self, messages, sample):
        """Bind each turn to its actual history, action schema and backend-specific wrapper."""
        if self.backend == "codex":
            prompt = self.labels["codex_prefix"] + "\n" + json.dumps(messages, ensure_ascii=False, allow_nan=False)
            return digest({"prompt": prompt, "schema": self.schema})
        return digest({"messages": messages, "schema": self.schema, "seed": sample})
