# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Stdio MCP server that only ANNOUNCES the tools of one request (stdlib only).

``claude`` needs an MCP server to offer the agent's tools to the model. Nothing runs here: the
gateway stops the CLI as soon as the model asks for a tool and the agent loop executes it, with
its own permissions and approvals. ``tools/call`` always fails, in case the CLI gets there first.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def reply(message: dict[str, Any], tools: list[dict[str, Any]]) -> dict[str, Any]:
    method = message.get("method")
    if method == "initialize":
        version = (message.get("params") or {}).get("protocolVersion") or "2025-06-18"
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "nexus", "version": "1"},
        }
    if method == "tools/list":
        return {"tools": tools}
    if method == "tools/call":
        return {"content": [{"type": "text", "text": "not executed here"}], "isError": True}
    return {}


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as fh:
        tools = json.load(fh)
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict) or "id" not in message:
            continue  # notification
        out = {"jsonrpc": "2.0", "id": message["id"], "result": reply(message, tools)}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
