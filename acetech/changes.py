"""A proposed data change: checked, shown, and turned into SQL by us, never by Claude.

Claude names a table, the rows (`match`) and the new values (`set`). It never writes SQL.
"""
import hashlib
import json
import math
import re
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import psycopg
from psycopg import sql

from .querytool import _plain

TABLES = frozenset({"Customer", "CustomerSite", "Equipment", "Ticket", "AmcContract", "AmcScheduledVisit", "RegionMapping"})
NEVER_SET = {"*": {"id", "createdAt"}, "Ticket": {"status", "closedAt", "ticketNo"}}
MAX_ROWS = 50
IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,62}$")
KEYS = {"op", "table", "match", "set", "reason"}


class Refused(Exception):
    """The change is not allowed or cannot be shown safely; the message says why."""


@dataclass
class Preview:
    rows_before: List[dict]
    rows_after: List[dict]
    sql_text: str


def _scalar(v: Any) -> bool:
    if v is None or isinstance(v, (bool, int, str)):
        return not isinstance(v, str) or len(v) <= 2000
    return isinstance(v, float) and math.isfinite(v)


def validate(change: Any) -> Dict[str, Any]:
    """The canonical form of a change, or Refused."""
    if not isinstance(change, dict) or set(change) != KEYS:
        raise Refused("A change needs exactly: op, table, match, set, reason.")
    op, table, match, new, reason = (change[k] for k in ("op", "table", "match", "set", "reason"))
    if op not in ("update", "insert"):
        raise Refused("Only update and insert are allowed.")
    if table not in TABLES:
        raise Refused("Changes to %r are not allowed. Allowed tables: %s." % (table, ", ".join(sorted(TABLES))))
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise Refused("Give a reason of up to 500 characters.")
    if not isinstance(match, dict) or not isinstance(new, dict):
        raise Refused("match and set must be objects.")
    if op == "update" and not match:
        raise Refused("An update needs a match, so that it cannot touch every row.")
    if op == "insert" and match:
        raise Refused("An insert has no match.")
    if not new:
        raise Refused("Nothing to set.")
    blocked = set(NEVER_SET["*"]) | NEVER_SET.get(table, set())
    if op == "insert":
        blocked.discard("id")
    for col in list(match) + list(new):
        if not isinstance(col, str) or not IDENT.match(col):
            raise Refused("%r is not a column name." % (col,))
    for col, value in new.items():
        if col in blocked:
            raise Refused("%s.%s cannot be set through the agent." % (table, col))
        if not _scalar(value):
            raise Refused("The value for %s must be text, a number, true/false or null." % col)
    for col, value in match.items():
        values = value if isinstance(value, list) else [value]
        if isinstance(value, list) and not 1 <= len(value) <= MAX_ROWS:
            raise Refused("A list for %s must hold 1 to %d values." % (col, MAX_ROWS))
        if not all(_scalar(v) and (v is not None or not isinstance(value, list)) for v in values):
            raise Refused("The match for %s must be a value or a list of values." % col)
    return {"match": dict(sorted(match.items())), "op": op, "reason": reason.strip(), "set": dict(sorted(new.items())), "table": table}


def code_of(change: Dict[str, Any]) -> str:
    """The approval code: it changes when anything in the change changes."""
    return hashlib.sha256(json.dumps(change, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:8]


def _value(v: Any, params: Optional[list]) -> sql.Composable:
    if params is None:
        return sql.Literal(v)
    params.append(v)
    return sql.Placeholder()


def _where(match: Dict[str, Any], params: Optional[list]) -> sql.Composable:
    parts = []
    for col, v in match.items():
        ident = sql.Identifier(col)
        if v is None:
            parts.append(sql.SQL("{} IS NULL").format(ident))
        elif isinstance(v, list):
            parts.append(sql.SQL("{} IN ({})").format(ident, sql.SQL(", ").join(_value(x, params) for x in v)))
        else:
            parts.append(sql.SQL("{} = {}").format(ident, _value(v, params)))
    return sql.SQL(" AND ").join(parts)


def statement(change: Dict[str, Any], has_updated_at: bool, params: Optional[list] = None) -> sql.Composable:
    """The one statement for a change. With `params` a list, values become placeholders and are appended to it;
    with None they are quoted in place (for showing to the owner)."""
    table = sql.Identifier(change["table"])
    values = dict(change["set"])
    if has_updated_at and "updatedAt" not in values:
        values["updatedAt"] = None  # replaced by now() below
    sets = []
    for col, v in values.items():
        sets.append(sql.SQL("now()") if col == "updatedAt" and col not in change["set"] else _value(v, params))
    cols = list(values)
    if change["op"] == "insert":
        return sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            table, sql.SQL(", ").join(map(sql.Identifier, cols)), sql.SQL(", ").join(sets))
    assignments = sql.SQL(", ").join(sql.SQL("{} = {}").format(sql.Identifier(c), s) for c, s in zip(cols, sets))
    return sql.SQL("UPDATE {} SET {} WHERE {}").format(table, assignments, _where(change["match"], params))


def columns(conn, table: str) -> Dict[str, Tuple[str, Optional[str]]]:
    rows = conn.execute("SELECT column_name, data_type, column_default FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = %s", (table,)).fetchall()
    return {name: (kind, default) for name, kind, default in rows}


def prepare(dsn: str, change: Any) -> Tuple[Dict[str, Any], Preview]:
    """Check a change against the database (read-only), fill in an id for a new row when the table
    has none by default, and show what would happen. Returns the final change and its preview."""
    c = validate(change)
    with psycopg.connect(dsn, autocommit=False, connect_timeout=10) as conn:
        conn.read_only = True
        try:
            cols = columns(conn, c["table"])
            if "id" not in cols:
                raise Refused("Table %s has no id column, so its rows cannot be saved and restored." % c["table"])
            for col in list(c["set"]) + list(c["match"]):
                if col not in cols:
                    raise Refused("Table %s has no column %s." % (c["table"], col))
            if c["op"] == "insert":
                kind, default = cols["id"]
                if "id" not in c["set"] and default is None and kind in ("text", "character varying", "uuid"):
                    c["set"] = dict(sorted({**c["set"], "id": str(uuid.uuid4())}.items()))
                before, after = [], [dict(c["set"])]
            else:
                params: list = []
                cur = conn.execute(sql.SQL("SELECT * FROM {} WHERE {} ORDER BY id LIMIT %s").format(
                    sql.Identifier(c["table"]), _where(c["match"], params)), params + [MAX_ROWS + 1])
                names = [d.name for d in cur.description]
                found = [dict(zip(names, r)) for r in cur.fetchall()]
                if not found:
                    raise Refused("The match finds no rows.")
                if len(found) > MAX_ROWS:
                    raise Refused("This would change more than %d rows. Narrow the match." % MAX_ROWS)
                before = [{k: _plain(v) for k, v in r.items()} for r in found]
                after = [{**r, **c["set"]} for r in before]
            text = statement(c, "updatedAt" in cols).as_string(conn)
        finally:
            conn.rollback()
    return c, Preview(before, after, text)
