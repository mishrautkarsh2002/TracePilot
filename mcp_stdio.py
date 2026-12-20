"""Minimal JSON-RPC MCP tools over stdio. No writes or remote calls."""
import json
import sys
import sqlite3
from pathlib import Path
from server import DB

TOOLS = [
    {"name": "recent_incidents", "description": "List the latest 20 TracePilot investigations.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "diagnosis", "description": "Get ranked hypotheses and evidence IDs without raw logs.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "integer", "minimum": 1}},
                     "required": ["id"], "additionalProperties": False}},
]


def query(params):
    name, args = params["name"], params.get("arguments", {})
    con = sqlite3.connect(Path(DB).resolve().as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        if name == "recent_incidents" and args == {}:
            return [dict(r) for r in con.execute("SELECT id,state,created FROM incidents ORDER BY id DESC LIMIT 20")]
        if name == "diagnosis" and isinstance(args, dict) and set(args) == {"id"} and type(args["id"]) is int:
            r = con.execute("SELECT report FROM incidents WHERE id=? AND state='ready'", (args["id"],)).fetchone()
            if r:
                return json.loads(r["report"])
        raise ValueError()
    finally:
        con.close()


def handle(msg):
    if not isinstance(msg, dict) or "id" not in msg:
        return
    packet = {"jsonrpc": "2.0", "id": msg["id"]}
    method = msg.get("method")
    if method == "initialize":
        result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "TracePilot", "version": "0.1.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            result = {"content": [{"type": "text", "text": json.dumps(query(msg["params"]))}]}
        except (KeyError, TypeError, ValueError, sqlite3.Error, OverflowError):
            result = {"isError": True, "content": [{"type": "text", "text": "Invalid request or report unavailable"}]}
    else:
        return dict(packet, error={"code": -32601, "message": "Method not found"})
    return dict(packet, result=result)


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            response = handle(json.loads(line))
        except ValueError:
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if response:
            print(json.dumps(response), flush=True)
