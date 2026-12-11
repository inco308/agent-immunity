"""比较实际装载的策略及会话可见目录。摘要只用于一致性核对，不提供来源认证。"""
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from hashlib import sha256
from pathlib import Path
import re

from .capture import PROTOCOL_VERSION, strip_annotations
from .core.policy import ToolPolicy, canonical


def _policy_value(value):
    # asdict 会尝试深拷贝只读映射，逐字段读取也能覆盖以后新增的策略字段。
    if is_dataclass(value):
        data = {field.name: _policy_value(getattr(value, field.name)) for field in fields(value)}
        # 未启用按目录跟踪的策略仍可核对新增此字段之前采集的证据。
        if isinstance(value, ToolPolicy) and not value.sensitive_text_roots:
            data.pop("sensitive_text_roots", None)
        return data
    if isinstance(value, Mapping):
        return {name: _policy_value(item) for name, item in value.items()}
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, frozenset):
        return sorted((_policy_value(item) for item in value), key=canonical)
    if isinstance(value, tuple):
        return [_policy_value(item) for item in value]
    return value


def _digest(value):
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def policy_digest(policy):
    """覆盖生效配置及已解析的工作区和授权根目录，不重新读取磁盘。"""
    return _digest(_policy_value(policy))


def catalog_digest(catalog, policy=None):
    """对工具名和输入声明取摘要。传入策略时只比较代理会公开的视图。"""
    if policy is not None:
        catalog = {name: spec.input_schema() for name, spec in policy.tools.items() if name in catalog}
    return _digest({name: strip_annotations(schema) for name, schema in catalog.items()})


def _valid_call(call, proxied):
    if proxied:
        if not isinstance(call.get("decision"), str) or not call["decision"].strip():
            return False
    elif "decision" in call:
        return False
    return (isinstance(call.get("tool"), str) and bool(call["tool"].strip())
            and isinstance(call.get("arguments"), dict) and type(call.get("is_error")) is bool
            and isinstance(call.get("text"), str) and "json" in call and "structured" in call
            and isinstance(call.get("shape"), dict)
            and all(isinstance(value, str) for value in call["shape"].values()))


def check_evidence(document, catalog, policy):
    """仅核对观测与当前输入的一致性，不信任文件中自报的验证结论。"""
    upstream = document.get("upstream", {})
    invalid = {"status": "invalid", "reason": "观测来源或证据格式无效，请重新采集"}
    if not isinstance(upstream, dict) or type(upstream.get("proxied", False)) is not bool:
        return invalid
    if "evidence" not in document:
        return {"status": "missing", "reason": "缺少来源证据，请用 --record-evidence 重新采集"}
    item = document["evidence"]
    proxied = upstream.get("proxied")
    if (not isinstance(item, dict) or type(proxied) is not bool
            or type(item.get("version")) is not int or item["version"] != 1
            or document.get("scope") != "UPSTREAM_OBSERVATIONS"):
        return invalid
    if not all(_valid_call(call, proxied) for call in document["calls"]):
        return {"status": "invalid", "reason": "观测调用记录不完整或判定来源不符"}
    details = {key: item.get(key) for key in ("agent_immunity", "server_name", "server_version", "protocol_version")}
    details["mcp_sdk"] = upstream.get("mcp_sdk")
    if any(not isinstance(value, str) or not value.strip() or len(value) > 256 for value in details.values()):
        return invalid
    if proxied and details["protocol_version"] != PROTOCOL_VERSION:
        return invalid
    if not proxied and ("policy_sha256" not in item or item["policy_sha256"] is not None):
        return invalid
    for key in ("catalog_sha256", "policy_sha256") if proxied else ("catalog_sha256",):
        if not isinstance(item.get(key), str) or not re.fullmatch("[0-9a-f]{64}", item[key]):
            return invalid
    result = {**details, "scope": "proxy_visible" if proxied else "direct",
              "catalog_sha256": item["catalog_sha256"], "policy_sha256": item["policy_sha256"]}
    try:
        if proxied and (policy is None or policy_digest(policy) != item["policy_sha256"]):
            return {**result, "status": "mismatch", "reason": "观测使用的生效策略与演练策略不符"}
        if catalog_digest(catalog, policy if proxied else None) != item["catalog_sha256"]:
            return {**result, "status": "mismatch", "reason": "观测的可见工具目录与演练输入不符"}
    except (ValueError, RecursionError):
        return {"status": "invalid", "reason": "无法计算策略或目录摘要"}
    return {**result, "status": "matched"}
