import json, os, subprocess, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_DOCKER = '''#!/bin/sh
echo "$@" >> "$LOG"
case "$*" in
  *register.js*) cat > "$SENT"
    [ -n "$FAIL" ] && { echo "slug already exists" >&2; exit 1; }
    printf 'registered ace-tech-support (id 3)\\ningest token (set as HUB_INGEST_TOKEN on the agent, shown once):\\nINGEST-123\\n' ;;
esac
'''


class RegisterTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        self.hub = os.path.join(self.tmp, "hub")
        os.mkdir(self.hub)
        self.write("hub/.env", "A=1\nALLOWED_AGENT_HOSTS=support-agent\n")
        self.write("agent.env", "ACE_HUB_TOKEN=HUB-SECRET\nACE_INGEST_TOKEN=\nACE_BIND_HOST=172.24.0.1\n")
        self.write("register.json", json.dumps({"slug": "ace-tech-support", "base_url": "http://172.24.0.1:8089"}))
        for name, text in (("docker", FAKE_DOCKER), ("systemctl", '#!/bin/sh\necho "systemctl $@" >> "$LOG"\n')):
            self.write("bin/" + name, text)
            os.chmod(os.path.join(self.tmp, "bin", name), 0o755)

    def write(self, rel, text):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def read(self, rel):
        with open(os.path.join(self.tmp, rel)) as f:
            return f.read()

    def run_(self, **extra):
        env = {"PATH": os.path.join(self.tmp, "bin") + ":" + os.environ["PATH"], "HUB_DIR": self.hub,
               "ACE_ENV_FILE": os.path.join(self.tmp, "agent.env"), "ACE_REGISTER_JSON": os.path.join(self.tmp, "register.json"),
               "HUB_WAIT": "0", "LOG": os.path.join(self.tmp, "log"), "SENT": os.path.join(self.tmp, "sent"), **extra}
        return subprocess.run(["bash", os.path.join(ROOT, "deploy", "register.sh")], env=env, capture_output=True, text=True)

    def test_registers_without_showing_secrets(self):
        r = self.run_()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("HUB-SECRET", r.stdout + r.stderr + self.read("log"))
        self.assertNotIn("INGEST-123", r.stdout + r.stderr)
        self.assertEqual(json.loads(self.read("sent"))["credentials"], "HUB-SECRET")
        self.assertIn("ACE_INGEST_TOKEN=INGEST-123\n", self.read("agent.env"))
        self.assertEqual(self.read("hub/.env"), "A=1\nALLOWED_AGENT_HOSTS=support-agent,172.24.0.1\n")
        self.assertEqual(len([f for f in os.listdir(self.hub) if f.startswith(".env.bak-")]), 1)
        self.assertIn("compose up -d", self.read("log"))
        self.assertIn("systemctl restart ace-tech-support", self.read("log"))

    def test_second_run_changes_nothing(self):
        self.run_()
        before = (self.read("hub/.env"), self.read("agent.env"), self.read("log"))
        r = self.run_()
        self.assertEqual(r.returncode, 0)
        self.assertIn("already registered", r.stdout)
        self.assertEqual((self.read("hub/.env"), self.read("agent.env"), self.read("log")), before)

    def test_empty_or_missing_host_list_is_left_alone(self):
        for text in ("A=1\nALLOWED_AGENT_HOSTS=\n", "A=1\n"):
            self.write("hub/.env", text)
            self.write("agent.env", "ACE_HUB_TOKEN=HUB-SECRET\nACE_INGEST_TOKEN=\nACE_BIND_HOST=172.24.0.1\n")
            self.assertEqual(self.run_().returncode, 0)
            self.assertEqual(self.read("hub/.env"), text)  # empty means "any host": adding one would cut off the others

    def test_failure_is_reported_and_nothing_saved(self):
        r = self.run_(FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already exists", r.stdout + r.stderr)
        self.assertNotIn("HUB-SECRET", r.stdout + r.stderr)
        self.assertIn("ACE_INGEST_TOKEN=\n", self.read("agent.env"))
