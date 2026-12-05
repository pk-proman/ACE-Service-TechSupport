"""One read-only database query, and an MCP server (stdio) that exposes it as the tool `query`.

The database login is the real protection: it has SELECT only. This code adds a row cap,
one statement per call, and a rollback after every call.
"""
import json
import os
import re
import sys

import psycopg

LIMIT = 50
CELL_LIMIT = 2000


def _plain(v):
    if v is None or isinstance(v, (bool, int, float)):
        return v
    text = json.dumps(v, default=str) if isinstance(v, (dict, list)) else str(v)
    return text if len(text) <= CELL_LIMIT else text[:CELL_LIMIT] + "…"


def _clean(message: str) -> str:
    return re.sub(r"(://[^:/@\s]+:)[^@\s]+@", r"\1***@", message).strip()[:1000]


def run_query(dsn: str, sql: str, limit: int = LIMIT) -> dict:
    try:
        with psycopg.connect(dsn, autocommit=False, connect_timeout=10) as conn:
            conn.read_only = True
            try:
                # prepare=True uses the extended protocol, which allows one statement only.
                cur = conn.execute(sql, prepare=True)
                if cur.description is None:
                    return {"error": "Only queries that return rows are allowed."}
                rows = cur.fetchmany(limit + 1)
                return {
                    "columns": [c.name for c in cur.description],
                    "rows": [[_plain(v) for v in row] for row in rows[:limit]],
                    "truncated": len(rows) > limit,
                }
            finally:
                conn.rollback()
    except Exception as e:  # every failure goes back to the caller as text
        return {"error": _clean(str(e))}


TOOL = {
    "name": "query",
    "description": "Run one read-only SQL query (PostgreSQL) on the live portal database. At most 50 rows are returned; "
                   "'truncated': true means there were more.",
    "inputSchema": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]},
}


def _handle(method: str, params: dict):
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "ace", "version": "1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call" and params.get("name") == "query":
        result = run_query(os.environ.get("ACE_RO_DSN", ""), str(params.get("arguments", {}).get("sql", "")))
        return {"content": [{"type": "text", "text": json.dumps(result)}], "isError": "error" in result}
    raise LookupError(method)


def main() -> None:
    for line in sys.stdin:
        try:
            msg = json.loads(line)
            if "id" not in msg:
                continue  # notification
            out = {"jsonrpc": "2.0", "id": msg["id"]}
            try:
                out["result"] = _handle(msg.get("method", ""), msg.get("params") or {})
            except LookupError:
                out["error"] = {"code": -32601, "message": "Method not found"}
        except (ValueError, TypeError, AttributeError):
            continue
        print(json.dumps(out), flush=True)


if __name__ == "__main__":
    main()
