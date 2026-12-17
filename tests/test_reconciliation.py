"""M1.3: independent expected-outcome reconciliation tests."""
import argparse
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = "duckdb"
TS = "2026-01-01 10:00:00"

class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        if ENGINE == "duckdb":
            import duckdb
            self.c = duckdb.connect(":memory:")
        else:
            self.c = sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        for name in ("01_schema.sql", "04_record_validation.sql", "05_reconciliation.sql"):
            self.script(name)

    def script(self, name):
        sql = (ROOT / "sql" / name).read_text(encoding="utf-8")
        (self.c.execute if ENGINE == "duckdb" else self.c.executescript)(sql)

    def insert(self, table, rows):
        self.c.executemany(f"INSERT INTO {table} VALUES ({','.join('?' for _ in rows[0])})", rows)

    def rows(self):
        return self.c.execute(
            "SELECT order_id,status,gross_delta_cents,paid_delta_cents,refunded_delta_cents "
            "FROM order_reconciliation ORDER BY order_id"
        ).fetchall()

    def summary(self):
        cur = self.c.execute("SELECT * FROM reconciliation_summary")
        names = [d[0] for d in cur.description]
        return dict(zip(names,cur.fetchone()))

    def reasons(self):
        return {r[0] for r in self.c.execute("SELECT rule_code FROM readiness_reasons").fetchall()}

    def setup_clean(self, order=100, price=1000, payment=1000, control=True):
        self.insert("raw_customers", [(order,order,"Customer",TS)])
        self.insert("raw_orders", [(order,order,order,"PAID","USD",TS,TS)])
        self.insert("raw_order_items", [(order,order,order,1,price,TS)])
        self.insert("raw_payments", [(order,order,order,payment,TS)])
        if control:
            self.insert("source_order_control",[(order,1,price,1,payment,0,0)])

    def test_original_fixture(self):
        self.script("02_fixture.sql")
        self.assertEqual(self.rows(),[
            (1001,"MATCH",0,0,0),(1002,"MISSING_ORDER",-7500,-7500,0),
            (1003,"MATCH",0,0,0),(1004,"MISMATCH",0,0,-500),
            (1005,"MISMATCH",0,-2000,0),(1006,"MATCH",0,0,0)])
        s=self.summary()
        fields=["expected_order_count","accepted_order_count","matched_orders","missing_orders",
                "mismatched_orders","unexpected_orders","expected_items","accepted_items",
                "expected_payments","accepted_payments","expected_refunds","accepted_refunds",
                "expected_gross_cents","accepted_gross_cents","expected_paid_cents","accepted_paid_cents",
                "expected_refunded_cents","accepted_refunded_cents","expected_net_collected_cents",
                "accepted_net_collected_cents","net_collected_delta_cents","raw_records",
                "accepted_records","suppressed_records","quarantined_records","accountability_issue_count","readiness"]
        self.assertEqual([s[f] for f in fields],
            [6,5,3,1,2,0,7,6,7,5,2,1,31000,23500,31000,21500,1500,1000,
             29500,20500,-9000,29,19,2,8,0,"BLOCKED"])
        self.assertEqual(self.reasons(),{"MISSING_ORDERS","ORDER_MISMATCHES","QUARANTINED_RECORDS"})

    def test_clean_and_publication_unchanged(self):
        self.setup_clean()
        self.insert("published_order_metrics",[(999,10,"USD",100,100,0)])
        self.assertEqual(self.rows(),[(100,"MATCH",0,0,0)])
        self.assertEqual(self.reasons(),set())
        self.assertEqual(self.summary()["readiness"],"READY")
        self.assertEqual(self.c.execute("SELECT * FROM published_order_metrics").fetchall(),[(999,10,"USD",100,100,0)])

    def test_count_difference_even_when_amount_matches(self):
        self.setup_clean()
        self.c.execute("UPDATE source_order_control SET expected_payment_count=2 WHERE order_id=100")
        self.assertEqual(self.rows(),[(100,"MISMATCH",0,0,0)])
        self.assertEqual(self.c.execute("SELECT * FROM reconciliation_findings").fetchall(),[(100,"PAYMENT_COUNT_MISMATCH")])

    def test_missing_and_unexpected_keys(self):
        self.setup_clean(price=0,control=False)
        self.insert("source_order_control",[(200,1,500,1,500,0,0)])
        self.assertEqual(self.rows(),[(100,"UNEXPECTED_ORDER",None,None,None),(200,"MISSING_ORDER",-500,-500,0)])
        self.assertEqual(self.reasons(),{"MISSING_ORDERS","UNEXPECTED_ORDERS"})
        self.assertEqual(self.summary()["unexpected_orders"],1)

    def test_offsetting_order_errors(self):
        self.setup_clean(100,price=1100)
        self.setup_clean(200,price=900)
        self.c.execute("UPDATE source_order_control SET expected_gross_cents=1000")
        self.assertEqual(self.rows(),[(100,"MISMATCH",100,0,0),(200,"MISMATCH",-100,0,0)])
        s=self.summary()
        self.assertEqual((s["gross_delta_cents"],s["gross_absolute_delta_controlled_cents"],s["readiness"]),(0,200,"BLOCKED"))

    def test_fanout(self):
        self.setup_clean(price=1000,payment=700)
        self.insert("raw_order_items",[(101,101,100,1,200,TS)])
        self.insert("raw_payments",[(101,101,100,500,TS)])
        self.insert("raw_refunds",[(1,1,100,100,TS),(2,2,101,50,TS),(3,3,101,25,TS)])
        self.c.execute("UPDATE source_order_control SET expected_item_count=2,expected_gross_cents=1200,expected_payment_count=2,expected_paid_cents=1200,expected_refund_count=3,expected_refunded_cents=175")
        result=self.c.execute("SELECT item_count,gross_cents,payment_count,paid_cents,refund_count,refunded_cents FROM staged_order_totals").fetchall()
        self.assertEqual(result,[(2,1200,2,1200,3,175)])
        self.assertEqual(self.rows(),[(100,"MATCH",0,0,0)])

    def test_safe_retry_does_not_block(self):
        self.setup_clean()
        self.insert("raw_payments",[(101,100,100,1000,TS)])
        self.assertEqual(self.rows(),[(100,"MATCH",0,0,0)])
        s=self.summary()
        self.assertEqual((s["suppressed_records"],s["readiness"]),(1,"READY"))

    def test_orphan_blocks_otherwise_matched_orders(self):
        self.setup_clean()
        self.insert("raw_payments",[(101,101,999,100,TS)])
        self.assertEqual(self.rows(),[(100,"MATCH",0,0,0)])
        self.assertEqual(self.reasons(),{"QUARANTINED_RECORDS"})
        self.assertEqual(self.summary()["readiness"],"BLOCKED")

    def test_empty_and_missing_controls(self):
        self.assertEqual(self.rows(),[])
        self.assertEqual(self.reasons(),{"NO_SOURCE_CONTROLS"})
        self.assertEqual(self.summary()["readiness"],"BLOCKED")
        self.setup_clean(control=False)
        self.assertEqual(self.reasons(),{"NO_SOURCE_CONTROLS","UNEXPECTED_ORDERS"})
        self.assertIsNone(self.summary()["gross_delta_cents"])

    def test_repeat_queries_deterministic(self):
        self.setup_clean()
        a=self.rows()
        self.assertEqual(self.rows(),a)
        self.assertEqual(self.c.execute("SELECT * FROM decision_accountability_issues").fetchall(),[])

if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",choices=("duckdb","sqlite"),default="duckdb")
    ENGINE=p.parse_args().engine
    unittest.main(argv=[__file__],verbosity=2)
