"""Apply an approved data change, only if the rows are still exactly as the owner was shown them."""
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List

import psycopg
from psycopg import sql

from . import runner
from .changes import MAX_ROWS, _where, columns, statement
from .querytool import _plain


@dataclass
class Result:
    ok: bool
    message: str
    after: List[dict] = field(default_factory=list)


def _norm(rows: List[dict]) -> List[dict]:
    """Rows as the owner saw them: plain values, after a trip through JSON."""
    return json.loads(json.dumps([{k: _plain(v) for k, v in r.items()} for r in rows], default=str))


def _fetch(cur) -> List[dict]:
    names = [d.name for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def apply(dsn: str, change: Dict[str, Any], expected_before: List[dict]) -> Result:
    try:
        with psycopg.connect(dsn, autocommit=False, connect_timeout=10) as conn:
            try:
                table = sql.Identifier(change["table"])
                has_updated = "updatedAt" in columns(conn, change["table"])
                params: list = []
                if change["op"] == "update":
                    cur = conn.execute(sql.SQL("SELECT * FROM {} WHERE {} ORDER BY id LIMIT %s FOR UPDATE").format(
                        table, _where(change["match"], params)), params + [MAX_ROWS + 1])
                    now = _fetch(cur)
                    if _norm(now) != expected_before:
                        conn.rollback()
                        return Result(False, "The rows changed since you were shown them (%d then, %d now). Nothing was written. "
                                             "Ask for the change again to see the current rows." % (len(expected_before), len(now)))
                    params = []
                    cur = conn.execute(statement(change, has_updated, params), params)
                    if cur.rowcount != len(now):
                        conn.rollback()
                        return Result(False, "The statement touched %d rows, not the %d shown. Nothing was written." % (cur.rowcount, len(now)))
                    ids = [r["id"] for r in now]
                    after = _fetch(conn.execute(sql.SQL("SELECT * FROM {} WHERE id IN ({}) ORDER BY id").format(
                        table, sql.SQL(", ").join(sql.Placeholder() * len(ids))), ids))
                else:
                    stmt = sql.SQL("{} RETURNING *").format(statement(change, has_updated, params))
                    cur = conn.execute(stmt, params)
                    after = _fetch(cur)
                    if len(after) != 1:
                        conn.rollback()
                        return Result(False, "The insert did not create exactly one row. Nothing was written.")
                conn.commit()
                return Result(True, "Done: %d row(s) %s." % (len(after), "changed" if change["op"] == "update" else "added"), _norm(after))
            except Exception:
                conn.rollback()
                raise
    except psycopg.Error as e:
        return Result(False, "The database refused the change, and nothing was written: %s" % runner.redact(str(e).strip()[:300]))


def undo_of(change: Dict[str, Any], before: List[dict]) -> List[Dict[str, Any]]:
    """Changes that put the old values back, one per distinct set of old values. Inserts have none."""
    if change["op"] != "update":
        return []
    groups: Dict[str, Dict[str, Any]] = {}
    for row in before:
        old = {col: row[col] for col in change["set"]}
        g = groups.setdefault(json.dumps(old, sort_keys=True), {"values": old, "ids": []})
        g["ids"].append(row["id"])
    return [{"match": {"id": g["ids"]}, "op": "update", "reason": "Undo: " + change["reason"][:480],
             "set": dict(sorted(g["values"].items())), "table": change["table"]} for g in groups.values()]
