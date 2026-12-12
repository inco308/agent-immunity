"""Compatibility wrapper for agent_immunity.drill.

Use the installed agent-immunity-drill command or python -m agent_immunity.drill.
"""
from agent_immunity.drill import *  # noqa: F403
from agent_immunity.drill import main

if __name__ == "__main__":
    raise SystemExit(main())
