"""Legacy entry point for the stdio proxy. Supply --policy and the upstream command."""
from agent_immunity.mcp_stdio import main

if __name__ == "__main__":
    raise SystemExit(main())
