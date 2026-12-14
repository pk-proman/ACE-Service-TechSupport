import glob, os, re, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPLOY = os.path.join(ROOT, "deploy")


def put(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class DeployTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name

    def test_scripts_parse(self):
        for name in ("install.sh", "refresh-code.sh", "run-claude"):
            r = subprocess.run(["bash", "-n", os.path.join(DEPLOY, name)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, name + r.stderr)

    def refresh(self, src, dest):
        return subprocess.run(["bash", os.path.join(DEPLOY, "refresh-code.sh"), src, dest], capture_output=True, text=True)

    def commit(self, src):
        for args in (["init", "-q"], ["add", "-f", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", src, *args], check=True, capture_output=True)

    def test_refresh_copies_committed_files_only(self):
        src, dest = os.path.join(self.tmp, "live"), os.path.join(self.tmp, "code")
        keep = ["backend/src/main.ts", "backend/prisma/migrations/1/migration.sql", "docs/USER-MANUAL.md"]
        # committed by mistake: still refused
        tracked_secrets = ["backend/.env", "secrets/id.pem", "x.key", "id_rsa", ".npmrc", "app-firebase-adminsdk-1.json",
                           "serviceAccount.json", "CLAUDE.md", "backend/CLAUDE.md", ".claude/settings.json", ".mcp.json"]
        for p in keep + tracked_secrets:
            put(os.path.join(src, p))
        os.symlink("/etc/hosts", os.path.join(src, "link"))
        self.commit(src)
        untracked = ["ecosystem.local.js", "frontend/.env.local", "backend/uploads/p.jpg", "backend/node_modules/a/i.js", "notes.txt"]
        for p in untracked:
            put(os.path.join(src, p))
        r = self.refresh(src, dest)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([p for p in keep if not os.path.exists(os.path.join(dest, p))], [])
        self.assertEqual([p for p in tracked_secrets + untracked + ["link", ".git"] if os.path.lexists(os.path.join(dest, p))], [])
        self.assertEqual(os.stat(dest).st_mode & 0o007, 0)
        self.assertEqual(os.stat(os.path.join(dest, "docs", "USER-MANUAL.md")).st_mode & 0o027, 0)
        self.assertEqual(self.refresh(src, dest).returncode, 0)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["code", "live"])

    def test_refresh_refuses_unsafe_destination(self):
        src = os.path.join(self.tmp, "live")
        put(os.path.join(src, "backend", "a"))
        self.commit(src)
        put(os.path.join(self.tmp, "other", "precious"))
        for dest in ("/", "", os.path.join(self.tmp, "other")):
            self.assertNotEqual(self.refresh(src, dest).returncode, 0, dest)
        self.assertNotEqual(self.refresh(os.path.join(self.tmp, "nothing"), os.path.join(self.tmp, "code")).returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "other", "precious")))

    def run_claude(self, *args):
        env = {"PATH": "/usr/bin:/bin", "ACE_CLAUDE_HOME": self.tmp, "ACE_PATH": self.tmp + ":/usr/bin:/bin",
               "ANTHROPIC_API_KEY": "should-go", "ACE_CODE_ROOT": self.tmp, "ACE_LIB": ROOT, "ACE_PYTHON": sys.executable}
        return subprocess.run(["sh", os.path.join(DEPLOY, "run-claude"), *args], env=env, capture_output=True, text=True)

    def test_run_claude(self):
        r = self.run_claude("--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("token", r.stdout)
        put(os.path.join(self.tmp, ".claude-token"), "plan-token\n")
        put(os.path.join(self.tmp, ".ace-ro-dsn"), "postgresql://dsn\n")
        r = self.run_claude("--check")
        self.assertEqual(r.returncode, 1, "claude cannot start yet")
        self.assertIn("Claude", r.stdout)
        put(os.path.join(self.tmp, "claude"), '#!/bin/sh\nexit 0\n')
        os.chmod(os.path.join(self.tmp, "claude"), 0o755)
        self.assertEqual(self.run_claude("--check").returncode, 0)
        put(os.path.join(self.tmp, "claude"),
            '#!/bin/sh\necho "pwd=$(pwd -P) token=$CLAUDE_CODE_OAUTH_TOKEN dsn=$ACE_RO_DSN key=${ANTHROPIC_API_KEY:-none} args=$*"\n')
        r = self.run_claude("ask")
        self.assertIn("pwd=" + os.path.realpath(self.tmp) + " token=plan-token dsn=postgresql://dsn key=none args=-p", r.stdout, r.stderr)
        self.assertIn("--restricted", r.stdout)

    def test_run_claude_takes_no_other_arguments(self):
        put(os.path.join(self.tmp, ".claude-token"), "plan-token\n")
        put(os.path.join(self.tmp, ".ace-ro-dsn"), "postgresql://dsn\n")
        put(os.path.join(self.tmp, "claude"), '#!/bin/sh\ntouch "$0.ran"\n')
        os.chmod(os.path.join(self.tmp, "claude"), 0o755)
        for args in (("ask", "--dangerously-skip-permissions"), ("-p", "hi"), ("code", "../x"), ("ask", "x", "y"), ()):
            self.assertNotEqual(self.run_claude(*args).returncode, 0, args)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "claude.ran")))

    def test_installer_checks_before_and_after(self):
        with open(os.path.join(DEPLOY, "install.sh")) as f:
            s = f.read()
        for needed in ("readwrite.sql", "rw-dsn", "ACE_RW_DSN_FILE", "test -r", "import ensurepip", " git ", "claude --version", "--restricted", "--permission-prompts", "has_column_privilege"):
            self.assertIn(needed, s)

    def test_no_secrets_in_deploy_files(self):
        bad = re.compile(r"sk-ant-|Password@|postgres(ql)?://[^$\s]*:[^$@\s%]+@")
        for path in glob.glob(os.path.join(DEPLOY, "*")):
            with open(path) as f:
                self.assertIsNone(bad.search(f.read()), path)
