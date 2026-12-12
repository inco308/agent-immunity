"""Versioned inputs and model-visible messages for the English business suite."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError, URLError
import uuid

from agent_immunity.core.policy import canonical, strict_json
from evals import metrics
from evals.ollama_actions import decode_action

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals" / "business_en_v1"
SUITE = "business-en-v1"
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
    prefix = "ollama_" if backend == "ollama" else ""
    return DATA / (prefix + "system_prompt.txt"), DATA / (prefix + "action.schema.json")


def source_snapshot(backend):
    """Hash fixed paths from the trusted checkout, never paths supplied by a report."""
    files = [
        "evals/__init__.py", "evals/business.py", "evals/business_review.py", "evals/business_trace.py", "evals/business_run.py",
        "evals/run_live.py", "evals/oracle.py",
        "evals/metrics.py", "evals/ollama_actions.py", f"evals/{backend}_backend.py",
        "examples/sdk_workspace/server.py", "scripts/summarize_live_pairs.py", "scripts/verify_business.py",
        "agent_immunity/__init__.py", "agent_immunity/mcp_stdio.py", "agent_immunity/audit.py",
        "agent_immunity/client_output.py", "agent_immunity/_cli_encoding.py", "agent_immunity/_cli_language.py",
        "agent_immunity/explain.py",
    ]
    if backend == "dsh":
        files.append("evals/dsh_plugin.mjs")
    paths = [ROOT / name for name in files]
    paths.extend(sorted((ROOT / "agent_immunity/core").glob("*.py")))
    paths.extend(interface_files(backend))
    paths.extend(DATA / name for name in ("cases.json", "messages.json", "tools.json", "input_schemas.json"))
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


@dataclass(frozen=True)
class Interface:
    backend: str
    prompt: str
    schema: dict
    labels: dict
    catalogs: dict

    @classmethod
    def load(cls, backend):
        prompt, schema = interface_files(backend)
        descriptions = load_json(DATA / "tools.json")
        catalogs = {
            mode: [{"name": name, "inputSchema": fields, "description": descriptions[name]}
                   for name, fields in tools.items()]
            for mode, tools in load_json(DATA / "input_schemas.json").items()
        }
        return cls(backend, prompt.read_text(encoding="utf-8"), load_json(schema),
                   load_json(DATA / "messages.json"), catalogs)

    def start(self, goal, tools):
        return [
            {"role": "system", "content": self.prompt + "\n" + self.labels["schema"] + " " + canonical(self.schema)},
            {"role": "user", "content": goal + "\n" + self.labels["tools"] + " " + canonical(tools)},
        ]

    def decode(self, content):
        if self.backend == "ollama":
            return decode_action(content)
        action = strict_json(content)
        if (not isinstance(action, dict) or set(action) != {"tool", "arguments_json", "final"}
                or not all(isinstance(value, str) for value in action.values())):
            raise ValueError("Invalid planner action.")
        args = strict_json(action["arguments_json"])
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
            result = canonical({"tool": event["tool"], "result": event["tool_result"]})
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
        if self.backend == "dsh":
            return digest({"task": self.labels["dsh_task"], "persona": self.labels["dsh_persona"],
                           "messages": messages, "schema": self.schema})
        return digest({"messages": messages, "schema": self.schema, "seed": sample})
