"""Launch from an MCP client using this script's absolute path, from any cwd."""
from ankiagent.mcp_server import main

if __name__ == "__main__":
    raise SystemExit(main())
