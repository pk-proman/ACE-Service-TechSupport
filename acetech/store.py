"""Request records in SQLite. One connection per call, so it is thread-safe."""
import contextlib
import json
import sqlite3
import time
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS request (
  id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL, title TEXT NOT NULL,
  run_id TEXT NOT NULL, session_id TEXT, pending TEXT NOT NULL,
  conversation TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS run (run_id TEXT PRIMARY KEY, request_id INTEGER NOT NULL, result TEXT);
"""


def _ref(i: int) -> str:
    return "ACE-%04d" % i


def _id(ref: str) -> int:
    head, _, tail = (ref or "").strip().upper().partition("-")
    return int(tail) if head == "ACE" and tail.isdigit() and len(tail) < 12 else -1


def _as_dict(row) -> Optional[dict]:
    if row is None:
        return None
    d = dict(row)
    d["ref"] = _ref(d.pop("id"))
    d["conversation"] = json.loads(d["conversation"])
    return d


class Store:
    def __init__(self, db_path: str):
        self.db_path = db_path
        with self._db() as db:
            db.executescript(SCHEMA)
            if "result" not in [r[1] for r in db.execute("PRAGMA table_info(run)")]:
                db.execute("ALTER TABLE run ADD COLUMN result TEXT")  # databases made by stage 1

    @contextlib.contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    @contextlib.contextmanager
    def _tx(self):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def create(self, run_id: str, title: str, body: str) -> str:
        prompt = "%s\n\n%s" % (title, body)
        with self._tx() as db:
            i = db.execute(
                "INSERT INTO request (status, title, run_id, pending, conversation, updated_at) VALUES ('queued',?,?,?,?,?)",
                (title, run_id, prompt, json.dumps([{"from": "you", "text": prompt}]), time.time()),
            ).lastrowid
            db.execute("INSERT INTO run (run_id, request_id) VALUES (?,?)", (run_id, i))
        return _ref(i)

    def _append(self, db, row, who: str, text: str, **changes) -> None:
        talk = json.loads(row["conversation"]) + [{"from": who, "text": text}]
        changes.update(conversation=json.dumps(talk), updated_at=time.time())
        cols = ", ".join("%s=?" % k for k in changes)
        db.execute("UPDATE request SET %s WHERE id=?" % cols, (*changes.values(), row["id"]))

    def add_reply(self, ref: str, run_id: str, body: str) -> None:
        with self._tx() as db:
            row = db.execute("SELECT * FROM request WHERE id=?", (_id(ref),)).fetchone()
            if row is None or row["status"] in ("queued", "running"):
                raise ValueError("request %s cannot take a reply now" % ref)
            self._append(db, row, "you", body, status="queued", run_id=run_id, pending=body)
            db.execute("INSERT INTO run (run_id, request_id) VALUES (?,?)", (run_id, row["id"]))

    def get(self, ref: str) -> Optional[dict]:
        with self._db() as db:
            return _as_dict(db.execute("SELECT * FROM request WHERE id=?", (_id(ref),)).fetchone())

    def by_run(self, run_id: str) -> Optional[dict]:
        with self._db() as db:
            return _as_dict(db.execute(
                "SELECT request.* FROM run JOIN request ON request.id = run.request_id WHERE run.run_id=?", (run_id,)
            ).fetchone())

    def claim_next(self) -> Optional[dict]:
        with self._tx() as db:
            if db.execute("SELECT 1 FROM request WHERE status='running'").fetchone():
                return None
            row = db.execute("SELECT id FROM request WHERE status='queued' ORDER BY updated_at, id LIMIT 1").fetchone()
            if row is None:
                return None
            db.execute("UPDATE request SET status='running', updated_at=? WHERE id=?", (time.time(), row["id"]))
            return _as_dict(db.execute("SELECT * FROM request WHERE id=?", (row["id"],)).fetchone())

    def _snapshot(self, db, row, status: str, reply: str) -> None:
        talk = json.loads(row["conversation"]) + [{"from": "agent", "text": reply}]
        db.execute("UPDATE run SET result=? WHERE run_id=?",
                   (json.dumps({"status": status, "reply": reply, "conversation": talk}), row["run_id"]))

    def run_result(self, run_id: str) -> Optional[dict]:
        """What this run ended with, as it was then; None while it is still going."""
        with self._db() as db:
            row = db.execute("SELECT result FROM run WHERE run_id=?", (run_id,)).fetchone()
        return json.loads(row["result"]) if row and row["result"] else None

    def finish(self, ref: str, status: str, reply: str, session_id: Optional[str]) -> None:
        with self._tx() as db:
            row = db.execute("SELECT * FROM request WHERE id=?", (_id(ref),)).fetchone()
            self._snapshot(db, row, status, reply)
            self._append(db, row, "agent", reply, status=status, session_id=session_id or row["session_id"])

    def fail_running(self, message: str) -> int:
        with self._tx() as db:
            rows = db.execute("SELECT * FROM request WHERE status='running'").fetchall()
            for row in rows:
                self._snapshot(db, row, "failed", message)
                self._append(db, row, "agent", message, status="failed")
        return len(rows)
