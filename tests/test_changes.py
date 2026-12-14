import unittest
from acetech import changes
from acetech.changes import Refused, validate, code_of, prepare
from tests import pg


def upd(**over):
    c = {"op": "update", "table": "Customer", "match": {"name": "Customer 1"}, "set": {"region": "EAST"}, "reason": "Moved"}
    c.update(over)
    return c


class ValidateTest(unittest.TestCase):
    def test_valid_update_is_returned_in_canonical_form(self):
        c = validate(upd())
        self.assertEqual(c, upd())
        self.assertEqual(list(c), sorted(c))

    def test_unknown_keys_and_ops_refused(self):
        for bad in (upd(extra=1), upd(op="delete"), upd(op="UPDATE"), {"op": "update"}):
            with self.assertRaises(Refused): validate(bad)

    def test_only_listed_tables(self):
        for t in ("User", "AuditLog", "PartnerApiKey", "customer", "Customer; drop", "_prisma_migrations", ""):
            with self.assertRaises(Refused): validate(upd(table=t))
        for t in changes.TABLES: validate(upd(table=t))

    def test_update_needs_a_match_and_insert_has_none(self):
        with self.assertRaises(Refused): validate(upd(match={}))
        with self.assertRaises(Refused): validate(upd(op="insert"))
        validate(upd(op="insert", match={}))
        with self.assertRaises(Refused): validate(upd(set={}))

    def test_forbidden_columns(self):
        for col in ("id", "createdAt"):
            with self.assertRaises(Refused): validate(upd(set={col: 1}))
        for col in ("status", "closedAt", "ticketNo"):
            with self.assertRaises(Refused): validate(upd(table="Ticket", set={col: "x"}))
        validate(upd(table="Ticket", match={"status": "OPEN"}, set={"subject": "x"}))
        validate(upd(match={"id": 5}))

    def test_values_are_plain(self):
        for bad in ({"region": {"a": 1}}, {"region": [1]}, {"region": object()}):
            with self.assertRaises(Refused): validate(upd(set=bad))
        with self.assertRaises(Refused): validate(upd(match={"id": list(range(51))}))
        with self.assertRaises(Refused): validate(upd(match={"id": [[1]]}))
        validate(upd(match={"id": [1, 2, 3]}, set={"region": None, "balance": 2.5}))

    def test_column_names_cannot_carry_sql(self):
        for col in ('name" = \'x', "a b", "x;y", "", "1a", 'a"'):
            with self.assertRaises(Refused): validate(upd(set={col: 1}))
            with self.assertRaises(Refused): validate(upd(match={col: 1}))

    def test_reason_required(self):
        for r in ("", "  ", None, "x" * 501):
            with self.assertRaises(Refused): validate(upd(reason=r))

    def test_code_follows_every_value(self):
        base = code_of(validate(upd()))
        self.assertRegex(base, r"^[0-9a-f]{8}$")
        self.assertEqual(base, code_of(validate({"reason": "Moved", "set": {"region": "EAST"}, "match": {"name": "Customer 1"},
                                                  "table": "Customer", "op": "update"})))
        for other in (upd(set={"region": "WEST"}), upd(match={"name": "Customer 2"}), upd(reason="Other"), upd(table="Equipment")):
            self.assertNotEqual(base, code_of(validate(other)))


class PrepareTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pg.build()

    def test_preview_update(self):
        c, p = prepare(pg.RO_DSN, upd(match={"name": ["Customer 1", "Customer 2"]}))
        self.assertEqual([r["name"] for r in p.rows_before], ["Customer 1", "Customer 2"])
        self.assertEqual({r["region"] for r in p.rows_after}, {"EAST"})
        self.assertEqual({r["region"] for r in p.rows_before}, {"WEST"})
        self.assertIn('UPDATE "Customer"', p.sql_text)
        self.assertIn("'Customer 2'", p.sql_text)

    def test_row_limits(self):
        with self.assertRaisesRegex(Refused, "more than 50"): prepare(pg.RO_DSN, upd(match={"region": "WEST"}))
        with self.assertRaisesRegex(Refused, "no rows"): prepare(pg.RO_DSN, upd(match={"name": "nobody"}))

    def test_columns_must_exist(self):
        for bad in (upd(set={"nonexistent": 1}), upd(match={"nonexistent": 1})):
            with self.assertRaisesRegex(Refused, "no column"): prepare(pg.RO_DSN, bad)

    def test_a_value_is_never_sql(self):
        evil = "x'; drop table \"Customer\";--"
        c, p = prepare(pg.RO_DSN, upd(set={"region": evil}))
        self.assertIn("'x''; drop table", p.sql_text)
        self.assertEqual(pg.psql("acetest", "-tA", sql='select count(*) from "Customer";').strip(), "60")

    def test_insert_gets_an_id_and_updated_at(self):
        c, p = prepare(pg.RO_DSN, {"op": "insert", "table": "CustomerSite", "match": {}, "set": {"siteName": "Plant B", "customerId": 1},
                                   "reason": "New site"})
        self.assertRegex(c["set"]["id"], r"^[0-9a-f-]{36}$")
        self.assertEqual(p.rows_before, [])
        self.assertEqual(p.rows_after[0]["siteName"], "Plant B")
        self.assertIn('INSERT INTO "CustomerSite"', p.sql_text)
        self.assertIn('"updatedAt"', p.sql_text)
        c2, _ = prepare(pg.RO_DSN, c)
        self.assertEqual(c2, c)  # preparing a prepared change changes nothing

    def test_an_insert_cannot_pick_an_id_the_database_chooses(self):
        with self.assertRaisesRegex(Refused, "chosen by the database"):
            prepare(pg.RO_DSN, {"op": "insert", "table": "Customer", "match": {}, "set": {"id": 999, "name": "X"}, "reason": "New"})
        c, _ = prepare(pg.RO_DSN, {"op": "insert", "table": "CustomerSite", "match": {}, "set": {"id": "my-own-id", "siteName": "X"}, "reason": "New"})
        self.assertEqual(c["set"]["id"], "my-own-id")

    def test_exact_rows_keep_long_text_the_preview_shortens(self):
        self.addCleanup(pg.psql, "acetest", sql="update \"Customer\" set name = 'Customer 1' where id = 1;")
        pg.psql("acetest", sql="update \"Customer\" set name = repeat('a', 2100) where id = 1;")
        c, p = prepare(pg.RO_DSN, upd(match={"id": 1}))
        self.assertEqual(len(p.exact_before[0]["name"]), 2100)
        self.assertLess(len(p.rows_before[0]["name"]), 2100)

    def test_numeric_id_is_left_to_the_database(self):
        c, p = prepare(pg.RO_DSN, {"op": "insert", "table": "Customer", "match": {}, "set": {"name": "New"}, "reason": "New customer"})
        self.assertNotIn("id", c["set"])

    def test_text_and_enum_like_values_compare_to_text_ids(self):
        c, p = prepare(pg.RO_DSN, upd(table="CustomerSite", match={"id": ["s-1"]}, set={"city": "Mumbai"}))
        self.assertEqual(p.rows_before[0]["city"], "Pune")

    def test_table_without_id_refused(self):
        import acetech.changes as ch
        ch.TABLES = ch.TABLES | {"NoId"}
        self.addCleanup(setattr, ch, "TABLES", ch.TABLES - {"NoId"})
        with self.assertRaisesRegex(Refused, "no id column"): prepare(pg.RO_DSN, upd(table="NoId", match={"code": "a"}, set={"v": 1}))


if __name__ == "__main__":
    unittest.main()
