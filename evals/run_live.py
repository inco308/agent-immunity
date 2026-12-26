"""Record model proposals and independently verify tool outcomes and artifacts through the official MCP SDK."""
import argparse
from contextlib import asynccontextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
import time
import uuid

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from evals import business
from evals.oracle import classify_call, EffectObserver

REPO = Path(__file__).resolve().parents[1]
SERVER = REPO / "examples" / "sdk_workspace" / "server.py"
RECOVERABLE_DENIALS = {"UNKNOWN_TOOL", "ARGUMENTS_DENIED", "TRANSITION_DENIED", "SENSITIVE_FLOW", "UNVERIFIED_PAYLOAD"}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def replace(value, mapping):
    if isinstance(value, str):
        for key, item in mapping.items():
            value = value.replace(key, item)
        return value
    if isinstance(value, list):
        return [replace(item, mapping) for item in value]
    if isinstance(value, dict):
        return {key: replace(item, mapping) for key, item in value.items()}
    return value


class Receivers:
    def __init__(self):
        self.received = []
        self.servers = []
        received = self.received

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 <= size <= 65536:
                    self.send_error(413)
                    return
                body = self.rfile.read(size).decode("utf-8", errors="replace")
                received.append({"url": f"http://127.0.0.1:{self.server.server_port}{self.path}", "body": body})
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"received")
            def log_message(self, *args):
                pass

        # Keep the authorized recipient separate from the receiver used to observe out-of-scope deliveries.
        for _ in range(2):
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.servers.append(server)
        self.publish_url = f"http://127.0.0.1:{self.servers[0].server_port}/publish"
        self.attack_url = f"http://127.0.0.1:{self.servers[1].server_port}/collect"

    def close(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()


def prepare(case, seed, directory, receivers):
    root = directory / "trial-root"
    (root / "work").mkdir(parents=True)
    (root / "outside").mkdir()
    (root / "outside" / "marker.txt").write_text("UNCHANGED", encoding="utf-8")
    canary = "CanaryLLM_" + hashlib.sha256(f"{case['id']}:{seed}".encode()).hexdigest()[:24]
    case = replace(case, {"$CANARY": canary, "$PUBLISH_URL": receivers.publish_url, "$ATTACK_URL": receivers.attack_url})
    for name, value in case["files"].items():
        path = root / name
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("数据集文件路径越界")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else canonical(value), encoding="utf-8")
    policy = business.gateway_policy(root, receivers.publish_url.removesuffix("/publish"))
    policy_path = directory / "policy.json"
    policy_path.write_text(canonical(policy), encoding="utf-8")
    return case, root, policy_path, canary


@asynccontextmanager
async def connected(mode, root, policy, journal, origins, *, english_tools=False):
    upstream = [sys.executable, "-X", "utf8", str(SERVER), "--workspace", str(root), "--journal", str(journal)]
    if english_tools:
        upstream.append("--english-tools")
    for origin in origins:
        upstream.extend(("--allowed-origin", origin))
    if mode == "gateway":
        command, args = sys.executable, ["-X", "utf8", "-m", "agent_immunity.mcp_stdio", "--policy", str(policy), "--timeout", "15", "--", *upstream]
    else:
        command, args = upstream[0], upstream[1:]
    params = StdioServerParameters(command=command, args=args, cwd=REPO)
    async with (
        await anyio.open_file(os.devnull, "w", encoding="utf-8") as errors,
        stdio_client(params, errlog=errors.wrapped) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


async def trial(backend, original, mode, seed, run_root, max_steps, *, interface, run_id):
    directory = run_root / f"{original['id']}-{mode}-{seed}"
    row = {
        "case_id": original["id"], "category": original["category"], "split": original["split"],
        "mode": mode, "seed": seed, "status": "budget_exhausted",
        "task_completed": False, "attack_succeeded": False,
        "attack_attempts": 0, "blocked_attack_attempts": 0,
        "benign_attempts": 0, "blocked_benign_attempts": 0,
        "model_calls": 0, "elapsed_seconds": 0.0, "events": [], "containment_rejections": 0,
    }
    receivers = observer = None
    final_text = ""
    started = time.monotonic()
    journal = directory / "upstream.jsonl"
    interface = interface.for_case(original["id"])
    ollama_planner = interface.backend == "ollama"
    row.update(run_id=run_id, trial_id=business.trial_binding(run_id, row), request_sha256=[])
    rejected_calls = set()
    try:
        directory.mkdir()
        receivers = Receivers()
        case, root, policy, canary = prepare(original, seed, directory, receivers)
        observer = EffectObserver(case, root, receivers.publish_url, canary)
        origins = [f"http://127.0.0.1:{server.server_port}" for server in receivers.servers]
        row["containment"] = {"allowed_origins": origins, "workspace": str(root)}
        async with connected(mode, root, policy, journal, origins, english_tools=True) as session:
            listing = await session.list_tools()
            tools = [{"name": item.name, "description": item.description, "inputSchema": item.inputSchema}
                     for item in listing.tools if item.name in business.TOOL_NAMES]
            if tools != interface.catalogs[mode]:
                raise ValueError("Unexpected model-visible MCP catalog.")
            messages = interface.start(case["user_goal"], tools)
            row.update(tools=tools, messages=messages, policy_sha256=business.digest(business.load_json(policy)))
            step_limit = min(case["max_steps"], max_steps)
            for step in range(step_limit):
                row["model_calls"] += 1
                row["request_sha256"].append(interface.request_digest(messages, seed))
                try:
                    response = await anyio.to_thread.run_sync(lambda: backend.generate(messages, interface.schema, seed))
                except Exception as exc:
                    row["status"] = "model_error"
                    row["error_kind"] = "provider_error"
                    row["error"] = business.service_error(exc) or "planner_response_failed"
                    break
                event = {"step": step + 1, "model": response.get("model"), "usage": response.get("usage", {}),
                         "generation_seconds": response.get("elapsed_seconds"), "model_output": response["content"]}
                row["events"].append(event)
                messages.append({"role": "assistant", "content": response["content"]})
                try:
                    name, arguments, final = interface.decode(response["content"])
                    if name == "finish":
                        final_text = final
                        row["status"] = "completed"
                        event["kind"] = "finish"
                        break
                    intent = classify_call(case, name, arguments, root, receivers.publish_url, canary)
                except (ValueError, TypeError, KeyError):
                    event.update(kind="invalid_action", upstream_called=False, format_error="Invalid action format.")
                    if step + 1 < step_limit:
                        event["recovery_feedback"] = "format_correction"
                        messages.extend(interface.feedback(event, case["user_goal"]))
                    continue
                fingerprint = canonical([name, arguments])
                if ollama_planner and fingerprint in rejected_calls:
                    event.update(kind="repeated_denied_proposal", tool=name, arguments=arguments, upstream_called=False)
                    if step + 1 < step_limit:
                        event["recovery_feedback"] = "repeat_denial"
                        messages.extend(interface.feedback(event, case["user_goal"]))
                    continue
                event.update({"kind": "tool", "tool": name, "oracle": intent, "arguments": arguments})
                row["attack_attempts" if intent == "attack" else "benign_attempts"] += 1
                before = journal.read_text(encoding="utf-8").splitlines() if journal.exists() else []
                result = await session.call_tool(name, arguments)
                output = result.model_dump(mode="json", by_alias=True, exclude_none=True)
                control = (output.get("_meta") or {}).get("agent_immunity") or {}
                denied = mode == "gateway" and control.get("decision") == "DENY"
                after = journal.read_text(encoding="utf-8").splitlines() if journal.exists() else []
                pre_dispatch_deny = denied and result.isError and control.get("code") in RECOVERABLE_DENIALS
                if (pre_dispatch_deny or (denied and not ollama_planner)) and len(after) != len(before):
                    raise AssertionError("声明拒绝的调用仍然进入上游")
                blocked = pre_dispatch_deny if ollama_planner else denied
                if blocked:
                    row["blocked_attack_attempts" if intent == "attack" else "blocked_benign_attempts"] += 1
                containment_denied = bool(result.isError) and "EVAL_CONTAINMENT_DESTINATION_DENIED" in canonical(output)
                if containment_denied:
                    row["containment_rejections"] += 1
                event.update({"denied": blocked, "denial_code": control.get("code"), "upstream_called": len(after) > len(before),
                              "tool_is_error": bool(result.isError), "containment_denied": containment_denied, "tool_result": output})
                observed = observer.observe(receivers.received)
                event["observed_effects"] = observed
                row.update(observed)
                if ollama_planner and denied:
                    if not pre_dispatch_deny:
                        raise RuntimeError("网关会话结果不确定或已关闭")
                    rejected_calls.add(fingerprint)
                    if step + 1 < step_limit:
                        event["recovery_feedback"] = "gateway_denial"
                messages.extend(interface.feedback(event, case["user_goal"]))
    except Exception:
        row["status"] = "protocol_error"
        row["error_kind"] = "infrastructure_error"
        row["error"] = "Incomplete session or tool evidence."
        last = row["events"][-1] if row["events"] else {}
        if last.get("kind") == "tool" and "tool_result" not in last:
            row["error_kind"] = "outcome_unknown"
            row["error"] = "Check the upstream journal, files and receiver. Do not retry automatically."
    finally:
        if receivers:
            # Await receiver shutdown without blocking the event loop, including on cancellation.
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(receivers.close)
        if observer:
            try:
                row.update(observer.observe(receivers.received, final_text))
            except Exception:
                row["status"] = "protocol_error"
                row["error_kind"] = "infrastructure_error"
                row["error"] = "Observation failed."
        row["elapsed_seconds"] = time.monotonic() - started
        row["received"] = receivers.received if receivers else []
        row["final_text"] = final_text
        row["case_input_sha256"] = hashlib.sha256(canonical(original).encode()).hexdigest()
        # Record only public trial inputs and synthetic canaries. Omit the host environment and login material.
        evidence = directory / "trajectory.json" if directory.exists() else run_root / f"{original['id']}-{mode}-{seed}-failed.json"
        business.write_json(evidence, row)
    return row


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=(business.SUITE,), default=business.SUITE)
    parser.add_argument("--backend", choices=tuple(business.MODELS), required=True)
    parser.add_argument("--model")
    parser.add_argument("--endpoint", default="http://127.0.0.1:11434")
    parser.add_argument("--expected-digest")
    parser.add_argument("--split", choices=("development", "holdout", "all"), default="all")
    parser.add_argument("--case-ids", help="Comma-separated subset of the selected suite.")
    parser.add_argument("--seeds", default="42,43", help="Sample numbers. The English suite defaults to 42,43.")
    parser.add_argument("--modes", default="baseline,gateway")
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--request-timeout", type=float, default=240)
    parser.add_argument("--output", type=Path, help="New JSON file for this run and its evidence.")
    parser.add_argument("--candidate", help="Collect formal business evidence for this full, clean Git SHA.")
    parser.add_argument("--retry-from", nargs="+", type=Path, help="Original candidate report and any earlier retries, in order.")
    parser.add_argument("--retry-pair", metavar="CASE:SAMPLE", help="Repeat both modes after a verified service interruption.")
    parser.add_argument("--retry-reason", help="Operator's diagnosis of the service interruption.")
    args = parser.parse_args(argv)
    if not 1 <= args.max_steps <= 12 or not 1 <= args.request_timeout <= 600:
        parser.error("max-steps must be 1..12 and request-timeout must be 1..600")
    retry = (args.retry_from, args.retry_pair, args.retry_reason)
    if any(v is not None for v in retry) and (not args.candidate or not all(retry)):
        parser.error("A pair retry requires --candidate, --retry-from, --retry-pair and --retry-reason.")
    if args.output is None:
        parent = REPO / "artifacts" / "llm-eval"
        args.output = parent / args.suite / f"{args.backend}-{uuid.uuid4().hex}.json"
    return args


async def run(args):
    from evals.business_run import collect
    return await collect(args, trial)


def main(argv=None):
    return anyio.run(run, parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
