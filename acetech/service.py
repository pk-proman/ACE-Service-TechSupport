"""The Agent Hub's protocol (health, run, poll), the one-at-a-time worker and activity reports."""
import datetime
import hmac
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import runner
from .changes import Refused, code_of, prepare, validate
from .execute import apply, undo_of
from .config import Config
from .store import Store

VERSION = "1.0.0"
MAX_BODY = 64 * 1024
LIMITS = {"title": 200, "body": 8000, "ref": 20}
NEEDS = {"new": ("title", "body"), "reply": ("ref", "body"), "status": ("ref",), "approve": ("ref", "body"),
         "reject": ("ref",), "undo": ("ref",)}
OUTCOME = {"answered": "success", "done": "success", "needs_input": "pending", "awaiting_approval": "pending",
           "out_of_scope": "info", "rejected": "info", "failed": "failure", "needs_check": "failure"}
log = logging.getLogger("acetech")


def _output(request: dict) -> dict:
    replies = [m["text"] for m in request["conversation"] if m["from"] == "agent"]
    return {"ref": request["ref"], "status": request["status"], "reply": replies[-1] if replies else None,
            "conversation": request["conversation"]}


def _state(store: Store, run_id: str, request: dict) -> dict:
    """The state of one run. A run that has ended keeps the answer it ended with."""
    snap = store.run_result(run_id)
    if snap:
        out = {"ref": request["ref"], **snap}
    elif request["status"] in ("queued", "running", "applying"):
        return {"status": "accepted", "externalId": run_id, "detail": "%s %s" % (request["ref"], request["status"])}
    else:
        out = _output(request)
    if out["status"] == "failed":
        return {"status": "failed", "error": out["reply"], "output": out}
    return {"status": "succeeded", "output": out}


def _refused(message: str) -> dict:
    return {"status": "failed", "error": message}


def _rw_dsn(config: Config) -> str:
    try:
        with open(config.rw_dsn_file) as f:
            return f.read().strip()
    except OSError:
        return ""


def _clip(v, width=60) -> str:
    text = str(v)
    return text if len(text) <= width else text[:width - 1] + "…"


def _one_line(text: str, limit: int) -> str:
    return " ".join(str(text).split())[:limit]


def render_proposal(ref: str, why: str, change: dict, preview, code: str, undo: list) -> str:
    """Everything the owner decides on is generated here, from the change itself. Claude's own words
    come last, on one line, so they cannot pass for the preview."""
    n = len(preview.rows_after)
    lines = ["Proposed change %s" % ref, "", "Table %s, %d row(s)." % (change["table"], n), ""]
    if change["op"] == "update":
        lines.append("Before → after (changed columns only):")
        for old, new in zip(preview.rows_before, preview.rows_after):
            parts = ["%s: %s → %s" % (c, _clip(old.get(c)), _clip(new.get(c))) for c in change["set"]]
            lines.append("- id %s: %s" % (old.get("id"), "; ".join(parts)))
    else:
        lines.append("New row: " + "; ".join("%s = %s" % (c, _clip(v)) for c, v in change["set"].items()))
    lines += ["", "SQL that will run:", preview.sql_text, ""]
    lines.append("After approval an undo is available." if undo else
                 "There is no automatic undo for this change; the old values are kept in the request's backup.")
    lines += ["", "To apply: Action approve, Reference %s, Details %s" % (ref, code),
              "To cancel: Action reject, Reference %s" % ref, "To change it: Action reply, Reference %s." % ref, "",
              "Reason given: %s" % _one_line(change["reason"], 500), "Claude's note: %s" % _one_line(why, 600)]
    return "\n".join(lines)


def _undo_parts(change: dict, before: list) -> list:
    """Undo changes that can be shown and applied exactly, or none at all."""
    parts = undo_of(change, before)
    try:
        for u in parts:
            validate(u)
    except Refused:
        return []  # a value is too long or too complex to put back exactly
    return parts


def _proposal(config: Config, ref: str, why: str, change: dict, kind: str = "change"):
    """(status, reply, proposal) for a change Claude has proposed or an undo."""
    dsn = _rw_dsn(config)
    if not dsn:
        return "failed", "Data fixes are not set up on this server yet.", None
    try:
        final, preview = prepare(dsn, change)
    except Refused as e:
        return "needs_input", "That change is not allowed or cannot be shown safely: %s" % e, None
    except Exception as e:
        return "needs_input", "The change could not be checked: %s" % runner.redact(str(e).strip()[:300]), None
    code = code_of(final)
    undo = _undo_parts(final, preview.exact_before) if kind == "change" else []
    proposal = {"change": final, "code": code, "before": preview.exact_before, "undo": undo, "kind": kind}
    return "awaiting_approval", render_proposal(ref, why, final, preview, code, undo), proposal


def _after_apply(change: dict, undo: list, ref: str, message: str, after: list, kind: str = "change", parts: int = 0) -> str:
    lines = [message]
    if kind == "undo":
        lines.append("To undo another part of the original change: Action undo, Reference %s, Details 1 to %d." % (ref, parts))
    elif change["op"] == "insert":
        lines.append("There is no automatic undo for a new row (new row id: %s)." % (after[0].get("id") if after else "unknown"))
    elif not undo:
        lines.append("There is no automatic undo for this change; the old values are kept in the request's backup.")
    elif len(undo) == 1:
        lines.append("To undo: Action undo, Reference %s, then approve the code it shows." % ref)
    else:
        lines.append("The undo is in %d parts because the rows had different values. Send Action undo, Reference %s, Details 1, "
                     "then 2, and so on; each part needs its own approval." % (len(undo), ref))
    return "\n".join(lines)


def _approve(config: Config, store: Store, run_id: str, request: dict, code: str) -> dict:
    ref, proposal = request["ref"], request["proposal"]
    if request["status"] != "awaiting_approval" or not proposal:
        return _refused("%s is not waiting for approval (status: %s)." % (ref, request["status"]))
    if not hmac.compare_digest(code.strip().lower().encode(), proposal["code"].encode()):
        return _refused("That code does not match the change waiting on %s. Use the code in its latest proposal." % ref)
    dsn = _rw_dsn(config)
    if not dsn:
        return _refused("Data fixes are not set up on this server yet.")
    if not store.transition(ref, {"awaiting_approval"}, "applying"):
        return _refused("%s is not waiting for approval." % ref)
    kind = proposal.get("kind", "change")
    log_id = store.log_change(ref, run_id, proposal["change"], proposal["before"], kind)  # the backup, before anything is written
    try:
        result = apply(dsn, proposal["change"], proposal["before"])
    except Exception as e:
        store.log_outcome(log_id, "needs_check")
        store.transition(ref, {"applying"}, "needs_check", "The change may or may not have been applied (%s). Check the rows "
                         "before asking again. It will not be run again automatically." % type(e).__name__, run_id, None)
        return _state(store, run_id, store.get(ref))
    if result.ok:
        store.log_outcome(log_id, "done", result.after)
        base = _last_applied(store, ref)
        parts = len(_undo_parts(base["change"], base["before"])) if base else 0
        store.transition(ref, {"applying"}, "done", _after_apply(proposal["change"], proposal["undo"], ref, result.message,
                                                                result.after, kind, parts), run_id, None)
    else:
        store.log_outcome(log_id, "refused")
        store.transition(ref, {"applying"}, "needs_input", result.message, run_id, None)
    return _state(store, run_id, store.get(ref))


def _reject(store: Store, run_id: str, request: dict) -> dict:
    if not store.transition(request["ref"], {"awaiting_approval"}, "rejected", "Rejected. Nothing was changed.", run_id, None):
        return _refused("%s is not waiting for approval (status: %s)." % (request["ref"], request["status"]))
    return _state(store, run_id, store.get(request["ref"]))


def _last_applied(store: Store, ref: str):
    done = [e for e in store.change_log(ref) if e["kind"] == "change" and e["outcome"] == "done"]
    return done[-1] if done else None


def _undo(config: Config, store: Store, run_id: str, request: dict, part: str) -> dict:
    """An undo is numbered against the last applied change, whatever has happened to the request since."""
    ref = request["ref"]
    base = _last_applied(store, ref)
    parts = _undo_parts(base["change"], base["before"]) if base else []
    if not parts:
        return _refused("%s has no applied change that can be undone automatically." % ref)
    try:
        index = int(part or "1")
        if index < 1:
            raise IndexError
        change = parts[index - 1]
    except (ValueError, IndexError):
        return _refused("Choose a part of the undo from 1 to %d." % len(parts))
    status, reply, new = _proposal(config, ref, "undo part %d of %d" % (index, len(parts)), change, "undo")
    if status != "awaiting_approval":
        return _refused(reply)
    allowed = {"answered", "needs_input", "out_of_scope", "done", "rejected", "failed", "needs_check"}
    if not store.transition(ref, allowed, "awaiting_approval", reply, run_id, new):
        return _refused("%s is busy (status: %s)." % (ref, request["status"]))
    return _state(store, run_id, store.get(ref))


def handle_run(config: Config, store: Store, body: dict) -> dict:
    run_id = str(body.get("runId") or "")
    inp = body.get("input")
    if not run_id or not isinstance(inp, dict):
        return _refused("The run is missing its id or input.")
    if str(body.get("requestedBy") or "").strip().lower() != config.owner_email:
        return _refused("Only the owner can use this agent.")
    known = store.by_run(run_id)
    if known:
        return _state(store, run_id, known)
    action = inp.get("action")
    if action not in NEEDS:
        return _refused("Choose New request, Reply, Status, Approve, Reject or Undo.")
    fields = {}
    for name in NEEDS[action] + (("body",) if action in ("reject", "undo") else ()):
        value = inp.get(name)
        if not isinstance(value, str) or not value.strip():
            if name == "body" and action in ("reject", "undo"):
                continue
            return _refused("Fill in %s." % {"ref": "the reference", "body": "the details", "title": "the title"}[name])
        if len(value) > LIMITS[name]:
            return _refused("The %s is longer than %d characters." % (name, LIMITS[name]))
        fields[name] = value.strip()
    try:
        if action == "new":
            store.create(run_id, fields["title"], fields["body"])
        else:
            request = store.get(fields["ref"])
            if request is None:
                return _refused("No request %s." % fields["ref"].upper())
            if action == "status":
                return {"status": "succeeded", "output": _output(request)}
            if action == "approve":
                return _approve(config, store, run_id, request, fields["body"])
            if action == "reject":
                return _reject(store, run_id, request)
            if action == "undo":
                return _undo(config, store, run_id, request, fields.get("body", ""))
            if request["status"] in ("queued", "running", "applying"):
                first = store.by_run(run_id)  # this very run may have been accepted a moment ago
                return _state(store, run_id, first) if first else _refused("%s is still running." % request["ref"])
            store.add_reply(request["ref"], run_id, fields["body"])
    except (sqlite3.IntegrityError, ValueError):
        # The same run may have arrived twice at once: the first one counts.
        first = store.by_run(run_id)
        if first:
            return _state(store, run_id, first)
        return _refused("%s is still running." % fields["ref"].upper())
    return _state(store, run_id, store.by_run(run_id))


_CHECK_CACHE: dict = {}
CHECK_SECONDS = 300


def _cached_check(cmd: list) -> str:
    """Run the setup check at most every 5 minutes: it goes through sudo, which logs every call."""
    key, now = tuple(cmd), time.monotonic()
    hit = _CHECK_CACHE.get(key)
    if hit and now - hit[0] < CHECK_SECONDS:
        return hit[1]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        problem = "" if done.returncode == 0 else (runner.redact((done.stdout + done.stderr).strip()[:200]) or "the setup check failed")
    except (OSError, subprocess.TimeoutExpired):
        problem = "the setup check could not run"
    _CHECK_CACHE[key] = (now, problem)
    return problem


def health(config: Config) -> dict:
    problems = []
    if not os.path.isdir(config.code_dir):
        problems.append("the portal code copy is missing")
    if not shutil.which(config.claude_cmd[0]):
        problems.append("the Claude command is missing")
    if config.token_issued and (datetime.date.today() - config.token_issued).days > 351:
        problems.append("the Claude login token expires within two weeks")
    if config.check_cmd:
        problem = _cached_check(config.check_cmd)
        if problem:
            problems.append(problem)
    return {"status": "degraded" if problems else "ok", "version": VERSION, "detail": "; ".join(problems) or "ready"}


def report(config: Config, request: dict, run_id: str, duration_ms: int) -> None:
    if not config.ingest_token:
        return
    event = {"type": "request.done", "ref": request["ref"], "runId": run_id, "durationMs": duration_ms,
             "summary": runner.redact("%s: %s" % (request["ref"], request["title"]))[:500],
             "outcome": OUTCOME.get(request["status"], "info")}
    try:
        urllib.request.urlopen(urllib.request.Request(
            config.hub_url + "/api/ingest/events", data=json.dumps([event]).encode(), method="POST",
            headers={"content-type": "application/json", "x-agent-token": config.ingest_token}), timeout=10).close()
    except Exception as e:  # reporting never fails a request
        log.warning("could not report %s to the hub: %s", request["ref"], e)


def work_once(config: Config, store: Store, ask=runner.ask) -> bool:
    request = store.claim_next()
    if request is None:
        return False
    prompt = request["pending"]
    if not request["session_id"]:  # nothing to resume: send everything the owner has said
        prompt = "\n\n".join(m["text"] for m in request["conversation"] if m["from"] == "you")
    started = time.time()
    try:
        answer = ask(config, prompt, request["session_id"])
    except Exception as e:
        log.exception("request %s failed", request["ref"])
        answer = runner.Answer("failed", "The agent hit an internal error (%s)." % type(e).__name__)
    status, reply, proposal = answer.status, answer.reply, None
    if status == "proposal":
        status, reply, proposal = _proposal(config, request["ref"], answer.reply, answer.change or {})
    store.finish(request["ref"], status, reply, answer.session_id, proposal)
    log.info("%s %s", request["ref"], status)
    report(config, store.get(request["ref"]), request["run_id"], int((time.time() - started) * 1000))
    return True


def make_server(config: Config, store: Store) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def _send(self, code: int, data: dict) -> None:
            payload = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _allowed(self) -> bool:
            given = self.headers.get("authorization", "")
            if hmac.compare_digest(given.encode(), ("Bearer " + config.hub_token).encode()):
                return True
            self._send(401, {"error": "not authorised"})
            return False

        def _body(self) -> bytes:
            try:
                length = int(self.headers.get("content-length", "0"))
            except ValueError:
                length = 0
            if length > MAX_BODY:
                # Drain a little so the caller can read the answer instead of a reset connection.
                self.rfile.read(min(length, 4 * MAX_BODY))
                return None
            return self.rfile.read(max(length, 0))

        def do_GET(self):
            if not self._allowed():
                return
            if self.path == "/agent-protocol/health":
                return self._send(200, health(config))
            prefix = "/agent-protocol/runs/"
            if self.path.startswith(prefix):
                run_id = self.path[len(prefix):]
                request = store.by_run(run_id)
                if request:
                    return self._send(200, _state(store, run_id, request))
            self._send(404, {"error": "not found"})

        def do_POST(self):
            raw = self._body()
            if not self._allowed():
                return
            if raw is None:
                return self._send(413, {"error": "request too large"})
            if self.path != "/agent-protocol/run":
                return self._send(404, {"error": "not found"})
            try:
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._send(400, {"error": "invalid JSON"})
            self._send(200, handle_run(config, store, body))

        def log_message(self, fmt, *args):
            log.debug(fmt, *args)

    return ThreadingHTTPServer((config.bind_host, config.bind_port), Handler)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    config = Config.load(os.environ)
    store = Store(config.db_path)
    store.fail_running("The server restarted. Send the request again.")
    server = make_server(config, store)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("listening on %s:%s", *server.server_address[:2])
    while True:
        try:
            if not work_once(config, store):
                time.sleep(1)
        except Exception:
            log.exception("worker")
            time.sleep(5)


if __name__ == "__main__":
    main()
