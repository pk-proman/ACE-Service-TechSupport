import tempfile, unittest, os
from acetech.config import Config
from acetech.store import Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = Store(os.path.join(self.dir.name, "r.db"))

    def test_refs_are_sequential(self):
        self.assertEqual(self.store.create("1", "a", "b"), "ACE-0001")
        self.assertEqual(self.store.create("2", "c", "d"), "ACE-0002")

    def test_claim_is_one_at_a_time(self):
        self.store.create("1", "a", "b")
        self.store.create("2", "c", "d")
        first = self.store.claim_next()
        self.assertEqual((first["ref"], first["status"]), ("ACE-0001", "running"))
        self.assertIn("b", first["pending"])
        self.assertIsNone(self.store.claim_next())

    def test_reply_requeues_and_keeps_session(self):
        ref = self.store.create("1", "a", "b")
        self.store.claim_next()
        self.store.finish(ref, "needs_input", "Which region?", "s1")
        self.store.add_reply(ref, "2", "West")
        r = self.store.get(ref)
        self.assertEqual((r["status"], r["session_id"], r["run_id"]), ("queued", "s1", "2"))
        self.assertEqual([m["from"] for m in r["conversation"]], ["you", "agent", "you"])
        self.assertEqual(r["pending"], "West")
        self.assertEqual(self.store.by_run("2")["ref"], ref)

    def test_restart_fails_running(self):
        ref = self.store.create("1", "a", "b")
        self.store.claim_next()
        self.assertEqual(self.store.fail_running("Server restarted"), 1)
        r = self.store.get(ref)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["conversation"][-1]["text"], "Server restarted")

    def test_earlier_run_still_found_after_reply(self):
        ref = self.store.create("1", "a", "b")
        self.store.claim_next()
        self.store.finish(ref, "answered", "x", "s1")
        self.store.add_reply(ref, "2", "more")
        self.assertEqual(self.store.by_run("1")["ref"], ref)

    def test_config_requires_owner_and_token(self):
        with self.assertRaises(ValueError):
            Config.load({})

    def test_config_defaults(self):
        c = Config.load({"ACE_OWNER_EMAIL": "Me@X.in", "ACE_HUB_TOKEN": "t", "ACE_TOKEN_ISSUED": "2026-12-06"})
        self.assertEqual((c.owner_email, c.bind_port, c.claude_timeout), ("me@x.in", 8089, 900))
        self.assertTrue(c.claude_cmd[-1].endswith("launch.py"))
        self.assertEqual(c.token_issued.isoformat(), "2026-12-06")
