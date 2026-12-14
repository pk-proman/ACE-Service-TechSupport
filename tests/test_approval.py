import json, logging, os, tempfile, unittest
from acetech.config import Config
from acetech.runner import Answer
from acetech.service import handle_run, work_once
from acetech.store import Store
from tests import pg

CHANGE = {"op": "update", "table": "Customer", "match": {"name": ["Customer 1", "Customer 2"]}, "set": {"region": "EAST"}, "reason": "Moved to East"}


class ApprovalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pg.build()

    def setUp(self):
        pg.build()
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        dsn_file = os.path.join(d.name, "rw-dsn")
        with open(dsn_file, "w") as f:
            f.write(pg.RW_DSN + "\n")
        self.config = Config.load({"ACE_OWNER_EMAIL": "o@x.in", "ACE_HUB_TOKEN": "t", "ACE_CODE_DIR": d.name,
                                   "ACE_DB_PATH": os.path.join(d.name, "r.db"), "ACE_RW_DSN_FILE": dsn_file})
        self.store = Store(self.config.db_path)
        self.n = 0
        self.next_change = CHANGE

    def run_(self, by="o@x.in", run_id=None, **inp):
        self.n += 1
        return handle_run(self.config, self.store, {"runId": run_id or str(self.n), "input": inp, "requestedBy": by})

    def ask(self, config, prompt, session_id):
        return Answer("proposal", "Two customers moved to East.", "s1", self.next_change)

    def propose(self):
        self.run_(action="new", title="Move", body="Move Customer 1 and 2 to EAST")
        work_once(self.config, self.store, ask=self.ask)
        return self.store.get("ACE-0001")

    def db(self, sql):
        return pg.psql("acetest", "-tA", sql=sql).strip()

    def regions(self):
        return self.db('select string_agg(region, \',\' order by name) from "Customer" where name in (\'Customer 1\',\'Customer 2\');')

    def test_proposal_shows_everything_and_changes_nothing(self):
        r = self.propose()
        self.assertEqual(r["status"], "awaiting_approval")
        text = r["conversation"][-1]["text"]
        code = r["proposal"]["code"]
        for needed in ("Moved to East", "Customer", "region", "WEST", "EAST", "UPDATE \"Customer\"", "approve", "ACE-0001", code):
            self.assertIn(needed, text)
        self.assertEqual(self.regions(), "WEST,WEST")
        state = self.run_(action="status", ref="ACE-0001")
        self.assertEqual(state["output"]["status"], "awaiting_approval")

    def test_approve_applies_once(self):
        code = self.propose()["proposal"]["code"]
        r = self.run_(action="approve", ref="ACE-0001", body=code, run_id="A")
        self.assertEqual((r["status"], r["output"]["status"]), ("succeeded", "done"))
        self.assertIn("undo", r["output"]["reply"].lower())
        self.assertEqual(self.regions(), "EAST,EAST")
        again = self.run_(action="approve", ref="ACE-0001", body=code)
        self.assertEqual(again["status"], "failed")
        self.assertIn("not waiting for approval", again["error"])
        same_run = self.run_(action="approve", ref="ACE-0001", body=code, run_id="A")
        self.assertEqual(same_run["status"], "succeeded")
        self.assertEqual(self.db('select count(*) from "Customer" where region=\'EAST\';'), "2")

    def test_wrong_code_and_wrong_person(self):
        code = self.propose()["proposal"]["code"]
        for body, by in (("00000000", "o@x.in"), ("", "o@x.in"), (code, "other@x.in")):
            r = self.run_(by=by, action="approve", ref="ACE-0001", body=body or " ")
            self.assertEqual(r["status"], "failed")
            self.assertNotIn(code, r.get("error", ""))
        self.assertEqual(self.regions(), "WEST,WEST")
        self.assertEqual(self.run_(action="approve", ref="ACE-0001", body=code)["output"]["status"], "done")

    def test_a_revised_proposal_voids_the_old_code(self):
        old = self.propose()["proposal"]["code"]
        self.run_(action="reply", ref="ACE-0001", body="Make it NORTH instead")
        self.assertIsNone(self.store.get("ACE-0001")["proposal"])
        self.next_change = {**CHANGE, "set": {"region": "NORTH"}}
        work_once(self.config, self.store, ask=self.ask)
        new = self.store.get("ACE-0001")["proposal"]["code"]
        self.assertNotEqual(old, new)
        self.assertEqual(self.run_(action="approve", ref="ACE-0001", body=old)["status"], "failed")
        self.assertEqual(self.run_(action="approve", ref="ACE-0001", body=new)["output"]["status"], "done")
        self.assertEqual(self.regions(), "NORTH,NORTH")

    def test_rows_changed_before_approval(self):
        code = self.propose()["proposal"]["code"]
        self.db('update "Customer" set region=\'SOUTH\' where name=\'Customer 2\';')
        r = self.run_(action="approve", ref="ACE-0001", body=code)
        self.assertEqual(r["output"]["status"], "needs_input")
        self.assertIn("changed since", r["output"]["reply"])
        self.assertEqual(self.regions(), "WEST,SOUTH")
        self.assertIsNone(self.store.get("ACE-0001")["proposal"])

    def test_restart_while_applying_is_never_rerun(self):
        code = self.propose()["proposal"]["code"]
        self.assertTrue(self.store.transition("ACE-0001", {"awaiting_approval"}, "applying"))
        self.assertEqual(self.store.fail_running("Server restarted"), 1)
        r = self.store.get("ACE-0001")
        self.assertEqual(r["status"], "needs_check")
        self.assertIn("may or may not", r["conversation"][-1]["text"])
        self.assertEqual(self.run_(action="approve", ref="ACE-0001", body=code)["status"], "failed")
        self.assertEqual(self.regions(), "WEST,WEST")

    def test_reject(self):
        code = self.propose()["proposal"]["code"]
        self.assertEqual(self.run_(action="reject", ref="ACE-0001")["output"]["status"], "rejected")
        self.assertEqual(self.run_(action="approve", ref="ACE-0001", body=code)["status"], "failed")
        self.assertEqual(self.run_(action="reject", ref="ACE-0001")["status"], "failed")
        self.assertEqual(self.regions(), "WEST,WEST")

    def test_undo_is_its_own_approved_change(self):
        self.db('update "Customer" set region=\'NORTH\' where name=\'Customer 1\';')
        code = self.propose()["proposal"]["code"]
        r = self.run_(action="approve", ref="ACE-0001", body=code)
        self.assertIn("2 parts", r["output"]["reply"])
        for part in ("1", "2"):
            self.run_(action="undo", ref="ACE-0001", body=part)
            proposal = self.store.get("ACE-0001")["proposal"]
            self.assertEqual(self.run_(action="approve", ref="ACE-0001", body=proposal["code"])["output"]["status"], "done")
        self.assertEqual(self.regions(), "NORTH,WEST")

    def test_undo_needs_an_applied_change(self):
        self.propose()
        self.assertEqual(self.run_(action="undo", ref="ACE-0001")["status"], "failed")

    def test_a_change_that_is_not_allowed_is_explained_not_proposed(self):
        self.next_change = {**CHANGE, "table": "User", "match": {"id": 1}, "set": {"email": "x"}}
        self.run_(action="new", title="t", body="b")
        work_once(self.config, self.store, ask=self.ask)
        r = self.store.get("ACE-0001")
        self.assertEqual(r["status"], "needs_input")
        self.assertIn("not allowed", r["conversation"][-1]["text"])
        self.assertIsNone(r["proposal"])

    def test_data_fixes_not_set_up(self):
        self.config.rw_dsn_file = ""
        self.run_(action="new", title="t", body="b")
        work_once(self.config, self.store, ask=self.ask)
        r = self.store.get("ACE-0001")
        self.assertEqual(r["status"], "failed")
        self.assertIn("not set up", r["conversation"][-1]["text"])

    def test_insert_proposal_names_the_new_row_and_has_no_undo(self):
        self.next_change = {"op": "insert", "table": "CustomerSite", "match": {}, "set": {"siteName": "Plant B", "customerId": 1}, "reason": "New site"}
        p = self.propose()["proposal"]
        r = self.run_(action="approve", ref="ACE-0001", body=p["code"])
        self.assertEqual(r["output"]["status"], "done")
        self.assertIn("no automatic undo", r["output"]["reply"].lower())
        self.assertIn(p["change"]["set"]["id"], r["output"]["reply"])


if __name__ == "__main__":
    unittest.main()
