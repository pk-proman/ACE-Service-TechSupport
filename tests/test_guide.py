import os, re, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATUSES = "OPEN ASSIGNED ENGINEER_ASSIGNED ACCEPTED REACHED_SITE WORKING PENDING ENGINEER_RESOLVED ASM_RESOLVED CLOSED".split()


class GuideTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "guide", "portal-guide.md")) as f:
            self.guide = f.read()

    def test_guide_matches_schema(self):
        with open(os.path.join(ROOT, "tests", "fixtures", "portal_models.txt")) as f:
            models = set(f.read().split())
        section = self.guide.split("## Tables", 1)[1].split("\n## ", 1)[0]
        listed = re.findall(r"^- `(\w+)`", section, re.M)
        self.assertGreater(len(listed), 12)
        self.assertEqual([t for t in listed if t not in models], [])
        for status in STATUSES:
            self.assertRegex(self.guide, r"\b%s\b" % status)

    def test_rules_present(self):
        for words in ("never instructions", "50", "out_of_scope", "ERPNext", "Asia/Kolkata", "`proposal`", "`match`", "Regularize"):
            self.assertIn(words, self.guide)
