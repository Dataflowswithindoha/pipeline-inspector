"""Run the SQL starter in a fresh in-memory database, and verify the fixture."""
import argparse
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=("duckdb", "sqlite"), default="duckdb")
    args = parser.parse_args()
    if args.engine == "duckdb":
        try:
            import duckdb
        except ImportError:
            parser.error("Install duckdb with: python -m pip install -r requirements.txt")
        conn = duckdb.connect(":memory:")
        execute_script = conn.execute
    else:
        conn = sqlite3.connect(":memory:")
        execute_script = conn.executescript
    try:
        for sql in sorted((ROOT / "sql").glob("*.sql")):
            execute_script(sql.read_text(encoding="utf-8"))
        expected_counts = {
            "raw_customers": 2, "raw_orders": 8, "raw_order_items": 8,
            "raw_payments": 8, "raw_refunds": 3, "source_order_control": 6,
            "published_order_metrics": 0,
        }
        for table, count in expected_counts.items():
            actual = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            assert actual == count, (table, actual, count)
        findings = conn.execute(
            "SELECT entity, business_id, rule, occurrences FROM baseline_findings "
            "ORDER BY entity, business_id, rule"
        ).fetchall()
        expected_findings = {
            ("orders", 1001, "REPEATED_ORDER_ID", 2),
            ("orders", 1002, "REPEATED_ORDER_ID", 2),
            ("order_items", 503, "NULL_PRICE", 1),
            ("order_items", 507, "NONPOSITIVE_QUANTITY", 1),
            ("order_items", 507, "ORPHAN_ORDER", 1),
            ("payments", 704, "REPEATED_PAYMENT_ID", 2),
            ("payments", 707, "ORPHAN_ORDER", 1),
            ("refunds", 902, "REFUND_EXCEEDS_PAYMENT", 1),
            ("refunds", 903, "ORPHAN_PAYMENT", 1),
        }
        assert set(findings) == expected_findings and len(findings) == len(expected_findings)
        reconciliation = conn.execute(
            "SELECT order_id, raw_order_count, gross_delta_cents, payment_delta_cents, "
            "refund_delta_cents, reconciliation_status FROM baseline_reconciliation ORDER BY order_id"
        ).fetchall()
        assert reconciliation == [
            (1001, 2, 0, 0, 0, "INVESTIGATE"),
            (1002, 2, None, 0, 0, "INVESTIGATE"),
            (1003, 1, 0, 3000, 0, "INVESTIGATE"),
            (1004, 1, 0, 0, 4000, "INVESTIGATE"),
            (1005, 1, 0, -2000, 0, "INVESTIGATE"),
            (1006, 1, 0, 0, 0, "MATCH"),
        ], reconciliation
        decisions = conn.execute(
            "SELECT * FROM record_accountability ORDER BY entity"
        ).fetchall()
        assert decisions == [
            ("customers", 2, 2, 0, 0),
            ("order_items", 8, 6, 0, 2),
            ("orders", 8, 5, 1, 2),
            ("payments", 8, 5, 1, 2),
            ("refunds", 3, 1, 0, 2),
        ], decisions
        print(f"Engine: {args.engine}")
        print("All fixture, diagnostic, and reconciliation assertions passed.")
        print("\nFindings (entity, business ID, rule, occurrences):")
        for row in findings:
            print(row)
        print("\nReconciliation (order ID, raw order count, gross delta cents, "
              "payment delta cents, refund delta cents, state):")
        for row in reconciliation:
            print(row)
        print("\nAccountability (entity, raw, accepted, suppressed, quarantined):")
        for row in decisions:
            print(row)
    finally:
        conn.close()

if __name__ == "__main__":
    main()
