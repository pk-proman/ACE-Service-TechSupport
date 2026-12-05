import glob, os, re, subprocess, tempfile, unittest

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

    def test_refresh_excludes_secrets(self):
        src, dest = os.path.join(self.tmp, "live"), os.path.join(self.tmp, "code")
        keep = ["backend/src/main.ts", "backend/prisma/migrations/1/migration.sql", "docs/USER-MANUAL.md"]
        drop = ["backend/.env", "frontend/.env.local", ".git/config", "backend/node_modules/a/i.js", "backend/uploads/p.jpg",
                "frontend/.next/x", "backend/dist/m.js", "secrets/id.pem", "x.key", "backups/db.dump", "serviceAccount.json"]
        for p in keep + drop:
            put(os.path.join(src, p))
        os.symlink("/etc/hosts", os.path.join(src, "link"))
        r = self.refresh(src, dest)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([p for p in keep if not os.path.exists(os.path.join(dest, p))], [])
        self.assertEqual([p for p in drop + ["link"] if os.path.lexists(os.path.join(dest, p))], [])

    def test_refresh_refuses_unsafe_destination(self):
        src = os.path.join(self.tmp, "live")
        put(os.path.join(src, "backend", "a"))
        put(os.path.join(self.tmp, "other", "precious"))
        for dest in ("/", "", os.path.join(self.tmp, "other")):
            self.assertNotEqual(self.refresh(src, dest).returncode, 0, dest)
        self.assertNotEqual(self.refresh(os.path.join(self.tmp, "nothing"), os.path.join(self.tmp, "code")).returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "other", "precious")))

    def run_claude(self, *args):
        env = {"PATH": "/usr/bin:/bin", "ACE_CLAUDE_HOME": self.tmp, "ACE_PATH": self.tmp + ":/usr/bin:/bin",
               "ANTHROPIC_API_KEY": "should-go"}
        return subprocess.run(["sh", os.path.join(DEPLOY, "run-claude"), *args], env=env, capture_output=True, text=True)

    def test_run_claude(self):
        r = self.run_claude("--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("token", r.stdout)
        put(os.path.join(self.tmp, ".claude-token"), "plan-token\n")
        put(os.path.join(self.tmp, ".ace-ro-dsn"), "postgresql://dsn\n")
        self.assertEqual(self.run_claude("--check").returncode, 0)
        put(os.path.join(self.tmp, "claude"),
            '#!/bin/sh\necho "args=$* token=$CLAUDE_CODE_OAUTH_TOKEN dsn=$ACE_RO_DSN key=${ANTHROPIC_API_KEY:-none}"\n')
        os.chmod(os.path.join(self.tmp, "claude"), 0o755)
        r = self.run_claude("-p", "--x")
        self.assertEqual(r.stdout.strip(), "args=-p --x token=plan-token dsn=postgresql://dsn key=none", r.stderr)

    def test_no_secrets_in_deploy_files(self):
        bad = re.compile(r"sk-ant-|Password@|postgres(ql)?://[^$\s]*:[^$@\s%]+@")
        for path in glob.glob(os.path.join(DEPLOY, "*")):
            with open(path) as f:
                self.assertIsNone(bad.search(f.read()), path)
