"""Shared test policies and synthetic inputs for temporary workspaces."""
import json
import tempfile
from pathlib import Path

from agent_immunity import Policy
from agent_immunity.dataset.scenarios import load_policy

FIXTURES = Path(__file__).parent / "fixtures"
DATA = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))


def temporary_directory():
    parent = Path(__file__).resolve().parents[1] / ".test-tmp"
    parent.mkdir(exist_ok=True)
    return tempfile.TemporaryDirectory(dir=parent)


def workspace(test):
    """A fresh path that lives through the test and its later cleanup callbacks."""
    directory = temporary_directory()
    test.addCleanup(directory.cleanup)
    return Path(directory.name)


def policy_data(root, origin=None):
    data = load_policy(root)
    if origin:
        data["tools"]["web_request"]["origins"] = [origin]
    return data


def policy(root):
    return Policy.from_dict(policy_data(root))
