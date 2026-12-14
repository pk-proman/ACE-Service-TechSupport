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
from .config import Config
from .store import Store

VERSION = "1.0.0"
MAX_BODY = 64 * 1024
LIMITS = {"title": 200, "body": 8000, "ref": 20}
NEEDS = {"new": ("title", "body"), "reply": ("ref", "body"), "status": ("ref",)}
OUTCOME = {"answered": "success", "needs_input": "pending", "out_of_scope": "info", "failed": "failure"}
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
    elif request["status"] in ("queued", "running"):
        return {"status": "accepted", "externalId": run_id, "detail": "%s %s" % (request["ref"], request["status"])}
    else:
        out = _output(request)
    if out["status"] == "failed":
        return {"status": "failed", "error": out["reply"], "output": out}
    return {"status": "succeeded", "output": out}


def _refused(message: str) -> dict:
    return {"status": "failed", "error": message}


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
        return _refused("Choose New request, Reply or Status. Approvals arrive in a later stage.")
    fields = {}
    for name in NEEDS[action]:
        value = inp.get(name)
        if not isinstance(value, str) or not value.strip():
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
            if request["status"] in ("queued", "running"):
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
    store.finish(request["ref"], answer.status, answer.reply, answer.session_id)
    log.info("%s %s", request["ref"], answer.status)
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
