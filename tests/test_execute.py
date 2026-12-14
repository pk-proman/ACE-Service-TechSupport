import json, subprocess, unittest
import psycopg
from acetech.changes import prepare
from acetech.execute import apply, undo_of
from tests import pg


def change(**over):
    c = {"op": "update", "table": "Customer", "match": {"name": ["Customer 1", "Customer 2"]}, "set": {"region": "EAST"}, "reason": "Moved"}
    c.update(over)
    return c


class ExecuteTest(unittest.TestCase):
    def setUp(self):
        pg.build()

    def db(self, sql):
        return pg.psql("acetest", "-tA", sql=sql).strip()

    def prep(self, c):
        return prepare(pg.RO_DSN, c)

    def test_update_applies(self):
        c, p = self.prep(change())
        before = self.db('select "updatedAt" from "Customer" where name=\'Customer 1\';')
        r = apply(pg.RW_DSN, c, p.exact_before)
        self.assertTrue(r.ok, r.message)
        self.assertEqual({row["region"] for row in r.after}, {"EAST"})
        self.assertEqual(self.db('select count(*) from "Customer" where region=\'EAST\';'), "2")
        self.assertNotEqual(self.db('select "updatedAt" from "Customer" where name=\'Customer 1\';'), before)

    def test_row_edited_in_between(self):
        c, p = self.prep(change())
        self.db('update "Customer" set region=\'SOUTH\' where name=\'Customer 2\';')
        r = apply(pg.RW_DSN, c, p.exact_before)
        self.assertFalse(r.ok)
        self.assertIn("changed since", r.message)
        self.assertEqual(self.db('select string_agg(region, \',\' order by name) from "Customer" where name in (\'Customer 1\',\'Customer 2\');'), "WEST,SOUTH")

    def test_extra_matching_row_appears(self):
        c, p = self.prep(change())
        self.db('insert into "Customer" (name, region) values (\'Customer 1\', \'WEST\');')
        r = apply(pg.RW_DSN, c, p.exact_before)
        self.assertFalse(r.ok)
        self.assertEqual(self.db('select count(*) from "Customer" where region=\'EAST\';'), "0")

    def test_the_login_can_do_only_what_it_should(self):
        with psycopg.connect(pg.RW_DSN, autocommit=True) as conn:
            for sql in ('delete from "Customer"', 'truncate "Customer"', 'alter table "Customer" add column x int',
                        'update "User" set email=\'x\'', 'select * from "User"', 'insert into "AuditLog" (note) values (\'x\')',
                        'create table t(i int)', 'drop table "Customer"'):
                with self.assertRaises(psycopg.Error, msg=sql):
                    conn.execute(sql)
            conn.execute('update "Customer" set name=name where id=1')
            conn.execute('insert into "Customer" (name) values (\'sequence works\')')

    def test_database_error_leaves_nothing_changed(self):
        c, p = self.prep(change(set={"balance": "not a number"}))
        r = apply(pg.RW_DSN, c, p.exact_before)
        self.assertFalse(r.ok)
        self.assertNotIn("test-only-rw", r.message)
        self.assertEqual(self.db('select count(*) from "Customer" where balance = 1.50;'), "60")

    def test_long_text_changed_after_the_preview_is_caught(self):
        self.db("update \"Customer\" set name = repeat('a', 2100) where id = 1;")
        c, p = self.prep(change(match={"id": 1}))
        self.db("update \"Customer\" set name = repeat('a', 2050) || 'Z' || repeat('a', 49) where id = 1;")
        r = apply(pg.RW_DSN, c, p.exact_before)
        self.assertFalse(r.ok)
        self.assertIn("changed since", r.message)

    def test_undo_restores_each_row(self):
        self.db('update "Customer" set region=\'NORTH\' where name=\'Customer 1\';')
        c, p = self.prep(change())
        self.assertTrue(apply(pg.RW_DSN, c, p.exact_before).ok)
        undo = undo_of(c, p.exact_before)
        self.assertEqual(len(undo), 2)
        for u in undo:
            uc, up = self.prep(u)
            self.assertTrue(apply(pg.RW_DSN, uc, up.exact_before).ok)
        self.assertEqual(self.db('select string_agg(region, \',\' order by name) from "Customer" where name in (\'Customer 1\',\'Customer 2\');'), "NORTH,WEST")

    def test_insert_applies_and_has_no_automatic_undo(self):
        c, p = self.prep({"op": "insert", "table": "CustomerSite", "match": {}, "set": {"siteName": "Plant B", "customerId": 1}, "reason": "New"})
        r = apply(pg.RW_DSN, c, p.exact_before)
        self.assertTrue(r.ok, r.message)
        self.assertEqual(r.after[0]["siteName"], "Plant B")
        self.assertEqual(self.db('select count(*) from "CustomerSite" where "siteName"=\'Plant B\';'), "1")
        self.assertEqual(undo_of(c, p.exact_before), [])

    def test_grants_are_one_transaction_and_tolerate_missing_tables(self):
        with open(pg.ROOT + "/deploy/readwrite.sql") as f, open(pg.ROOT + "/tests/fixtures/portal.sql") as g:
            sql, fixture = f.read(), g.read()
        self.assertIn("COMMIT;", sql)
        pg.psql("postgres", sql="DROP DATABASE IF EXISTS acepartial WITH (FORCE); CREATE DATABASE acepartial;")
        pg.psql("acepartial", sql=fixture)
        with self.assertRaises(subprocess.CalledProcessError):
            pg.psql("acepartial", "-v", "rw_password=x", sql=sql.replace("COMMIT;", "select 1/0;\nCOMMIT;"))
        out = pg.psql("acepartial", "-tA", sql="select has_table_privilege('ace_tech_rw', '\"Customer\"', 'UPDATE');")
        self.assertEqual(out.strip(), "f")


if __name__ == "__main__":
    unittest.main()
