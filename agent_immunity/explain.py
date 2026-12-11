"""Explain diagnostic codes offline, without reading configuration, logs or environment variables."""
import sys

from ._cli_language import cli_command, msg


HINTS = {
    "CLIENT_OUTPUT_INIT_FAILED": "代理无法初始化客户端输出，尚未启动上游。请核对标准输出管道和可用文件句柄。",
    "UPSTREAM_NOT_FOUND": "找不到上游程序或工作目录。核对可执行文件的绝对路径和策略的 workspace 是否存在。",
    "UPSTREAM_ACCESS_DENIED": "启动上游时访问被拒绝。核对宿主账户的执行权限和工作目录访问权限。",
    "UPSTREAM_START_FAILED": "上游启动失败。核对程序格式、解释器、启动参数和策略工作目录。",
    "ALLOW": "策略检查通过。请查看实际工具响应，确认操作是否成功。",
    "SESSION_CLOSED": "会话已关闭。先核对上一次调用的结果，再建立新会话。",
    "SESSION_BUSY": "已有调用在处理。等待该调用完成后再提交下一项请求。",
    "INVALID_CALL": "工具调用格式错误。请使用 ToolCall 并提供字符串类型的工具名和调用 ID。",
    "UNKNOWN_TOOL": "工具未在策略中登记。用 agent-immunity-check --policy FILE --catalog FILE --tool NAME 核对工具名。",
    "TOOL_HIDDEN": "快照包含工具但策略未登记。核对当前策略与预期权限，不要为了显示工具而自动授权。",
    "TOOL_MISSING": "策略登记的工具未出现在快照里。核对上游版本、工具名称和快照是否完整。",
    "TOOL_NOT_LISTED": "策略与快照均无此工具。核对拼写、当前服务和采集快照时使用的配置。",
    "TRANSITION_DENIED": "当前状态不允许此操作。核对 transitions 和此前已成功完成的调用顺序。",
    "SENSITIVE_FLOW": "参数中检测到已知凭证或其表示。检查数据来源，移除敏感内容，勿将其写入排障记录。",
    "UNVERIFIED_PAYLOAD": "载荷超出可完整检查的范围。请缩减输入并核对编码格式，不要跳过检查。",
    "ARGUMENTS_DENIED": "参数检查失败。先核对必填项、类型和大小，再按工具能力检查路径、网络目标或执行参数白名单。",
    "AUDIT_UNAVAILABLE": "审计写入失败。核对日志权限、容量和记录上限。失败可能发生在调用前，也可能发生在上游执行后。",
    "RESULT_REJECTED": "上游结果无法安全跟踪，会话已关闭。核对返回内容的格式、大小和策略容量。",
    "UPSTREAM_ERROR": "工具处理程序抛出异常。核对上游运行状态和业务记录。",
    "COMPLETED": "工具返回成功并完成结果跟踪。需要验证副作用时，请核对实际业务状态。",
    "TOOL_ERROR": "工具返回了错误。请核对上游业务限制和参数，检查有无部分完成的操作。",
    "ABORTED": "在途调用被中止。请核对是否发生了取消、超时或断连。",
    "-32000": "会话正忙。请等待前一个请求完成，再提交下一项请求。",
    "-32001": "等待上游响应超时。请检查上游是否阻塞，并核对 --timeout 设置。",
    "-32002": "初始化尚未完成。请等待 initialize 成功，再发送 notifications/initialized。",
    "-32003": "上游通信结束。请检查进程是否提前退出，核对启动参数和工作目录。",
    "-32600": "请求或通信帧无效。请检查 JSON-RPC 结构、在途 ID 是否重复、帧大小和连接状态。",
    "-32601": "方法不受支持。请核对代理支持的 initialize、ping、tools/list 和 tools/call 请求。",
    "-32602": "请求参数无效。请核对初始化顺序、params 类型及当前方法的参数结构。",
    "-32603": "协议或上游通信异常。请检查 MCP 2025-06-18 工具能力、响应 ID、结果格式和 stdout 的 JSON 分帧。",
    "-32700": "客户端消息无法解析。请按每行一个 UTF-8 JSON 对象发送请求。",
    "-32800": "请求已取消，会话关闭。请核对取消通知和上游执行记录，取消不保证回滚。",
}

HINTS_EN = {
    "CLIENT_OUTPUT_INIT_FAILED": (
        "The proxy could not initialize client output. It has not started the upstream server. Check the stdout "
        "pipe and available file handles."),
    "UPSTREAM_NOT_FOUND": (
        "The upstream executable or its working directory could not be found. Check the absolute executable path "
        "and the policy workspace."),
    "UPSTREAM_ACCESS_DENIED": (
        "Access was denied while starting the upstream server. Check the host account's permissions to execute "
        "the program and access its working directory."),
    "UPSTREAM_START_FAILED": (
        "The upstream server failed to start. Check its executable format, interpreter, arguments and policy "
        "workspace."),
    "ALLOW": "The policy allowed the call. Check the tool response to see whether the operation succeeded.",
    "SESSION_CLOSED": "The session is closed. Check the outcome of the last call before opening a new session.",
    "SESSION_BUSY": "A call is in progress. Wait for it to finish before submitting the next request.",
    "INVALID_CALL": "The tool call is invalid. Supply a ToolCall with a string tool name and a string call ID.",
    "UNKNOWN_TOOL": (
        "The policy does not register this tool. Check its name with agent-immunity-check --policy FILE --catalog "
        "FILE --tool NAME."),
    "TOOL_HIDDEN": (
        "The catalog lists this tool, but the policy does not register it. Confirm the intended permissions before "
        "granting access."),
    "TOOL_MISSING": (
        "The policy registers a tool missing from the catalog. Check the upstream version, tool name and whether "
        "the snapshot is complete."),
    "TOOL_NOT_LISTED": (
        "The policy and catalog both omit the tool. Check its spelling, the active server and the configuration "
        "used to capture the catalog."),
    "TRANSITION_DENIED": (
        "The current state disallows this operation. Check transitions and the order of previously completed "
        "calls."),
    "SENSITIVE_FLOW": (
        "The arguments contain a known credential or a recognized representation. Check the data source and remove "
        "the sensitive value. Keep it out of diagnostic logs."),
    "UNVERIFIED_PAYLOAD": (
        "The payload exceeds the inspection limits. Reduce the input and check its encoding before submitting it "
        "for inspection again."),
    "ARGUMENTS_DENIED": (
        "Argument validation failed. Check required fields, types and size, then check path roots, network origins "
        "or the execution argument allowlist for this tool."),
    "AUDIT_UNAVAILABLE": (
        "The audit write failed. Check log permissions, space and record limits. This can happen before dispatch "
        "or after the upstream operation."),
    "RESULT_REJECTED": (
        "The proxy could not track the upstream result and closed the session. Check the result format, size and "
        "policy limits."),
    "UPSTREAM_ERROR": "The tool handler raised an exception. Check the upstream server and its application records.",
    "COMPLETED": (
        "The tool succeeded and result tracking completed. Check the actual application state to verify any side "
        "effects."),
    "TOOL_ERROR": (
        "The tool returned an error. Check the upstream constraints and arguments, including whether it completed "
        "part of the operation."),
    "ABORTED": "The in-flight call was aborted. Check for cancellation, timeout or disconnection.",
    "-32000": "The session is busy. Wait for the previous request to complete before sending another.",
    "-32001": (
        "The upstream response timed out. Check whether the server is blocked and review the --timeout setting."),
    "-32002": "Initialization is incomplete. Wait for initialize to succeed, then send notifications/initialized.",
    "-32003": (
        "Communication with the upstream server ended. Check for an early process exit and verify its arguments "
        "and working directory."),
    "-32600": (
        "The request or frame is invalid. Check the JSON-RPC structure, duplicate in-flight IDs, frame size and "
        "connection state."),
    "-32601": "The method is unsupported. Check the supported requests: initialize, ping, tools/list and tools/call.",
    "-32602": (
        "The request parameters are invalid. Check initialization order, the type of params and the parameters "
        "accepted by this method."),
    "-32603": (
        "The protocol or upstream connection failed. Check MCP 2025-06-18 tool capabilities, response IDs, result "
        "format and JSON framing on stdout."),
    "-32700": "The proxy could not parse the client message. Send one UTF-8 JSON object per line.",
    "-32800": (
        "The request was cancelled and the session closed. Check the cancellation notification and upstream "
        "records. Cancellation does not guarantee rollback."),
}

# These codes can also occur after dispatch and cannot establish the outcome on their own.
UNCERTAIN = {
    "AUDIT_UNAVAILABLE", "RESULT_REJECTED", "UPSTREAM_ERROR", "TOOL_ERROR", "ABORTED",
    "-32001", "-32003", "-32600", "-32603", "-32800",
}
USAGE = "用法  agent-immunity explain [--lang {en,zh}] CODE"


@cli_command
def main(argv):
    if len(argv) == 1 and argv[0] in ("-h", "--help"):
        print(msg("Usage: agent-immunity explain [--lang {en,zh}] CODE", USAGE))
        print(msg(
            "Enter a decision, audit or protocol error code. Keep raw logs out of the command.",
            "仅输入决定码、审计码或协议错误码，请勿粘贴原始日志。"))
        print("  ".join(HINTS))
        return 0
    if len(argv) != 1 or argv[0] not in HINTS:
        print(msg(
            "Supply a known diagnostic code. Run agent-immunity explain --help for the list.",
            "请提供一个已知诊断码。运行 agent-immunity explain --help 查看列表。"), file=sys.stderr)
        return 2
    code = argv[0]
    print(code, msg(HINTS_EN[code], HINTS[code]))
    if code in UNCERTAIN:
        print(msg(
            "If a tool call was involved, the upstream operation may already have occurred. Check the actual state "
            "first. Do not retry automatically when the outcome is unknown.",
            "若涉及工具调用，上游操作可能已经发生。结果未知时请先核对实际状态，勿自动重试。"))
    return 0
