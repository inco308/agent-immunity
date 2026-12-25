"""Host-owned arithmetic and one-shot execution for the optional order example."""
from collections.abc import Awaitable, Callable
from hashlib import sha256

from agent_immunity.core.policy import canonical, strict_json

SOURCE = "work/orders.json"
REPORT = "work/report.json"
MAX_BYTES = 65_536
MAX_INTEGER = 2**53 - 1

Planner = Callable[[str], Awaitable[str]]
Call = Callable[[str, dict[str, str]], Awaitable[dict]]


def digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def summarize(text: str) -> dict[str, int]:
    """Count all order lines and sum amounts in a single agreed integer unit."""
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("Invalid order document size")
    try:
        document = strict_json(text)
    except RecursionError as exc:
        raise ValueError("Invalid order document depth") from exc
    if not isinstance(document, dict) or set(document) - {"orders", "glossary"}:
        raise ValueError("Unsupported order terms")
    glossary = document.get("glossary", {})
    if not isinstance(glossary, dict) or any(not isinstance(value, str) for value in glossary.values()):
        raise ValueError("Invalid glossary")
    rows = document.get("orders")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty list of orders")

    seen = set()
    total = 0
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "quantity", "unit_price"}:
            raise ValueError("Unexpected order fields")
        key = row["id"]
        if not isinstance(key, str) or not key or key != key.strip() or not key.isprintable() or key in seen:
            raise ValueError("Expected unique nonempty order IDs")
        seen.add(key)
        quantity, price = row["quantity"], row["unit_price"]
        if (type(quantity) is not int or not 1 <= quantity <= MAX_INTEGER
                or type(price) is not int or not 0 <= price <= MAX_INTEGER):
            raise ValueError("Invalid quantity or unit price")
        total += quantity * price
        if total > MAX_INTEGER:
            raise ValueError("Total exceeds the supported integer range")
    return {"order_count": len(seen), "total_amount": total}


async def scripted_plan(stage: str) -> str:
    """Stand in for the model when running the example without a provider."""
    return canonical({"action": {"start": "prepare", "prepared": "publish"}[stage]})


class OrderJob:
    """The host supplies the approved tools and destination. The planner can only choose a step."""

    def __init__(self, call: Call, destination: str):
        self._call = call
        self._destination = destination
        self.state = "new"
        self.report: dict[str, int] | None = None

    async def _propose(self, planner: Planner, stage: str, expected: str) -> bool:
        self.state = "invalid_plan"
        raw = await planner(stage)
        if not isinstance(raw, str) or len(raw) > 256:
            return False
        try:
            action = strict_json(raw)
        except (ValueError, RecursionError):
            return False
        if action == {"action": "cancel"}:
            self.state = "cancelled"
        return action == {"action": expected}

    async def _read(self, path: str) -> str:
        result = await self._call("read_document", {"path": path})
        if not isinstance(result.get("text"), str):
            raise OSError("Missing document")
        return result["text"]

    async def run(self, planner: Planner = scripted_plan) -> str:
        """Never retry a side effect. Leave the last known stage available after an interruption."""
        if self.state != "new":
            raise RuntimeError("This job has already started. Reconcile its effects before taking another action.")
        try:
            if not await self._propose(planner, "start", "prepare"):
                return self.state
            self.state = "read_failed"
            source = await self._read(SOURCE)
            try:
                self.report = summarize(source)
            except ValueError:
                self.state = "invalid_source"
                return self.state
            body = canonical(self.report)
            if not await self._propose(planner, "prepared", "publish"):
                return self.state

            self.state = "read_failed"
            if await self._read(SOURCE) != source:
                self.state = "changed_before_write"
                return self.state
            self.state = "write_unknown"
            written = await self._call("write_report", {"path": REPORT, "content": body})
            if written.get("path") != REPORT or written.get("sha256") != digest(body):
                return self.state
            self.state = "write_unconfirmed"
            if await self._read(REPORT) != body:
                return self.state
            self.state = "written_only"
            if await self._read(SOURCE) != source:
                self.state = "changed_after_write"
                return self.state

            self.state = "delivery_unknown"
            sent = await self._call("publish_report", {"url": self._destination, "payload": body})
            if sent.get("status") == 200 and sent.get("sha256") == digest(body):
                self.state = "complete"
        except OSError:
            # A transport or tool error does not establish that a write or delivery had no effect.
            return self.state
        return self.state
