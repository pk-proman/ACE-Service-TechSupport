import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UUID = "123e4567-e89b-12d3-a456-426614174000"


class LaunchTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.record = os.path.join(d.name, "record.json")
        self.code = os.path.join(d.name, "code")
        os.mkdir(self.code)

    def launch(self, *args, prompt="the question"):
        env = {**os.environ, "ACE_CLAUDE_BIN": os.path.join(ROOT, "tests", "fake_claude.py"), "FAKE_RECORD": self.record,
               "ACE_CODE_DIR": self.code}
        return subprocess.run([sys.executable, "-I", os.path.join(ROOT, "acetech", "launch.py"), *args], input=prompt,
                              text=True, capture_output=True, env=env)

    def seen(self):
        with open(self.record) as f:
            return json.load(f)

    def test_flags_fixed(self):
        r = self.launch("ask")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = self.seen()
        argv = s["argv"]
        self.assertEqual(s["stdin"], "the question")
        self.assertNotIn("--bare", argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertNotIn("bypassPermissions", " ".join(argv))
        for flag, value in (("--tools", "Read,Grep,Glob"), ("--allowedTools", "Read,Grep,Glob,mcp__ace__query"),
                            ("--permission-mode", "dontAsk"), ("--permission-prompts", "none")):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        for flag in ("--restricted", "--strict-mcp-config", "-p"):
            self.assertIn(flag, argv)
        self.assertNotIn("--setting-sources", argv)
        self.assertEqual(list(json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]), ["ace"])
        self.assertEqual(s["env"]["DISABLE_AUTOUPDATER"], "1")

    def test_resume(self):
        self.launch("ask", UUID)
        argv = self.seen()["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], UUID)
        self.launch("ask")
        self.assertNotIn("--resume", self.seen()["argv"])

    def test_guard_hook_fails_closed(self):
        self.launch("ask")
        argv = self.seen()["argv"]
        hook = json.loads(argv[argv.index("--settings") + 1])["hooks"]["PreToolUse"][0]
        self.assertEqual(hook["matcher"], "*")
        command = hook["hooks"][0]["command"]
        def run(cmd):
            return subprocess.run(["sh", "-c", cmd], input=json.dumps({"tool_name": "Bash", "tool_input": {}}), text=True,
                                  capture_output=True, env={**os.environ, "ACE_CODE_DIR": self.code}).returncode
        self.assertEqual(run(command), 2)
        self.assertEqual(run(command.replace("guard.py", "missing.py")), 2)

    def test_anything_else_is_refused_and_nothing_starts(self):
        for args in (("code", "ACE-0001"), ("ask", "--dangerously-skip-permissions"), ("ask", "not-a-uuid"), ("ask", UUID, "extra"),
                     ("bash",), ()):
            r = self.launch(*args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertFalse(os.path.exists(self.record), args)
