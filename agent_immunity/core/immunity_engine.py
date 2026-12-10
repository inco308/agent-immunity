"""工具调用事务：准备、完成与终止。进程内宿主必须是受信方。"""
import json
import threading
from collections import deque
from .models import AuditEvent, Decision, ToolCall, ToolResult
from .policy import Policy, PolicyError, canonical
from .state_machine import SessionState
from .taint_tracker import TaintTracker, TrackingLimit, UnverifiedPayload
from ..audit import AuditError, AuditLog

class DynamicImmunityEngine:
    def __init__(self, policy: Policy, user_goal="", audit=None, *, protected_values=()):
        if not isinstance(policy, Policy):
            raise TypeError("0.2 必须传入受信 Policy；不再从 user_goal 推断权限")
        if audit is not None and not isinstance(audit, AuditLog):
            raise TypeError("audit 必须是 AuditLog 或 None")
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
        """同时写入内存事件与（可选的）审计文件；审计失败按失败关闭处理。"""
        self.events.append(AuditEvent(tool_name, code, completed))
        if self.audit is None or self._audit_failed:
            return
        try:
            self.audit.write(event, tool_name, code, completed)
        except AuditError:
            # 审计写不进去就无法事后核对：结束会话，且不再重复尝试。
            self._audit_failed = True
            self._closed = True
            raise

    def check_call(self, call: ToolCall) -> Decision:
        with self._lock:
            if self._closed:
                return Decision(False, "SESSION_CLOSED", "会话已结束")
            if self._pending is not None:
                return Decision(False, "SESSION_BUSY", "同一会话仅允许一个在途调用")
            if not isinstance(call, ToolCall) or not isinstance(call.tool_name, str) or not isinstance(call.call_id, str):
                return Decision(False, "INVALID_CALL", "工具调用格式错误")
            spec = self.policy.tools.get(call.tool_name)
            if spec is None:
                return Decision(False, "UNKNOWN_TOOL", "工具未在本地策略登记")
            try:
                arguments = self.policy.validate_arguments(spec, call.arguments)
                if not self.state.allows(spec.state):
                    return Decision(False, "TRANSITION_DENIED", "显式状态策略不允许此操作")
                # 网络读取、写入和执行均可能成为敏感数据通道。
                if spec.capabilities & {"network", "execute", "write"} and self.taint_tracker.contains_sensitive(arguments):
                    return Decision(False, "SENSITIVE_FLOW", "检测到凭证内容或已知凭证表示")
                return Decision(True, "ALLOW", "符合本地策略", arguments)
            except UnverifiedPayload:
                # 与"参数不合法"分开：调用方需要知道该改参数还是该改可验证范围。
                return Decision(False, "UNVERIFIED_PAYLOAD", "载荷超出可完整验证的范围，无法确认是否含凭证")
            except (PolicyError, TrackingLimit, ValueError, TypeError, OverflowError, RecursionError, OSError):
                return Decision(False, "ARGUMENTS_DENIED", "参数类型、大小、路径、目标或执行白名单检查失败")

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
                    return Decision(False, "AUDIT_UNAVAILABLE", "审计不可用，已拒绝该调用并结束会话")
            return decision

    def _safe_record(self, event, tool_name, code, completed):
        """收尾路径上的记录：审计失败只关闭会话，不改变已经确定的返回值。"""
        try:
            self._record(event, tool_name, code, completed)
        except AuditError:
            self._closed = True

    @staticmethod
    def rejected(code, reason):
        # 错误文本不回显原参数、凭证值或用户目标。
        return ToolResult({"content": [{"type": "text", "text": reason}], "isError": True, "_meta": {"agent_immunity": {"decision": "DENY", "code": code}}}, is_error=True)

    def complete(self, call_id, result):
        with self._lock:
            if self._pending is None or self._pending.call_id != call_id:
                raise ValueError("没有匹配的在途调用")
            call = self._pending
            self._pending = None
            spec = self.policy.tools[call.tool_name]
            try:
                if not isinstance(result, ToolResult) or type(result.is_error) is not bool:
                    raise TypeError("需要 ToolResult")
                result.taint_tag = self.taint_tracker.observe(
                    call.tool_name, result.output, spec.output_untrusted, spec.sensitive_fields,
                    sensitive_text=spec.tracks_text(call.arguments),
                )
            except (ValueError, TypeError, OverflowError, RecursionError):
                self._closed = True
                self._safe_record("completion", call.tool_name, "RESULT_REJECTED", False)
                return self.rejected("RESULT_REJECTED", "结果无法安全跟踪，会话已关闭；上游操作可能已经发生")
            if not result.is_error:
                self.state.commit(spec.state)
            code = "TOOL_ERROR" if result.is_error else "COMPLETED"
            try:
                self._record("completion", call.tool_name, code, not result.is_error)
            except AuditError:
                return self.rejected("AUDIT_UNAVAILABLE", "审计不可用，会话已关闭；上游操作可能已经发生")
            return result

    def abort(self, terminal=True):
        with self._lock:
            if self._pending is not None:
                self._safe_record("abort", self._pending.tool_name, "ABORTED", False)
            self._pending = None
            self._closed = self._closed or terminal

    def execute(self, call, handler):
        """适合串行宿主；handler 负责真实副作用与 ToolResult。"""
        decision = self.begin(call)
        if not decision.allowed:
            return self.rejected(decision.code, decision.reason)
        try:
            result = handler(call.tool_name, decision.arguments)
        except Exception:
            # 无法判定异常发生于副作用之前还是之后，保守关闭会话。
            self.abort()
            return self.rejected("UPSTREAM_ERROR", "执行异常，会话已关闭；不保证副作用已回滚")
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
