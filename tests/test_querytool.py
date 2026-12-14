import json, os, subprocess, sys, unittest
from acetech.querytool import run_query
from tests import pg


class QueryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pg.build()

    def q(self, sql):
        return run_query(pg.RO_DSN, sql)

    def count(self):
        return pg.psql("acetest", "-tA", sql='select count(*) from "Customer";').strip()

    def test_select_is_capped(self):
        r = self.q('select * from "Customer"')
        self.assertEqual((len(r["rows"]), r["truncated"]), (50, True))
        json.dumps(r)

    def test_writes_refused(self):
        for sql in ('update "Customer" set name=\'x\'', 'delete from "Customer"',
                    'with d as (delete from "Customer" returning 1) select * from d', "create table t(i int)",
                    'truncate "Customer"', "create temp table t(i int)"):
            self.assertIn("error", self.q(sql), sql)
        self.assertEqual(self.count(), "60")

    def test_two_statements_refused(self):
        self.assertIn("error", self.q("select 1; select 2"))
        self.assertIn("error", self.q('commit; delete from "Customer"'))

    def test_secrets_refused(self):
        self.assertIn("error", self.q('select "passwordHash" from "User"'))
        self.assertIn("error", self.q('select * from "User"'))
        self.assertIn("error", self.q('select * from "PartnerApiKey"'))
        self.assertIn("error", self.q('select * from "UserPushToken"'))
        self.assertEqual(self.q('select email from "User"')["rows"], [["a@x.in"]])

    def test_set_cannot_unlock_writes(self):
        self.q("set default_transaction_read_only = off")
        self.q("set session characteristics as transaction read write")
        self.assertIn("error", self.q('update "Customer" set name=\'x\''))
        self.assertEqual(pg.psql("acetest", "-tA", sql='select count(*) from "Customer" where name=\'x\';').strip(), "0")

    def test_grants_survive_a_missing_table_and_never_half_apply(self):
        with open(os.path.join(pg.ROOT, "deploy", "readonly.sql")) as f, open(os.path.join(pg.ROOT, "tests", "fixtures", "portal.sql")) as g:
            sql, fixture = f.read(), g.read()
        dsn = pg.RO_DSN.replace("/acetest", "/acepartial")
        def fresh():
            pg.psql("postgres", sql="DROP DATABASE IF EXISTS acepartial WITH (FORCE); CREATE DATABASE acepartial;")
            pg.psql("acepartial", sql=fixture + 'DROP TABLE "UserPushToken";')
        fresh()
        pg.psql("acepartial", "-v", "ro_password=test-only", sql=sql)
        self.assertIn("error", run_query(dsn, 'select "passwordHash" from "User"'))
        self.assertIn("error", run_query(dsn, 'select * from "PartnerApiKey"'))
        self.assertEqual(run_query(dsn, 'select email from "User"')["rows"], [["a@x.in"]])
        fresh()
        self.assertIn("COMMIT;", sql)
        with self.assertRaises(subprocess.CalledProcessError):
            pg.psql("acepartial", "-v", "ro_password=test-only", sql=sql.replace("COMMIT;", "select 1/0;\nCOMMIT;"))
        self.assertIn("error", run_query(dsn, 'select * from "Customer"'))

    def test_percent_sign_is_not_a_parameter(self):
        self.assertEqual(self.q('select count(*) from "Customer" where name like \'%1\'')["rows"], [[6]])

    def test_unreachable_database_is_an_error_without_the_password(self):
        r = run_query("postgresql://ace_tech_ro:hunter2@127.0.0.1:1/x?connect_timeout=2", "select 1")
        self.assertIn("error", r)
        self.assertNotIn("hunter2", r["error"])

    def test_mcp_lists_and_calls_query(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "query", "arguments": {"sql": "select 7"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "nope"},
        ]
        out = subprocess.run([sys.executable, "-m", "acetech.querytool"], input="".join(json.dumps(m) + "\n" for m in msgs),
                             capture_output=True, text=True, cwd=pg.ROOT, env={**os.environ, "ACE_RO_DSN": pg.RO_DSN}, timeout=30)
        replies = {r["id"]: r for r in map(json.loads, out.stdout.splitlines())}
        self.assertEqual(sorted(replies), [1, 2, 3, 4])
        self.assertEqual([t["name"] for t in replies[2]["result"]["tools"]], ["query"])
        self.assertEqual(json.loads(replies[3]["result"]["content"][0]["text"])["rows"], [[7]])
        self.assertEqual(replies[4]["error"]["code"], -32601)
