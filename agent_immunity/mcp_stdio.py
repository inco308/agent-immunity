"""Stdio policy proxy for the MCP 2025-06-18 tools subset."""
import argparse
from contextlib import suppress
import os
import queue
import re
import subprocess
import sys
import threading
import time
from . import DynamicImmunityEngine, Policy, PolicyError, ToolCall, ToolResult, __version__
from ._cli_language import CLIParser, cli_command, msg
from .audit import AuditError, AuditLog, audit_target
from .client_output import ClientOutput, OutputUnavailable
from .core.policy import UnsupportedPolicyVersion, canonical, strict_json, version_hint
from .core.taint_tracker import TrackingLimit
from .explain import HINTS, HINTS_EN

VERSION = "2025-06-18"

def valid_id(value):
    return type(value) in (str, int)

def error(call_id, code, message):
    return {"jsonrpc": "2.0", "id": call_id, "error": {"code": code, "message": message}}

def protected_keys(names):
    """Validate protected names without reading the environment, including during offline configuration."""
    if type(names) not in (list, tuple):
        raise TrackingLimit("Invalid list of protected environment variables.")
    keys = []
    seen = set()
    for name in names:
        if type(name) is not str or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise TrackingLimit("Invalid protected environment variable name.")
        key = name.upper() if os.name == "nt" else name
        if key in seen:
            raise TrackingLimit("Duplicate protected environment variable.")
        seen.add(key)
        keys.append(key)
    return keys


def _protected_environment(names):
    """Use one environment snapshot to extract the named values and remove them from the upstream environment."""
    keys = protected_keys(names)
    if not keys:
        return (), None
    environment = os.environ.copy()
    values = []
    for key in keys:
        if key not in environment:
            raise TrackingLimit("A protected environment variable is unset.")
        values.append(environment.pop(key))
    return values, environment


class StdioProxy:
    def __init__(self, policy, command, timeout=30, input_stream=None, output_stream=None, audit=None,
                 output_timeout=5, *, protect_env=()):
        self.policy = policy
        self.command = command
        self.timeout = timeout
        # The reader may outlive the event loop. A raw stream avoids a buffered-reader lock at shutdown.
        self.input = input_stream or sys.stdin.buffer.raw
        if not 0 < output_timeout <= 300:
            raise ValueError("output_timeout must be greater than 0 and at most 300 seconds")
        self.output = output_stream
        self.output_timeout = output_timeout
        self.client_output = None
        values, self._upstream_env = _protected_environment(protect_env)
        self.engine = DynamicImmunityEngine(policy, audit=audit, protected_values=values)
        self.messages = queue.Queue(maxsize=64)
        self.outgoing = queue.Queue(maxsize=64)
        self.process = None
        self.pending = None
        self.phase = "NEW"
        self.running = True
        self.exit_code = 0
        self.diagnostic = ""

    def emit(self, message):
        frame = (canonical(message) + "\n").encode("utf-8")
        if self.client_output is not None:
            self.client_output.send(frame)
        else:
            # Direct protocol handlers use the caller's synchronous stream.
            stream = self.output if self.output is not None else sys.stdout.buffer
            stream.write(frame)
            stream.flush()

    def send(self, message):
        encoded = (canonical(message) + "\n").encode("utf-8")
        if len(encoded) > self.policy.max_bytes:
            raise ValueError("The outgoing frame exceeds the size limit.")
        try:
            self.outgoing.put_nowait(encoded)
        except queue.Full as exc:
            raise ValueError("The upstream write queue is full.") from exc

    def writer(self):
        # Keep blocking writes off the event loop so it can process timeouts and cancellations.
        try:
            while True:
                remaining = memoryview(self.outgoing.get())
                while remaining:
                    size = self.process.stdin.write(remaining)
                    if not size:
                        raise OSError("Write interrupted.")
                    remaining = remaining[size:]
        except (OSError, ValueError):
            self.messages.put(("upstream", ValueError("Send interrupted.")))

    def reader(self, source, stream):
        try:
            buffered = bytearray()
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    self.messages.put((source, ValueError("Incomplete frame.") if buffered else None))
                    return
                buffered.extend(chunk)
                while b"\n" in buffered:
                    end = buffered.index(b"\n") + 1
                    if end > self.policy.max_bytes:
                        self.messages.put((source, ValueError("Frame exceeds the size limit.")))
                        return
                    self.messages.put((source, bytes(buffered[:end])))
                    del buffered[:end]
                if len(buffered) >= self.policy.max_bytes:
                    self.messages.put((source, ValueError("Frame exceeds the size limit.")))
                    return
        except (OSError, ValueError):
            self.messages.put((source, ValueError("Stream interrupted.")))

    def discard_stderr(self):
        # Drain the pipe so the server can continue writing. Its logs may contain credentials.
        try:
            while self.process.stderr.read(4096):
                pass
        except (OSError, ValueError):
            pass

    def _diagnose(self, code, english, chinese):
        detail = msg(english, chinese)
        if code == "-32603":
            detail += msg(" Check the actual operation status. Do not retry automatically.", " 请先核对实际状态，勿自动重试。")
        self.diagnostic = f"{code}  {detail}"

    def fail(self, code, message, *, request_id=None, diagnostic_zh=None):
        # Abort before emitting a reply because client backpressure can make the write fail.
        uncertain = False
        if request_id is None and self.pending:
            request_id = self.pending["id"]
            uncertain = self.pending.get("call") is not None
        self.engine.abort()
        self.pending = None
        self.running = False
        self.exit_code = 1
        if request_id is not None:
            reply = error(request_id, code, message)
            if uncertain:
                # After enqueueing, the writer may have delivered the call to the server.
                reply["error"]["message"] += " The tool call outcome is unknown. Check the actual operation status. Do not retry automatically."
                reply["error"]["data"] = {"agent_immunity": {"outcome": "unknown", "automatic_retry": False}}
            self.emit(reply)
        else:
            # Without a request ID, report the local diagnostic on stderr.
            self._diagnose(str(code), message, diagnostic_zh or HINTS.get(str(code), message))

    def dispatch(self, message, call=None):
        self.pending = {"id": message["id"], "method": message["method"], "deadline": time.monotonic() + self.timeout}
        self.send(message)
        # Keep the ID for local send failures. Only a queued tool request could have run upstream.
        self.pending["call"] = call

    def client_message(self, req):
        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
            self.emit(error(None, -32600, "Invalid JSON-RPC request."))
            return
        method = req["method"]
        params = req.get("params", {})
        if "id" not in req:
            # Notifications receive no reply. A tools/call notification cannot dispatch a tool.
            if method == "notifications/initialized" and self.phase == "INITIALIZED" and params == {}:
                self.send(req)
                self.phase = "READY"
            elif method == "notifications/cancelled" and isinstance(params, dict) and self.pending:
                cancelled = params.get("requestId")
                if type(cancelled) is type(self.pending["id"]) and cancelled == self.pending["id"]:
                    self.send(req)
                    # End the upstream session. Cancellation cannot undo completed side effects.
                    self.fail(-32800, "The request was cancelled and the session closed. Side effects may persist.")
            return
        call_id = req["id"]
        if not valid_id(call_id):
            self.emit(error(None, -32600, "The request ID must be a string or an integer."))
            return
        if not isinstance(params, dict):
            self.emit(error(call_id, -32602, "params must be an object."))
            return
        if "_meta" in params and not isinstance(params["_meta"], dict):
            self.emit(error(call_id, -32602, "Request metadata must be an object."))
            return
        if self.pending and type(call_id) is type(self.pending["id"]) and call_id == self.pending["id"]:
            self.fail(-32600, "Duplicate in-flight request ID.")
            return
        if method == "ping":
            self.emit({"jsonrpc": "2.0", "id": call_id, "result": {}})
            return
        if self.pending:
            self.emit(error(call_id, -32000, "The session is busy. Wait for the previous request to finish."))
            return
        if method == "initialize":
            info = params.get("clientInfo")
            if self.phase != "NEW" or not isinstance(params.get("protocolVersion"), str) or not isinstance(params.get("capabilities"), dict) or not isinstance(info, dict) or not all(isinstance(info.get(k), str) for k in ("name", "version")):
                self.emit(error(call_id, -32602, "Invalid or repeated initialize request."))
                return
            # Advertise only the supported subset. Callbacks and sampling are outside this proxy's capabilities.
            forwarded = {"jsonrpc": "2.0", "id": call_id, "method": method, "params": {"protocolVersion": VERSION, "capabilities": {}, "clientInfo": {"name": "agent-immunity", "version": __version__}}}
            self.phase = "INITIALIZING"
            self.dispatch(forwarded)
            return
        if self.phase != "READY":
            self.emit(error(call_id, -32002, "MCP initialization is incomplete."))
            return
        if method == "tools/list":
            if set(params) - {"cursor", "_meta"} or ("cursor" in params and not isinstance(params["cursor"], str)):
                self.emit(error(call_id, -32602, "Invalid pagination parameters."))
                return
            # Accept client metadata without forwarding unsupported progress requests.
            self.dispatch({"jsonrpc": "2.0", "id": call_id, "method": method, "params": {k: v for k, v in params.items() if k != "_meta"}})
        elif method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments", {})
            if not isinstance(name, str) or not name or not isinstance(arguments, dict) or set(params) - {"name", "arguments", "_meta"}:
                self.emit(error(call_id, -32602, "Invalid tools/call parameters."))
                return
            call = ToolCall(str(call_id), name, arguments)
            decision = self.engine.begin(call)
            if not decision.allowed:
                result = self.engine.rejected(decision.code, decision.reason)
                self.emit({"jsonrpc": "2.0", "id": call_id, "result": result.output})
                return
            self.dispatch({"jsonrpc": "2.0", "id": call_id, "method": method, "params": {"name": name, "arguments": decision.arguments}}, call)
        else:
            self.emit(error(call_id, -32601, "This proxy supports only initialize, ping, tools/list and tools/call."))

    def upstream_message(self, response):
        if not isinstance(response, dict) or response.get("jsonrpc") != "2.0":
            raise ValueError("Invalid upstream message.")
        if "method" in response:
            if "id" in response:
                if not valid_id(response["id"]):
                    raise ValueError("Invalid server request ID.")
                self.send(error(response["id"], -32601, "Server callbacks were not negotiated."))
            elif response.get("method") == "notifications/tools/list_changed" and self.phase == "READY":
                self.emit({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
            return
        if not self.pending or type(response.get("id")) is not type(self.pending["id"]) or response.get("id") != self.pending["id"]:
            raise ValueError("Upstream response ID mismatch.")
        if ("result" in response) == ("error" in response):
            raise ValueError("A response must contain exactly one of result and error.")
        pending = self.pending
        if "error" in response:
            # Close on an upstream protocol error because result tracking would be incomplete.
            self.fail(-32603, "The upstream server returned a protocol error. The session is closed.")
            return
        result = response["result"]
        if not isinstance(result, dict):
            raise ValueError("The upstream result must be an object.")
        method = pending["method"]
        if method == "initialize":
            if result.get("protocolVersion") != VERSION or not isinstance(result.get("capabilities"), dict) or not isinstance(result["capabilities"].get("tools"), dict) or not isinstance(result.get("serverInfo"), dict) or not all(isinstance(result["serverInfo"].get(k), str) for k in ("name", "version")):
                return self.fail(-32603, f"Incompatible upstream handshake. Check MCP {VERSION}, capabilities.tools and serverInfo.")
            result = {"protocolVersion": VERSION, "serverInfo": result["serverInfo"], "capabilities": {"tools": {"listChanged": True}}}
            self.phase = "INITIALIZED"
        elif method == "tools/list":
            if not isinstance(result.get("tools"), list) or ("nextCursor" in result and not isinstance(result["nextCursor"], str)):
                return self.fail(-32603, "Invalid upstream tools/list result. Check the tools array and the nextCursor type.")
            listed = []
            names = set()
            for tool in result["tools"]:
                if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or tool["name"] in names:
                    return self.fail(-32603, "The upstream tools/list page contains an invalid or duplicate tool name.")
                names.add(tool["name"])
                spec = self.policy.tools.get(tool["name"])
                if spec:
                    item = {"name": tool["name"], "inputSchema": spec.input_schema()}
                    if isinstance(tool.get("description"), str):
                        item["description"] = tool["description"]
                    listed.append(item)
            result = {"tools": listed, **({"nextCursor": result["nextCursor"]} if "nextCursor" in result else {})}
        elif method == "tools/call":
            content = result.get("content")
            if not isinstance(content, list) or any(not isinstance(item, dict) or item.get("type") != "text" or not isinstance(item.get("text"), str) for item in content) or type(result.get("isError", False)) is not bool or ("structuredContent" in result and not isinstance(result["structuredContent"], dict)) or ("_meta" in result and not isinstance(result["_meta"], dict)):
                return self.fail(-32603, "Invalid upstream tools/call result. Check content, structuredContent and _meta.")
            if "_meta" in result:
                # Pass through upstream metadata except for the namespace reserved for gateway decisions.
                result["_meta"] = {key: value for key, value in result["_meta"].items() if key != "agent_immunity"}
            completed = self.engine.complete(pending["call"].call_id, ToolResult(result, result.get("isError", False)))
            result = completed.output
            if self.engine.closed:
                self.running = False
                self.exit_code = 1
        # Clear the pending request before writing to avoid a second response if the client disconnects.
        self.pending = None
        self.emit({"jsonrpc": "2.0", "id": pending["id"], "result": result})

    def run(self):
        try:
            self.client_output = ClientOutput(self.output, self.output_timeout)
            self.process = subprocess.Popen(
                self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=self.policy.workspace, shell=False, bufsize=0, env=self._upstream_env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for source, stream in (("client", self.input), ("upstream", self.process.stdout)):
                threading.Thread(target=self.reader, args=(source, stream), daemon=True).start()
            threading.Thread(target=self.discard_stderr, daemon=True).start()
            threading.Thread(target=self.writer, daemon=True).start()
            while self.running:
                if self.pending and time.monotonic() >= self.pending["deadline"]:
                    self.fail(-32001, "The upstream response timed out. The session is closed.")
                    break
                try:
                    source, data = self.messages.get(timeout=0.05)
                except queue.Empty:
                    continue
                if data is None:
                    if source == "upstream":
                        if self.phase == "READY":
                            self.fail(-32003, "Upstream communication ended. Check the server process and connection.",
                                      diagnostic_zh="上游通信结束，请核对上游进程状态和连接生命周期")
                        else:
                            self.fail(-32003, "Upstream exited before MCP initialization. Check the command, script path and policy workspace.",
                                      diagnostic_zh="完成 MCP 初始化前上游通信结束，请核对启动命令、脚本路径和策略工作目录")
                    else:
                        self.running = False
                    continue
                if isinstance(data, Exception):
                    self.fail(-32600, "A frame exceeded the size limit or the stream was interrupted.",
                              diagnostic_zh="通信流超限或中断")
                    continue
                try:
                    message = strict_json(data.decode("utf-8"))
                except (ValueError, UnicodeError, RecursionError):
                    if source == "client":
                        self.emit(error(None, -32700, "Invalid JSON."))
                    else:
                        self.fail(-32603, "Invalid JSON on upstream stdout. Send logs to stderr and one UTF-8 JSON-RPC message per line to stdout.",
                                  diagnostic_zh="上游输出不是有效 JSON，请将日志写到标准错误并逐行输出 UTF-8 JSON-RPC")
                    continue
                try:
                    if source == "client":
                        self.client_message(message)
                    else:
                        self.upstream_message(message)
                except (ValueError, TypeError, KeyError, RecursionError, OSError):
                    self.fail(-32603, "Protocol or upstream communication error. The session is closed.",
                              diagnostic_zh="协议或上游通信错误，会话已关闭")
        except OutputUnavailable:
            # The output is unavailable. Proceed directly to upstream cleanup.
            self.running = False
            self.exit_code = 1
            self.pending = None
        except OSError as exc:
            # OS exceptions may contain commands, paths or arguments. Report only a trusted diagnostic.
            if self.client_output is None:
                code = "CLIENT_OUTPUT_INIT_FAILED"
            elif self.process is not None:
                code = "-32603"
            elif isinstance(exc, FileNotFoundError):
                code = "UPSTREAM_NOT_FOUND"
            elif isinstance(exc, PermissionError):
                code = "UPSTREAM_ACCESS_DENIED"
            else:
                code = "UPSTREAM_START_FAILED"
            self._diagnose(code, HINTS_EN[code], HINTS[code])
            self.exit_code = 1
        finally:
            if self.client_output is not None:
                self.client_output.close()
            self.engine.close()
            if self.process:
                if self.process.poll() is None:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        self.process.wait(timeout=2)
                for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
                    with suppress(OSError, ValueError):
                        stream.close()
        return self.exit_code

@cli_command(protocol=True)
def main(argv=None):
    parser = CLIParser(description=msg(__doc__, "固定 MCP 2025-06-18 工具子集的 stdio 策略代理。"),
                       allow_abbrev=False)
    parser.add_argument("--policy", required=True, help=msg("trusted local JSON policy", "受信本地 JSON 策略"))
    parser.add_argument("--expected-policy-sha256", help=msg("check the effective policy digest before starting the upstream server", "核对生效策略摘要，不符时不启动上游"))
    parser.add_argument("--timeout", type=float, default=30, help=msg("timeout in seconds for each upstream request", "每次上游请求超时秒数"))
    parser.add_argument("--output-timeout", type=float, default=5,
                        help=msg("seconds to write a client frame (default: 5); a timeout closes the session and stops the upstream server", "向客户端写出一帧的时限秒数，默认 5；超时即结束会话并回收上游"))
    parser.add_argument("--protect-env", action="append", metavar="NAME", default=[],
                        help=msg("load a protected value from a named environment variable and omit it from the upstream environment; repeat before --", "在 -- 和上游命令之前指定专用环境变量名，装载保护值并从上游环境移除该变量，可重复"))
    parser.add_argument("--audit", help=msg("append decisions to this JSONL file; arguments and results are omitted", "可选：把判定追加写入该 JSONL 文件；不含参数与返回值"))
    parser.add_argument("--audit-max-bytes", type=int, default=None, help=msg("audit file size limit in bytes (default: 8 MiB)", "审计文件大小上限，默认 8 MiB"))
    parser.add_argument("--audit-max-records", type=int, default=None, help=msg("maximum number of audit records (default: 100000)", "审计记录条数上限，默认 100000"))
    parser.add_argument("upstream", nargs=argparse.REMAINDER, help=msg("trusted upstream command after --", "-- 之后指定受信上游命令"))
    args = parser.parse_args(argv)
    command = args.upstream[1:] if args.upstream[:1] == ["--"] else args.upstream
    if not command or not 0 < args.timeout <= 300 or not 0 < args.output_timeout <= 300:
        parser.error(msg("an upstream command is required; timeout and output-timeout must be greater than 0 and at most 300 seconds", "需要上游命令，timeout 与 output-timeout 必须介于 0 和 300 秒"))
    try:
        policy = Policy.load(args.policy)
        if args.expected_policy_sha256 is not None:
            from .evidence import policy_digest
            if policy_digest(policy) != args.expected_policy_sha256:
                parser.error(msg("effective policy digest mismatch; check the policy and workspace", "生效策略与预期摘要不符，请核对策略和工作区"))
    except UnsupportedPolicyVersion:
        # Report an unknown version before attempting to interpret its fields.
        parser.error(f"POLICY_VERSION_UNSUPPORTED  {version_hint()}")
    except PolicyError as error:
        parser.error(msg("could not load local policy: {}", "无法加载本地策略：{}").format(error))
    except (OSError, ValueError, TypeError, RecursionError):
        parser.error(msg("could not load a valid local policy", "无法加载有效的本地策略"))
    try:
        proxy = StdioProxy(policy, command, args.timeout, output_timeout=args.output_timeout,
                           protect_env=args.protect_env)
    except TrackingLimit:
        parser.error(msg("cannot load --protect-env; check variable names, values, duplicates and policy limits", "无法装载 --protect-env，请检查变量名称、取值、重复项及策略容量"))
    if args.audit:
        options = {}
        if args.audit_max_bytes is not None:
            options["max_bytes"] = args.audit_max_bytes
        if args.audit_max_records is not None:
            options["max_records"] = args.audit_max_records
        try:
            audit_target(args.audit, policy)
            proxy.engine.audit = AuditLog(args.audit, **options)
        except (AuditError, ValueError) as error:
            # Fail at startup if auditing cannot be initialized.
            proxy.engine.close()
            parser.error(msg("could not enable auditing: {}", "无法启用审计：{}").format(error))
    status = proxy.run()
    if proxy.diagnostic:
        with suppress(OSError, ValueError):
            print(proxy.diagnostic, file=sys.stderr)
    return status

if __name__ == "__main__":
    raise SystemExit(main())
