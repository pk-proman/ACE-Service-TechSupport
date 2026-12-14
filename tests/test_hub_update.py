import json, os, subprocess, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE = '''#!/bin/sh
echo "$@" >> "$LOG"
cat > "$SENT"
[ -n "$FAIL" ] && { echo "agent not found" >&2; exit 1; }
echo updated
'''


class HubUpdateTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        os.makedirs(os.path.join(self.tmp, "bin"))
        os.makedirs(os.path.join(self.tmp, "hub"))
        with open(os.path.join(self.tmp, "bin", "docker"), "w") as f:
            f.write(FAKE)
        os.chmod(os.path.join(self.tmp, "bin", "docker"), 0o755)
        with open(os.path.join(self.tmp, "register.json"), "w") as f:
            json.dump({"slug": "ace-tech-support", "base_url": "http://172.24.0.1:8089", "input_schema": {"type": "object"}}, f)

    def run_(self, **extra):
        env = {"PATH": os.path.join(self.tmp, "bin") + ":" + os.environ["PATH"], "HUB_DIR": os.path.join(self.tmp, "hub"),
               "ACE_REGISTER_JSON": os.path.join(self.tmp, "register.json"), "LOG": os.path.join(self.tmp, "log"),
               "SENT": os.path.join(self.tmp, "sent"), **extra}
        return subprocess.run(["bash", os.path.join(ROOT, "deploy", "hub-update.sh")], env=env, capture_output=True, text=True)

    def test_sends_the_definition_without_credentials(self):
        r = self.run_()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("updated", r.stdout)
        with open(os.path.join(self.tmp, "sent")) as f:
            sent = json.load(f)
        self.assertEqual(sent["slug"], "ace-tech-support")
        self.assertNotIn("credentials", sent)  # left out means: keep the stored one

    def test_failure_is_reported(self):
        r = self.run_(FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("agent not found", r.stdout + r.stderr)
