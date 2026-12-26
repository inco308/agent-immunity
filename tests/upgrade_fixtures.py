"""Time-server snapshots and synthetic per-session observations used by the CLI and offline comparisons."""
from agent_immunity import Policy, __version__, doctor, evidence
from tests.support import FIXTURES as ROOT

FIXTURES = ROOT / "upgrade"
POLICY = FIXTURES / "policy.json"
CATALOG = FIXTURES / "catalog-2025.9.25.json"
CANDIDATE = FIXTURES / "policy-synthetic-locale.json"
UPGRADED = FIXTURES / "catalog-synthetic-strictened.json"


def document(policy_path=POLICY, catalog_path=CATALOG):
    policy = Policy.load(policy_path) if policy_path else None
    return {
        "schema_version": 1, "scope": "UPSTREAM_OBSERVATIONS",
        "upstream": {"proxied": policy is not None, "mcp_sdk": "1.30.0"},
        "calls": [{"id": "convert", "tool": "convert_time", "decision": "PASS", "arguments": {"a": 1},
                   "is_error": False, "shape": {"text": "string"}, "text": "ok", "json": None, "structured": None}],
        "evidence": {
            "version": 1, "agent_immunity": __version__, "protocol_version": "2025-06-18",
            "server_name": "clock", "server_version": "1",
            "catalog_sha256": evidence.catalog_digest(doctor.read_catalog(catalog_path), policy),
            "policy_sha256": evidence.policy_digest(policy) if policy else None,
        },
    }
