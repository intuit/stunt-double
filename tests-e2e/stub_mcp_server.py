"""Minimal stdio MCP server for the e2e tests. No network, standard library only.

Usage: python stub_mcp_server.py [--log PATH] [--fail exit|hang|garbage|error]

Each JSON-RPC method the server receives is appended to PATH, one per line, so a
test can check which requests reached the server.

--fail makes the server misbehave instead:
  exit     write to stderr and exit before reading anything
  hang     read requests but never answer
  garbage  answer every request with a line that is not JSON
  error    answer initialize, then return a JSON-RPC error for tools/list
"""

import json
import sys
import time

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


def arg(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


def main():
    log_path = arg("--log")
    fail = arg("--fail")

    if fail == "exit":
        sys.stderr.write("stub: cannot start, missing config\n")
        sys.exit(1)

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
        if fail == "hang":
            time.sleep(3600)
        elif fail == "garbage":
            sys.stdout.write("<html>502 Bad Gateway</html>\n")
            sys.stdout.flush()
        elif method == "initialize":
            reply(
                request["id"],
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "stub", "version": "0.0.1"},
                },
            )
        elif method == "tools/list" and fail == "error":
            sys.stdout.write(
                json.dumps(
                    {"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32603, "message": "backend down"}}
                )
                + "\n"
            )
            sys.stdout.flush()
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
