"""Request records in SQLite. One connection per call, so it is thread-safe."""
import contextlib
import json
import sqlite3
import time
from typing import Optional, Set

SCHEMA = """
CREATE TABLE IF NOT EXISTS request (
  id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL, title TEXT NOT NULL,
  run_id TEXT NOT NULL, session_id TEXT, pending TEXT NOT NULL,
  conversation TEXT NOT NULL, updated_at REAL NOT NULL, proposal TEXT);
CREATE TABLE IF NOT EXISTS change_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, request_id INTEGER NOT NULL, run_id TEXT, kind TEXT NOT NULL,
  change TEXT NOT NULL, rows_before TEXT NOT NULL, rows_after TEXT, outcome TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS run (run_id TEXT PRIMARY KEY, request_id INTEGER NOT NULL, result TEXT);
"""


_KEEP = object()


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
    d["proposal"] = json.loads(d["proposal"]) if d.get("proposal") else None
    return d


class Store:
    def __init__(self, db_path: str):
        self.db_path = db_path
        with self._db() as db:
            db.executescript(SCHEMA)
            if "proposal" not in [r[1] for r in db.execute("PRAGMA table_info(request)")]:
                db.execute("ALTER TABLE request ADD COLUMN proposal TEXT")  # databases made by stage 1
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
            if row is None or row["status"] in ("queued", "running", "applying"):
                raise ValueError("request %s cannot take a reply now" % ref)
            self._append(db, row, "you", body, status="queued", run_id=run_id, pending=body, proposal=None)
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

    def log_change(self, ref: str, run_id: str, change: dict, rows_before: list, kind: str = "change") -> int:
        """The backup: written before a change is applied, and never deleted or overwritten."""
        with self._tx() as db:
            return db.execute("INSERT INTO change_log (request_id, run_id, kind, change, rows_before, outcome, at) VALUES (?,?,?,?,?,?,?)",
                              (_id(ref), run_id, kind, json.dumps(change), json.dumps(rows_before), "applying", time.time())).lastrowid

    def log_outcome(self, log_id: int, outcome: str, rows_after: Optional[list] = None) -> None:
        with self._tx() as db:
            db.execute("UPDATE change_log SET outcome=?, rows_after=? WHERE id=?",
                       (outcome, json.dumps(rows_after) if rows_after is not None else None, log_id))

    def change_log(self, ref: str) -> list:
        with self._db() as db:
            rows = db.execute("SELECT * FROM change_log WHERE request_id=? ORDER BY id", (_id(ref),)).fetchall()
        return [{"id": r["id"], "run_id": r["run_id"], "kind": r["kind"], "change": json.loads(r["change"]),
                 "before": json.loads(r["rows_before"]), "after": json.loads(r["rows_after"]) if r["rows_after"] else None,
                 "outcome": r["outcome"]} for r in rows]

    def finish(self, ref: str, status: str, reply: str, session_id: Optional[str], proposal: Optional[dict] = None) -> None:
        with self._tx() as db:
            row = db.execute("SELECT * FROM request WHERE id=?", (_id(ref),)).fetchone()
            self._snapshot(db, row, status, reply)
            self._append(db, row, "agent", reply, status=status, session_id=session_id or row["session_id"],
                         proposal=json.dumps(proposal) if proposal else None)

    def transition(self, ref: str, expect: Set[str], new_status: str, reply: Optional[str] = None,
                   run_id: Optional[str] = None, proposal=_KEEP) -> bool:
        """Move a request to a new status, but only if it is in one of the `expect` statuses right now.
        With `run_id` the run is recorded with what it ended with. Returns whether it moved."""
        with self._tx() as db:
            row = db.execute("SELECT * FROM request WHERE id=?", (_id(ref),)).fetchone()
            if row is None or row["status"] not in expect:
                return False
            talk = json.loads(row["conversation"])
            if reply is not None:
                talk.append({"from": "agent", "text": reply})
            changes = {"status": new_status, "conversation": json.dumps(talk), "updated_at": time.time()}
            if proposal is not _KEEP:
                changes["proposal"] = json.dumps(proposal) if proposal else None
            if run_id:
                changes["run_id"] = run_id
                last = [m["text"] for m in talk if m["from"] == "agent"]
                db.execute("INSERT INTO run (run_id, request_id, result) VALUES (?,?,?)",
                           (run_id, row["id"], json.dumps({"status": new_status, "reply": reply or (last[-1] if last else ""),
                                                          "conversation": talk})))
            cols = ", ".join("%s=?" % k for k in changes)
            db.execute("UPDATE request SET %s WHERE id=?" % cols, (*changes.values(), row["id"]))
            return True

    def fail_running(self, message: str) -> int:
        with self._tx() as db:
            rows = db.execute("SELECT * FROM request WHERE status='running'").fetchall()
            for row in rows:
                self._snapshot(db, row, "failed", message)
                self._append(db, row, "agent", message, status="failed")
            applying = db.execute("SELECT * FROM request WHERE status='applying'").fetchall()
            for row in applying:
                self._append(db, row, "agent", "The server restarted while this change was being applied. It may or may not have "
                                               "been applied: check the rows before asking again. It will not be run again "
                                               "automatically.", status="needs_check", proposal=None)
        return len(rows) + len(applying)
