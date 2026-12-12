"""Load the packaged deterministic rule fixtures without model calls, file mutations or network requests."""
import json
from importlib.resources import files

def load_cases():
    return json.loads(files("agent_immunity.dataset").joinpath("cases.json").read_text(encoding="utf-8"))

def load_policy(workspace):
    data = json.loads(files("agent_immunity.dataset").joinpath("policy.json").read_text(encoding="utf-8"))
    data["workspace"] = str(workspace)
    return data
