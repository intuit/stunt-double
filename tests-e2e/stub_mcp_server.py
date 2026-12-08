"""Minimal stdio MCP server for the e2e tests. No network, standard library only.

Usage: python stub_mcp_server.py [--log PATH]

Each JSON-RPC method the server receives is appended to PATH, one per line, so a
test can check which requests reached the server.
"""

import json
import sys

TOOLS = [
    {
        "name": "get_invoice",
        "description": "Fetch an invoice by ID",
        "inputSchema": {
            "type": "object",
            "properties": {"invoice_id": {"type": "string"}},
            "required": ["invoice_id"],
        },
    },
    {
        "name": "list_customers",
        "description": "List customers, optionally filtered by status",
        "inputSchema": {
            "type": "object",
            "properties": {"status": {"type": "string"}},
        },
    },
]


def reply(request_id, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}) + "\n")
    sys.stdout.flush()


def main():
    log_path = sys.argv[sys.argv.index("--log") + 1] if "--log" in sys.argv else None

    for line in sys.stdin:
        if not line.strip():
            continue
        request = json.loads(line)
        method = request.get("method")
        if log_path:
            with open(log_path, "a") as log:
                log.write(f"{method}\n")
        if "id" not in request:
            continue  # notification
        if method == "initialize":
            reply(
                request["id"],
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "stub", "version": "0.0.1"},
                },
            )
        elif method == "tools/list":
            reply(request["id"], {"tools": TOOLS})
        elif method == "tools/call":
            reply(request["id"], {"content": [{"type": "text", "text": "real server answered"}]})
        else:
            sys.stdout.write(
                json.dumps({"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32601, "message": method}}) + "\n"
            )
            sys.stdout.flush()


if __name__ == "__main__":
    main()
