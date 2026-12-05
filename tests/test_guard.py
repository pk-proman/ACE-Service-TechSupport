import json, os, subprocess, sys, tempfile, unittest
from acetech.guard import decide

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class GuardTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.code = os.path.join(d.name, "code")
        os.makedirs(os.path.join(self.code, "backend", "src"))
        os.makedirs(os.path.join(self.code, ".git"))
        open(os.path.join(self.code, "backend", "src", "main.ts"), "w").close()
        os.symlink("/etc", os.path.join(self.code, "out"))

    def d(self, tool, **inp):
        return decide(tool, inp, self.code)

    def p(self, *parts):
        return os.path.join(self.code, *parts)

    def test_allows(self):
        self.assertIsNone(self.d("mcp__ace__query", sql="select 1"))
        self.assertIsNone(self.d("Read", file_path=self.p("backend", "src", "main.ts")))
        self.assertIsNone(self.d("Grep", pattern="Ticket"))
        self.assertIsNone(self.d("Glob", pattern="backend/**/*.ts"))
        self.assertIsNone(self.d("StructuredOutput", status="answered", reply="x"))

    def test_refuses_tools(self):
        for tool in ("Bash", "Write", "Edit", "WebFetch", "Task", "mcp__other__x", "Anything"):
            self.assertTrue(self.d(tool, command="ls"), tool)

    def test_refuses_paths(self):
        for path in (self.p("..", "x"), "/etc/passwd", "../x", self.p("out", "passwd"), self.p("backend", ".env"),
                     self.p(".env.local"), self.p(".git", "config"), "~/.claude-token", ""):
            self.assertTrue(self.d("Read", file_path=path), path)
        self.assertTrue(self.d("Grep", pattern="x", path="/etc"))
        self.assertTrue(self.d("Grep", pattern="x", glob="../*"))
        for pattern in ("/etc/*", "../*", "backend/../../*", "~/*", "{/etc/passwd,*}", "{*,~/x}"):
            self.assertTrue(self.d("Glob", pattern=pattern), pattern)

    def hook(self, stdin):
        return subprocess.run([sys.executable, "-m", "acetech.guard"], input=stdin, text=True, capture_output=True,
                              cwd=ROOT, env={**os.environ, "ACE_CODE_DIR": self.code})

    def test_hook_exit_codes(self):
        self.assertEqual(self.hook(json.dumps({"tool_name": "Grep", "tool_input": {"pattern": "a"}})).returncode, 0)
        r = self.hook(json.dumps({"tool_name": "Bash", "tool_input": {"command": "id"}}))
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.strip())

    def test_bad_input_exits_2(self):
        for bad in ("garbage", "[]", "{}"):
            self.assertEqual(self.hook(bad).returncode, 2, bad)
