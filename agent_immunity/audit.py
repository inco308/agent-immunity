"""Append decision records to a local JSONL audit log.

The log records whether a call was allowed or denied and its diagnostic code. It provides
no tamper protection, signing or remote aggregation. Arguments, results, user goals, policy
paths and origins are omitted. A write or capacity failure causes the engine to fail closed.
"""
from contextlib import suppress
import json
from pathlib import Path
import stat
import time

from ._cli_language import msg
from .core.policy import PolicyError, contained, resolved

RECORD_VERSION = 1
DEFAULT_MAX_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_RECORDS = 100000
# Accept a fixed set of event types so arbitrary strings cannot enter the log.
EVENTS = frozenset({"decision", "completion", "abort"})


class AuditError(RuntimeError):
    """Auditing is unavailable and the caller must fail closed."""


def audit_target(path, policy):
    """Require the audit path and every resolved link target to stay outside tool-writable roots.

    Check both the supplied path and intermediate link targets, even when the final resolved
    path is outside the writable directory.
    """
    target = Path(path).absolute()
    roots = {root for spec in policy.tools.values()
             if "write" in spec.capabilities for root in spec.roots}
    if not roots:
        return target
    pending, seen = [target], set()
    while pending:
        item = pending.pop()
        for part in (item, *item.parents):
            if part in seen:
                continue
            seen.add(part)
            try:
                actual = resolved(part)
            except PolicyError:
                continue
            if any(contained(part, root) or contained(actual, root) for root in roots):
                raise AuditError(msg("audit path crosses a tool-writable root", "审计路径经过工具可写根目录"))
            try:
                info = part.lstat()
                link = part.readlink() if stat.S_ISLNK(info.st_mode) or (
                    getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT) else None
            except OSError:
                continue
            if link is not None:
                pending.append(part.parent / link)
    return target


class AuditLog:
    """Append one decision per line using a fixed set of fields."""

    def __init__(self, path, max_bytes=DEFAULT_MAX_BYTES, max_records=DEFAULT_MAX_RECORDS,
                 clock=time.time):
        if type(max_bytes) is not int or not 1024 <= max_bytes <= 1024 * 1024 * 1024:
            raise ValueError(msg("audit byte limit must be between 1 KiB and 1 GiB", "审计文件上限必须介于 1 KiB 与 1 GiB 之间"))
        if type(max_records) is not int or not 1 <= max_records <= 10000000:
            raise ValueError(msg("audit record limit must be between 1 and 10000000", "审计记录上限必须介于 1 与 1000 万之间"))
        self.path = Path(path)
        self.max_bytes = max_bytes
        self.max_records = max_records
        self._clock = clock
        self._records = 0
        self._bytes = 0
        self._stream = None
        self._closed = False
        try:
            # Open at startup to detect an unwritable log before serving calls.
            self._stream = self.path.open("a", encoding="utf-8", newline="\n")
            self._bytes = self.path.stat().st_size
            self._records = self._resume_sequence()
        except OSError as exc:
            raise AuditError(msg("Cannot write audit file: {}", "审计文件无法写入: {}").format(self.path.name)) from exc

    def _resume_sequence(self):
        """Resume the sequence number from the final 4 KiB of the existing log."""
        if self._bytes == 0:
            return 0
        try:
            with self.path.open("rb") as stream:
                stream.seek(max(0, self._bytes - 4096))
                tail = stream.read().decode("utf-8", errors="replace")
            last = [line for line in tail.splitlines() if line.strip()][-1]
            sequence = json.loads(last).get("seq")
            return sequence if type(sequence) is int and sequence >= 0 else 0
        except (OSError, ValueError, IndexError):
            return 0

    def write(self, event, tool_name, code, completed):
        """Append one decision using only the fields defined by the audit schema."""
        if self._closed:
            raise AuditError("审计已关闭")
        if event not in EVENTS:
            raise ValueError("未知审计事件类型")
        if not isinstance(tool_name, str) or not isinstance(code, str) or type(completed) is not bool:
            raise ValueError("审计字段类型不符")
        if self._records >= self.max_records:
            raise AuditError("审计记录数已达上限")
        record = {
            "v": RECORD_VERSION,
            "seq": self._records + 1,
            "ts": round(self._clock(), 6),
            "event": event,
            "tool": tool_name,
            "code": code,
            "completed": completed,
        }
        line = json.dumps(record, ensure_ascii=True, sort_keys=True) + "\n"
        encoded = len(line.encode("utf-8"))
        if self._bytes + encoded > self.max_bytes:
            raise AuditError("审计文件已达大小上限")
        try:
            self._stream.write(line)
            # Flush each row to limit loss on a process crash. Without fsync, power loss can still drop the tail.
            self._stream.flush()
        except (OSError, ValueError) as exc:
            raise AuditError("审计写入失败") from exc
        self._records += 1
        self._bytes += encoded
        return record

    @property
    def records(self):
        return self._records

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._stream is not None:
            with suppress(OSError):
                self._stream.close()
            self._stream = None
