import datetime, http.client, json, logging, os, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from acetech.config import Config
from acetech.runner import Answer
from acetech.service import make_server, work_once
from acetech.store import Store


def serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class ServiceTest(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)  # expected failures are logged by the service
        self.addCleanup(logging.disable, logging.NOTSET)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.config = Config.load({"ACE_OWNER_EMAIL": "o@x.in", "ACE_HUB_TOKEN": "hub-t", "ACE_CODE_DIR": d.name,
                                   "ACE_DB_PATH": os.path.join(d.name, "r.db"), "ACE_BIND_PORT": "0",
                                   "ACE_CLAUDE_CMD": sys.executable, "ACE_HUB_URL": "http://127.0.0.1:1",
                                   "ACE_INGEST_TOKEN": "ing", "ACE_TOKEN_ISSUED": datetime.date.today().isoformat()})
        self.store = Store(self.config.db_path)
        self.server = serve(make_server(self.config, self.store))
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.prompts = []

    def call(self, method, path, body=None, token="hub-t", raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        try:
            c.request(method, path, raw if raw is not None else (json.dumps(body) if body is not None else None),
                      {"Authorization": "Bearer " + token} if token else {})
            r = c.getresponse()
            return r.status, json.loads(r.read())
        finally:
            c.close()

    def run_(self, run_id, by="o@x.in", **inp):
        return self.call("POST", "/agent-protocol/run", {"runId": run_id, "input": inp, "requestedBy": by, "approvedBy": None})

    def poll(self, run_id):
        return self.call("GET", "/agent-protocol/runs/" + run_id)[1]

    def work(self, status="answered", reply="60", session="s1"):
        def ask(config, prompt, session_id):
            self.prompts.append((prompt, session_id))
            return Answer(status, reply, session)
        return work_once(self.config, self.store, ask=ask)

    def test_requires_token(self):
        for token in ("", "wrong"):
            self.assertEqual(self.call("GET", "/agent-protocol/health", token=token)[0], 401)
            self.assertEqual(self.call("POST", "/agent-protocol/run", {}, token=token)[0], 401)
            self.assertEqual(self.call("GET", "/agent-protocol/runs/1", token=token)[0], 401)

    def test_only_owner(self):
        r = self.run_("1", by="other@x.in", action="new", title="t", body="b")[1]
        self.assertEqual((r["status"], r["error"]), ("failed", "Only the owner can use this agent."))
        self.assertIsNone(self.store.get("ACE-0001"))

    def test_owner_email_case(self):
        self.assertEqual(self.run_("1", by="O@X.in", action="new", title="t", body="b")[1]["status"], "accepted")

    def test_new_then_poll(self):
        r = self.run_("1", action="new", title="Count", body="How many customers?")[1]
        self.assertEqual((r["status"], r["externalId"]), ("accepted", "1"))
        self.assertEqual(self.poll("1")["status"], "accepted")
        self.assertTrue(self.work())
        self.assertFalse(self.work())
        r = self.poll("1")
        self.assertEqual((r["status"], r["output"]["ref"], r["output"]["status"], r["output"]["reply"]),
                         ("succeeded", "ACE-0001", "answered", "60"))
        self.assertEqual(len(r["output"]["conversation"]), 2)

    def test_reply_resumes_session(self):
        self.run_("1", action="new", title="t", body="b"); self.work("needs_input", "Which?")
        self.assertEqual(self.run_("2", action="reply", ref="ace-0001", body="West")[1]["status"], "accepted")
        self.work()
        self.assertEqual(self.prompts[-1], ("West", "s1"))

    def test_reply_without_session_resends_context(self):
        self.run_("1", action="new", title="Count", body="customers"); self.work("failed", "limit", None)
        self.assertEqual(self.poll("1")["status"], "failed")
        self.run_("2", action="reply", ref="ACE-0001", body="try again"); self.work()
        self.assertIn("customers", self.prompts[-1][0])
        self.assertIn("try again", self.prompts[-1][0])

    def test_same_run_id_twice(self):
        a = self.run_("1", action="new", title="t", body="b")[1]
        b = self.run_("1", action="new", title="t", body="b")[1]
        self.assertEqual(a["status"], b["status"])
        self.assertIsNone(self.store.get("ACE-0002"))

    def test_reply_unknown_or_running(self):
        r = self.run_("9", action="reply", ref="ACE-0099", body="x")[1]
        self.assertEqual((r["status"], r["error"]), ("failed", "No request ACE-0099."))
        self.run_("1", action="new", title="t", body="b")
        r = self.run_("2", action="reply", ref="ACE-0001", body="x")[1]
        self.assertEqual(r["error"], "ACE-0001 is still running.")
        self.assertEqual(len(self.store.get("ACE-0001")["conversation"]), 1)

    def test_status(self):
        self.run_("1", action="new", title="t", body="b")
        r = self.run_("2", action="status", ref="ACE-0001")[1]
        self.assertEqual((r["status"], r["output"]["status"]), ("succeeded", "queued"))

    def test_missing_fields(self):
        for inp in ({}, {"action": "new", "title": "t"}, {"action": "new", "body": "b"}, {"action": "reply", "body": "x"},
                    {"action": "status"}, {"action": "approve", "ref": "ACE-0001"}, {"action": "new", "title": 5, "body": "b"},
                    {"action": "new", "title": "t", "body": "x" * 8001}):
            r = self.run_("1", **inp)[1]
            self.assertEqual(r["status"], "failed", inp)
            self.assertTrue(r["error"])
        self.assertIsNone(self.store.get("ACE-0001"))

    def test_bad_requests(self):
        self.assertEqual(self.call("POST", "/agent-protocol/run", raw="not json")[0], 400)
        self.assertEqual(self.call("POST", "/agent-protocol/run", raw="[]")[0], 400)
        self.assertEqual(self.call("GET", "/agent-protocol/runs/404")[0], 404)

    def test_oversize_body_413(self):
        self.assertEqual(self.call("POST", "/agent-protocol/run", raw="x" * (64 * 1024 + 1))[0], 413)

    def test_ask_crash_fails_request(self):
        self.run_("1", action="new", title="t", body="b")
        def boom(*a):
            raise RuntimeError("kaput")
        self.assertTrue(work_once(self.config, self.store, ask=boom))
        self.assertEqual(self.poll("1")["status"], "failed")

    def test_reports_activity(self):
        got = []
        class Hub(BaseHTTPRequestHandler):
            def do_POST(h):
                got.append((h.path, h.headers["x-agent-token"], json.loads(h.rfile.read(int(h.headers["Content-Length"])))))
                h.send_response(200); h.end_headers()
            def log_message(*a):
                pass
        hub = serve(ThreadingHTTPServer(("127.0.0.1", 0), Hub))
        self.addCleanup(hub.server_close); self.addCleanup(hub.shutdown)
        self.config.hub_url = "http://127.0.0.1:%d" % hub.server_address[1]
        self.run_("7", action="new", title="T" * 200, body="private body"); self.work()
        path, token, events = got[0]
        self.assertEqual((path, token, events[0]["type"], events[0]["outcome"], events[0]["ref"], events[0]["runId"]),
                         ("/api/ingest/events", "ing", "request.done", "success", "ACE-0001", "7"))
        self.assertLessEqual(len(events[0]["summary"]), 500)
        self.assertNotIn("private body", json.dumps(events))

    def test_old_run_keeps_its_answer(self):
        self.run_("1", action="new", title="t", body="b"); self.work("answered", "first answer")
        self.run_("2", action="reply", ref="ACE-0001", body="more")
        r1 = self.poll("1")
        self.assertEqual((r1["status"], r1["output"]["reply"]), ("succeeded", "first answer"))
        self.assertEqual(self.poll("2")["status"], "accepted")
        self.work("answered", "second answer")
        self.assertEqual(self.poll("1")["output"]["reply"], "first answer")
        self.assertEqual(self.poll("2")["output"]["reply"], "second answer")

    def test_same_reply_arriving_twice_at_once(self):
        from unittest import mock
        self.run_("1", action="new", title="t", body="b"); self.work()
        real = self.store.by_run
        calls = []
        def blind_first_time(run_id):
            calls.append(run_id)
            return None if len(calls) == 1 else real(run_id)
        self.run_("2", action="reply", ref="ACE-0001", body="x")  # the winner
        with mock.patch.object(self.store, "by_run", side_effect=blind_first_time):
            r = self.run_("2", action="reply", ref="ACE-0001", body="x")[1]
        self.assertEqual(r["status"], "accepted")

    def test_health_check_cached_for_5_minutes(self):
        from unittest import mock
        from acetech import service
        counter = os.path.join(self.config.code_dir, "count")
        self.config.check_cmd = [sys.executable, "-c", "open(%r, 'a').write('x')" % counter]
        service._CHECK_CACHE.clear()
        with mock.patch.object(service.time, "monotonic", side_effect=[1000, 1000, 1100, 1100, 1400, 1400]):
            for _ in range(3):
                self.assertEqual(service.health(self.config)["status"], "ok")
        self.assertEqual(os.path.getsize(counter), 1)
        with mock.patch.object(service.time, "monotonic", side_effect=[1301, 1301]):
            service.health(self.config)
        self.assertEqual(os.path.getsize(counter), 2)

    def test_ingest_down_still_succeeds(self):
        self.run_("1", action="new", title="t", body="b"); self.work()
        self.assertEqual(self.poll("1")["status"], "succeeded")

    def health(self):
        return self.call("GET", "/agent-protocol/health")[1]

    def test_health_ok(self):
        self.assertEqual(self.health()["status"], "ok")

    def test_health_degraded(self):
        good = (self.config.code_dir, self.config.claude_cmd, self.config.token_issued, self.config.check_cmd)
        for field, value, word in (("code_dir", "/nonexistent", "code"), ("claude_cmd", ["/nonexistent"], "Claude"),
                                   ("token_issued", datetime.date.today() - datetime.timedelta(days=352), "token"),
                                   ("check_cmd", [sys.executable, "-c", "print('token file missing'); raise SystemExit(1)"], "token file missing")):
            setattr(self.config, field, value)
            h = self.health()
            self.assertEqual(h["status"], "degraded", field)
            self.assertIn(word, h["detail"])
            self.config.code_dir, self.config.claude_cmd, self.config.token_issued, self.config.check_cmd = good
