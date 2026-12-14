import json, os, subprocess, sys, tempfile, unittest
from unittest import mock
from acetech.config import Config
from acetech import runner

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RunnerTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.record = os.path.join(d.name, "record.json")
        self.config = Config.load({"ACE_OWNER_EMAIL": "o@x.in", "ACE_HUB_TOKEN": "t", "ACE_CODE_DIR": d.name,
                                   "ACE_CLAUDE_CMD": "%s %s" % (sys.executable, os.path.join(ROOT, "tests", "fake_claude.py"))})

    def ask(self, mode="ok", session=None, prompt="How many customers?", **env):
        with mock.patch.dict(os.environ, {"FAKE_MODE": mode, "FAKE_RECORD": self.record, **env}):
            return runner.ask(self.config, prompt, session)

    def seen(self):
        with open(self.record) as f:
            return json.load(f)

    def test_answer_parsed(self):
        a = self.ask()
        self.assertEqual((a.status, a.reply, a.session_id), ("answered", "There are 60.", "s-1"))

    def test_arguments_are_only_mode_and_session(self):
        self.ask(prompt="SECRET-QUESTION")
        s = self.seen()
        self.assertEqual(s["argv"], ["ask"])
        self.assertEqual(s["stdin"], "SECRET-QUESTION")
        self.assertEqual(os.path.realpath(s["cwd"]), os.path.realpath(self.config.code_dir))
        self.ask(session="s-0")
        self.assertEqual(self.seen()["argv"], ["ask", "s-0"])
        with mock.patch.dict(os.environ, {"FAKE_MODE": "ok", "FAKE_RECORD": self.record}):
            runner.ask(self.config, "q", None, mode="code", ref="ACE-0001")
        self.assertEqual(self.seen()["argv"], ["code", "ACE-0001"])

    def test_api_keys_removed(self):
        self.ask(ANTHROPIC_API_KEY="k", ANTHROPIC_AUTH_TOKEN="a", CLAUDE_CODE_OAUTH_TOKEN="plan")
        env = self.seen()["env"]
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", env)
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "plan")

    def test_failures_are_readable(self):
        for mode in ("limit", "no_structure", "not_json", "hang"):
            self.config.claude_timeout = 1 if mode == "hang" else 60
            a = self.ask(mode)
            self.assertEqual(a.status, "failed", mode)
            self.assertTrue(a.reply, mode)
        self.assertIn("usage limit", self.ask("limit").reply)

    def test_proposal_carries_its_change(self):
        change = {"op": "update", "table": "Customer", "match": {"id": 1}, "set": {"region": "EAST"}, "reason": "Moved"}
        a = self.ask("proposal", FAKE_CHANGE=json.dumps(change))
        self.assertEqual((a.status, a.change), ("proposal", change))
        self.assertIsNone(self.ask().change)

    def test_proposal_without_a_change_fails(self):
        a = self.ask("proposal_without_change")
        self.assertEqual(a.status, "failed")
        self.assertIn("change", a.reply)

    def test_missing_command(self):
        self.config.claude_cmd = ["/nonexistent/claude"]
        self.assertEqual(self.ask().status, "failed")

    def test_code_dir_the_service_cannot_enter(self):
        self.config.code_dir = os.path.join(self.config.code_dir, "locked")  # the record file stays writable
        os.mkdir(self.config.code_dir, 0o600)
        self.addCleanup(os.chmod, self.config.code_dir, 0o700)
        self.assertEqual(self.ask().status, "answered")

    def test_redacts_keys_and_settings(self):
        dirty = ('JWT_SECRET: "q9XfLm2pTs8vBn4k"\nSMTP_PASSWORD=Zz81!kkPq0\n'
                 '-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkq\n-----END PRIVATE KEY-----')
        clean = runner.redact(dirty)
        for secret in ("q9XfLm2pTs8vBn4k", "Zz81!kkPq0", "MIIEvQIBADANBgkq"):
            self.assertNotIn(secret, clean)
        plain = "tokenVersion: 3. Passwords are stored as hashes. Check passwordHash, token and key columns."
        self.assertEqual(runner.redact(plain), plain)

    def test_redaction(self):
        dirty = ("sk-ant-oat01-AbC_123-xyz postgres://u:pa55@h/db $2b$10$" + "a" * 53 + " Authorization: Bearer abc.def-123")
        clean = runner.redact(dirty)
        for secret in ("AbC_123", "pa55", "a" * 53, "abc.def-123"):
            self.assertNotIn(secret, clean)
        self.assertNotIn("AbC_123", self.ask(FAKE_REPLY=dirty).reply)
