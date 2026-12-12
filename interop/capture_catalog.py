"""Compatibility wrapper for agent_immunity.capture. Existing commands and imports remain supported.

Use the installed agent-immunity-capture entry point or python -m agent_immunity.capture.
"""
from agent_immunity.capture import *  # noqa: F403
from agent_immunity.capture import main

if __name__ == "__main__":
    raise SystemExit(main())
