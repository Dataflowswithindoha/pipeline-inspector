"""M1.5 file-backed publication and quarantine regression tests."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pipeline_inspector.publication import (Blocked, Stale, PublicationError, capture_candidate,
    connect, head, initialize, publish, transaction, ROOT)
from pipeline_inspector.recovery import request_replay, restore

ENGINE = "duckdb"
TS = "2026-01-01 10:00:00"

class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/("test.duckdb" if ENGINE=="duckdb" else "test.sqlite")
        self.c = connect(self.path, ENGINE)
        self.addCleanup(lambda: self.c.close() if self.c is not None else None)
        initialize(self.c, ENGINE)

    def close(self):
        self.c.close()
        self.c = None

    def reopen(self):
        if self.c is not None:
            self.close()
        self.c = connect(self.path, ENGINE)

    def clean(self):
        with transaction(self.c, ENGINE):
            self.c.execute("INSERT INTO raw_customers VALUES (1,10,'Synthetic',?)",[TS])
            self.c.execute("INSERT INTO raw_orders VALUES (1,100,10,'PAID','USD',?,?)",[TS,TS])
            self.c.execute("INSERT INTO raw_order_items VALUES (1,501,100,1,10000,?)",[TS])
            self.c.execute("INSERT INTO raw_payments VALUES (1,701,100,10000,?)",[TS])
            self.c.execute("INSERT INTO source_order_control VALUES (100,1,10000,1,10000,0,0)")
        self.assertEqual(capture_candidate(self.c,ENGINE,1),"READY")
        self.assertEqual(publish(self.c,ENGINE,1,0),1)

    def change(self, cents):
        # Simulate a coherent replacement snapshot produced by the external
        # M1.4 adapter, not an actual incremental event history.
        with transaction(self.c,ENGINE):
            self.c.execute("UPDATE raw_order_items SET unit_price_cents=?",[cents])
            self.c.execute("UPDATE raw_payments SET amount_cents=?",[cents])
            self.c.execute("UPDATE source_order_control SET expected_gross_cents=?,expected_paid_cents=?",
                           [cents,cents])

    def live(self, conn=None):
        c=conn if conn is not None else self.c
        return c.execute("SELECT order_id,gross_cents,paid_cents,refunded_cents "
                         "FROM published_order_metrics ORDER BY order_id").fetchall()

    def assert_version(self, version, cents):
        self.assertEqual(head(self.c),version)
        self.assertEqual(self.live(),[(100,cents,cents,0)])
        self.assertEqual(self.c.execute("SELECT version,order_id,gross_cents,paid_cents,refunded_cents "
            "FROM published_versioned_metrics").fetchall(),[(version,100,cents,cents,0)])

    def test_corrupted_fixture_quarantine_and_block(self):
        s=(ROOT/"sql"/"02_fixture.sql").read_text()
        (self.c.executescript if ENGINE=="sqlite" else self.c.execute)(s)
        self.assertEqual(capture_candidate(self.c,ENGINE,1),"BLOCKED")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM quarantine_records").fetchone()[0],8)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM quarantine_rule_findings").fetchone()[0],11)
        self.assertEqual({r[0] for r in self.c.execute(
            "SELECT rule_code FROM candidate_blocking_reasons").fetchall()},
            {"MISSING_ORDERS","ORDER_MISMATCHES","QUARANTINED_RECORDS"})
        raw=self.c.execute("SELECT raw_payload_json FROM quarantine_records "
                            "WHERE entity='order_items' AND ingest_id=3").fetchone()[0]
        self.assertIsNone(json.loads(raw)["unit_price_cents"])
        with self.assertRaises(Blocked): publish(self.c,ENGINE,1,0)
        self.assertEqual(head(self.c),0)
        self.assertEqual(self.live(),[])
        self.reopen()
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM quarantine_records").fetchone()[0],8)

    def test_success_reopen_and_retry(self):
        self.clean()
        self.reopen()
        self.assert_version(1,10000)
        self.assertEqual(capture_candidate(self.c,ENGINE,1),"READY")
        self.assertEqual(publish(self.c,ENGINE,1,0),1) # lost acknowledgment
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM publication_versions").fetchone()[0],1)

    def test_blocked_candidate_preserves_last_good_and_repair_history(self):
        self.clean()
        self.c.execute("UPDATE raw_payments SET amount_cents=NULL WHERE ingest_id=1")
        self.assertEqual(capture_candidate(self.c,ENGINE,2),"BLOCKED")
        with self.assertRaises(Blocked): publish(self.c,ENGINE,2,1)
        self.assert_version(1,10000)
        row=self.c.execute("SELECT raw_payload_json FROM quarantine_records "
                           "WHERE snapshot_seq=2 AND entity='payments'").fetchone()
        self.assertIsNone(json.loads(row[0])["amount_cents"])
        self.assertEqual(request_replay(self.c,ENGINE,"rq-1",2,"payments",1,"test-operator","repair"),"rq-1")
        request_replay(self.c,ENGINE,"rq-1",2,"payments",1,"test-operator","repair")
        with self.assertRaises(Stale):
            request_replay(self.c,ENGINE,"rq-1",2,"payments",1,"test-operator","changed")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM replay_requests").fetchone()[0],1)
        self.change(9000)
        self.assertEqual(capture_candidate(self.c,ENGINE,3),"READY")
        self.assertEqual(publish(self.c,ENGINE,3,1),2)
        self.assert_version(2,9000)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM quarantine_records WHERE snapshot_seq=2").fetchone()[0],1)

    def test_stale_inputs_and_identity(self):
        self.clean()
        self.change(9000)
        capture_candidate(self.c,ENGINE,2)
        self.change(8000)
        with self.assertRaises(Stale): publish(self.c,ENGINE,2,1)
        with self.assertRaises(Stale): capture_candidate(self.c,ENGINE,2)
        self.assert_version(1,10000)

    def test_stale_head_and_older_candidate(self):
        self.clean()
        self.change(9000)
        capture_candidate(self.c,ENGINE,2)
        self.change(8000)
        capture_candidate(self.c,ENGINE,3)
        with self.assertRaises(Stale): publish(self.c,ENGINE,2,1)
        with self.assertRaises(Stale): publish(self.c,ENGINE,3,0)
        self.assert_version(1,10000)
        self.assertEqual(publish(self.c,ENGINE,3,1),2)
        self.assert_version(2,8000)

    def test_transaction_failure_and_reopen(self):
        self.clean()
        self.change(9000)
        capture_candidate(self.c,ENGINE,2)
        def fail(point):
            if point=="after_live_delete":
                raise RuntimeError("injected failure")
        with self.assertRaisesRegex(RuntimeError,"injected"):
            publish(self.c,ENGINE,2,1,failure_hook=fail)
        self.reopen()
        self.assert_version(1,10000)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM publication_versions").fetchone()[0],1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM version_order_metrics").fetchone()[0],1)
        def fail_late(point):
            if point=="before_commit":
                raise RuntimeError("injected late failure")
        with self.assertRaisesRegex(RuntimeError,"injected late"):
            publish(self.c,ENGINE,2,1,failure_hook=fail_late)
        self.assert_version(1,10000)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM publication_versions").fetchone()[0],1)
        self.assertEqual(publish(self.c,ENGINE,2,1),2)
        self.assert_version(2,9000)

    def test_process_crash_before_commit(self):
        self.clean()
        self.change(9000)
        capture_candidate(self.c,ENGINE,2)
        self.close()
        worker = """
import os,sys
from pipeline_inspector.publication import connect,publish
c=connect(sys.argv[1],sys.argv[2])
def crash(point):
    if point=='after_live_delete': os._exit(73)
publish(c,sys.argv[2],2,1,failure_hook=crash)
"""
        result=subprocess.run([sys.executable,"-c",worker,str(self.path),ENGINE],cwd=ROOT,
                              capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,73,result.stdout+result.stderr)
        self.reopen()
        self.assert_version(1,10000)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM publication_versions").fetchone()[0],1)
        self.assertEqual(publish(self.c,ENGINE,2,1),2)
        self.assert_version(2,9000)

    def test_reader_observes_coherent_old_then_new(self):
        self.clean()
        self.change(9000)
        capture_candidate(self.c,ENGINE,2)
        reader=connect(self.path,ENGINE)
        try:
            reader.execute("BEGIN TRANSACTION")
            self.assertEqual((head(reader),self.live(reader)),(1,[(100,10000,10000,0)]))
            def observe(point):
                if point=="after_live_delete":
                    self.assertEqual((head(reader),self.live(reader)),(1,[(100,10000,10000,0)]))
            publish(self.c,ENGINE,2,1,failure_hook=observe)
            self.assertEqual((head(reader),self.live(reader)),(1,[(100,10000,10000,0)]))
            reader.execute("COMMIT")
            self.assertEqual((head(reader),self.live(reader)),(2,[(100,9000,9000,0)]))
        finally:
            reader.close()

    def test_explicit_restore_creates_a_new_version(self):
        self.clean()
        self.change(9000)
        capture_candidate(self.c,ENGINE,2)
        publish(self.c,ENGINE,2,1)
        self.assertEqual(restore(self.c,ENGINE,1,2,"operator rollback"),3)
        self.assert_version(3,10000)
        self.assertEqual(self.c.execute("SELECT operation,restored_from_version FROM publication_versions WHERE version=3").fetchone(),
                         ("RESTORE",1))
        self.assertEqual(self.c.execute("SELECT gross_cents FROM version_order_metrics WHERE version=2").fetchone()[0],9000)
        with self.assertRaises(Stale): restore(self.c,ENGINE,1,2,"stale operator")
        with self.assertRaises(ValueError): restore(self.c,ENGINE,1,3,"")
        self.assert_version(3,10000)

    def test_candidate_metrics_tampering_detected(self):
        self.clean()
        self.change(9000)
        capture_candidate(self.c,ENGINE,2)
        self.c.execute("UPDATE candidate_order_metrics SET paid_cents=1 WHERE snapshot_seq=2")
        with self.assertRaises(PublicationError):
            publish(self.c,ENGINE,2,1)
        self.assert_version(1,10000)

    def test_restore_rejects_corrupted_history(self):
        self.clean()
        self.change(9000)
        capture_candidate(self.c,ENGINE,2)
        publish(self.c,ENGINE,2,1)
        self.c.execute("UPDATE version_order_metrics SET paid_cents=1 WHERE version=1")
        with self.assertRaises(PublicationError):
            restore(self.c,ENGINE,1,2,"integrity test")
        self.assert_version(2,9000)

    def test_no_controls_no_publication(self):
        self.assertEqual(capture_candidate(self.c,ENGINE,1),"BLOCKED")
        with self.assertRaises(Blocked): publish(self.c,ENGINE,1,0)
        self.assertEqual(head(self.c),0)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine",choices=("duckdb","sqlite"),default="duckdb")
    ENGINE=parser.parse_args().engine
    unittest.main(argv=[__file__],verbosity=2)
