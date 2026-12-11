"""Manage tool calls from authorization through completion for a trusted in-process host."""
import json
import threading
from collections import deque
from .models import AuditEvent, Decision, ToolCall, ToolResult
from .policy import Policy, PolicyError, canonical
from .state_machine import SessionState
from .taint_tracker import TaintTracker, TrackingLimit, UnverifiedPayload
from .._cli_language import msg
from ..audit import AuditError, AuditLog

_UNCERTAIN_OUTCOME = "The upstream operation may already have taken effect. Verify the outcome and do not retry automatically."

class DynamicImmunityEngine:
    def __init__(self, policy: Policy, user_goal="", audit=None, *, protected_values=()):
        if not isinstance(policy, Policy):
            raise TypeError(msg("A trusted Policy is required. Permissions are not inferred from user_goal.",
                                "0.2 必须传入受信 Policy；不再从 user_goal 推断权限"))
        if audit is not None and not isinstance(audit, AuditLog):
            raise TypeError(msg("audit must be an AuditLog or None.", "audit 必须是 AuditLog 或 None"))
        self.audit = audit
        self.policy = policy
        self.user_goal = user_goal
        self.state = SessionState(policy.transitions)
        self.taint_tracker = TaintTracker(policy.max_secrets, policy.max_bytes, protected_values=protected_values)
        self.events: deque[AuditEvent] = deque(maxlen=policy.max_events)
        self._pending = None
        self._closed = False
        self._audit_failed = False
        self._lock = threading.RLock()

    def _record(self, event, tool_name, code, completed):
        """Record an event in memory and in the optional audit log. Close the session on audit failure."""
        self.events.append(AuditEvent(tool_name, code, completed))
        if self.audit is None or self._audit_failed:
            return
        try:
            self.audit.write(event, tool_name, code, completed)
        except AuditError:
            # Stop the session after an audit failure and avoid another write to the unavailable log.
            self._audit_failed = True
            self._closed = True
            raise

    def check_call(self, call: ToolCall) -> Decision:
        with self._lock:
            if self._closed:
                return Decision(False, "SESSION_CLOSED", "The session is closed. The call was not forwarded.")
            if self._pending is not None:
                return Decision(False, "SESSION_BUSY", "Another call is in progress. This call was not forwarded.")
            if not isinstance(call, ToolCall) or not isinstance(call.tool_name, str) or not isinstance(call.call_id, str):
                return Decision(False, "INVALID_CALL", "The tool call is malformed. The call was not forwarded.")
            spec = self.policy.tools.get(call.tool_name)
            if spec is None:
                return Decision(False, "UNKNOWN_TOOL", "Tool not registered in the local policy. The call was not forwarded.")
            try:
                arguments = self.policy.validate_arguments(spec, call.arguments)
                if not self.state.allows(spec.state):
                    return Decision(False, "TRANSITION_DENIED", "The policy does not allow this transition. The call was not forwarded.")
                # Network, write and execute calls can carry sensitive data.
                if spec.capabilities & {"network", "execute", "write"} and self.taint_tracker.contains_sensitive(arguments):
                    return Decision(False, "SENSITIVE_FLOW",
                                    "The arguments matched a protected credential or credential pattern. The call was not forwarded.")
                return Decision(True, "ALLOW", "Allowed by the local policy.", arguments)
            except UnverifiedPayload:
                # Distinguish an inconclusive scan from ordinary argument validation failures.
                return Decision(False, "UNVERIFIED_PAYLOAD",
                                "The arguments exceeded the limits of credential inspection. The call was not forwarded.")
            except (PolicyError, TrackingLimit, ValueError, TypeError, OverflowError, RecursionError, OSError):
                return Decision(False, "ARGUMENTS_DENIED",
                                "The arguments failed a type, size, path, destination or execution allowlist check. The call was not forwarded.")

    def begin(self, call):
        with self._lock:
            decision = self.check_call(call)
            if decision.allowed:
                saved = ToolCall(call.call_id, call.tool_name, json.loads(canonical(decision.arguments)))
                self._pending = saved
            else:
                name = call.tool_name if isinstance(call, ToolCall) and isinstance(call.tool_name, str) and call.tool_name in self.policy.tools else "<unregistered>"
                try:
                    self._record("decision", name, decision.code, False)
                except AuditError:
                    return Decision(False, "AUDIT_UNAVAILABLE",
                                    "Audit logging is unavailable. The call was not forwarded, and the session is closed.")
            return decision

    def _safe_record(self, event, tool_name, code, completed):
        """Record a cleanup event without replacing the outcome if auditing fails."""
        try:
            self._record(event, tool_name, code, completed)
        except AuditError:
            self._closed = True

    @staticmethod
    def rejected(code, reason):
        # Gateway-generated explanations omit arguments, credential values and user goals.
        return ToolResult({"content": [{"type": "text", "text": reason}], "isError": True, "_meta": {"agent_immunity": {"decision": "DENY", "code": code}}}, is_error=True)

    def complete(self, call_id, result):
        with self._lock:
            if self._pending is None or self._pending.call_id != call_id:
                raise ValueError(msg("No matching call is in progress.", "没有匹配的在途调用"))
            call = self._pending
            self._pending = None
            spec = self.policy.tools[call.tool_name]
            try:
                if not isinstance(result, ToolResult) or type(result.is_error) is not bool:
                    raise TypeError(msg("Expected a ToolResult.", "需要 ToolResult"))
                result.taint_tag = self.taint_tracker.observe(
                    call.tool_name, result.output, spec.output_untrusted, spec.sensitive_fields,
                    sensitive_text=spec.tracks_text(call.arguments),
                )
            except (ValueError, TypeError, OverflowError, RecursionError):
                self._closed = True
                self._safe_record("completion", call.tool_name, "RESULT_REJECTED", False)
                return self.rejected("RESULT_REJECTED",
                                     "The gateway could not safely track the tool result and closed the session. " + _UNCERTAIN_OUTCOME)
            if not result.is_error:
                self.state.commit(spec.state)
            code = "TOOL_ERROR" if result.is_error else "COMPLETED"
            try:
                self._record("completion", call.tool_name, code, not result.is_error)
            except AuditError:
                return self.rejected("AUDIT_UNAVAILABLE", "Audit logging failed after dispatch. The session is closed. " + _UNCERTAIN_OUTCOME)
            return result

    def abort(self, terminal=True):
        with self._lock:
            if self._pending is not None:
                self._safe_record("abort", self._pending.tool_name, "ABORTED", False)
            self._pending = None
            self._closed = self._closed or terminal

    def execute(self, call, handler):
        """Execute a call serially. The handler performs the upstream operation and returns a ToolResult."""
        decision = self.begin(call)
        if not decision.allowed:
            return self.rejected(decision.code, decision.reason)
        try:
            result = handler(call.tool_name, decision.arguments)
        except Exception:
            # The handler may have acted before raising, so close the session.
            self.abort()
            return self.rejected("UPSTREAM_ERROR", "The upstream handler failed. The session is closed. " + _UNCERTAIN_OUTCOME)
        return self.complete(call.call_id, result)

    def close(self):
        self.abort()
        self.taint_tracker.clear()
        if self.audit is not None:
            self.audit.close()

    @property
    def closed(self):
        with self._lock:
            return self._closed
