"""M1.7 managed-ingestion integration and failure-injection tests."""
import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pipeline_inspector import PipelineInspector, Config
from pipeline_inspector.database import connect, initialize, transaction, inputs, SQL_DIR
from pipeline_inspector.exceptions import Blocked, Stale, ContractError, InspectorError
from pipeline_inspector.ingestion import apply_batch
from pipeline_inspector.publication import head
from pipeline_inspector.cli import main

ENGINE="sqlite"
TS="2026-01-01 10:00:00"

def control(cents=10000):
    return dict(order_id=100,expected_item_count=1,expected_gross_cents=cents,
                expected_payment_count=1,expected_paid_cents=cents,
                expected_refund_count=0,expected_refunded_cents=0)

def full():
    return dict(batch_id="initial",sequence=1,expected_previous_sequence=0,mode="FULL",
        upserts={
          "customers":[dict(ingest_id=1,customer_id=10,customer_name="Synthetic",ingested_at=TS)],
          "orders":[dict(ingest_id=1,order_id=100,customer_id=10,order_status="PAID",currency="USD",ordered_at=TS,ingested_at=TS)],
          "order_items":[dict(ingest_id=1,line_id=501,order_id=100,quantity=1,unit_price_cents=10000,ingested_at=TS)],
          "payments":[dict(ingest_id=1,payment_id=701,order_id=100,amount_cents=10000,ingested_at=TS)],
          "refunds":[]},
        deletes={},controls=[control()])

def delta(seq,bid,price=10000,cents=10000,request=None):
    result=dict(batch_id=bid,sequence=seq,expected_previous_sequence=seq-1,mode="INCREMENTAL",
          upserts={"order_items":[dict(ingest_id=1,line_id=501,order_id=100,quantity=1,unit_price_cents=price,ingested_at=TS)]},
          deletes={},controls=[control(cents)])
    if request is not None:
        result["replay_request_id"]=request
    return result

class IngestionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/("data.duckdb" if ENGINE=="duckdb" else "data.sqlite")
        self.app=PipelineInspector(Config(self.path,ENGINE))
        self.app.init()

    def read(self,sql):
        conn=connect(self.path,ENGINE)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def clean(self):
        self.assertEqual(self.app.run(full(),0).published_version,1)

    def test_package_sql_mirror(self):
        repo=Path(__file__).resolve().parents[1]
        for p in (repo/"sql").glob("*.sql"):
            self.assertEqual(p.read_bytes(),(SQL_DIR/p.name).read_bytes(),p.name)
        self.assertEqual({p.name for p in (repo/"sql").glob("*.sql")},
                         {p.name for p in SQL_DIR.glob("*.sql")})

    def test_initial_run_and_duplicate_ack(self):
        self.clean()
        duplicate=self.app.run(full(),0)
        self.assertTrue(duplicate.batch.duplicate)
        self.assertEqual(duplicate.published_version,1)
        self.assertEqual(self.read("SELECT COUNT(*) FROM ingestion_batches"),[(1,)])
        self.assertEqual(self.read("SELECT COUNT(*) FROM publication_versions"),[(1,)])
        self.assertEqual(self.app.published()["metrics"][0]["gross_cents"],10000)

    def test_blocked_replay_repair_and_restore(self):
        self.clean()
        blocked=self.app.run(delta(2,"bad",None),1)
        self.assertEqual((blocked.batch.readiness,blocked.published_version),("BLOCKED",None))
        self.assertEqual(self.app.published()["active_version"],1)
        self.assertEqual(self.app.status()["summary"]["quarantined_records"],1)
        q=self.app.quarantine(2)
        self.assertEqual(len(q["records"]),1)
        self.assertNotIn("raw_payload_json",q["records"][0])
        self.assertEqual(q["findings"][0]["rule_code"],"INVALID_UNIT_PRICE")
        self.assertIn("raw_payload_json",self.app.quarantine(2,True)["records"][0])
        with self.assertRaises(Blocked):
            self.app.publish(2,1)
        self.app.request_replay("repair-1",2,"order_items",1,"operator","source fix")
        corrected=delta(3,"fixed",10000,request="repair-1")
        corrected["upserts"]["payments"]=[dict(ingest_id=1,payment_id=701,order_id=100,amount_cents=11000,ingested_at=TS)]
        corrected["upserts"]["order_items"][0]["unit_price_cents"]=11000
        corrected["controls"]=[control(11000)]
        self.assertEqual(self.app.run(corrected,1).published_version,2)
        self.assertEqual(self.app.published()["metrics"][0]["gross_cents"],11000)
        self.assertEqual(self.read("SELECT request_id,snapshot_seq FROM replay_attempts"),[("repair-1",3)])
        self.assertEqual(self.app.restore(1,2,"operator rollback"),3)
        self.assertEqual(self.app.published()["metrics"][0]["gross_cents"],10000)
        self.assertEqual(len(self.app.quarantine(2)["records"]),1)

    def test_batch_id_collision_and_sequence_cas(self):
        self.clean()
        changed=full()
        changed["upserts"]["customers"][0]["customer_name"]="Changed"
        with self.assertRaises(Stale):
            self.app.apply(changed)
        with self.assertRaises(Stale):
            self.app.apply(delta(3,"gap"))
        self.assertEqual(self.app.status()["latest_batch"]["snapshot_seq"],1)

    def test_schema_error_is_not_quarantine_or_commit(self):
        self.clean()
        for value in ("10000",True,10000.0):
            with self.subTest(value=value), self.assertRaises(ContractError):
                self.app.apply(delta(2,"wrong-type",value))
        self.assertEqual(self.read("SELECT COUNT(*) FROM ingestion_batches"),[(1,)])
        self.assertEqual(self.read("SELECT COUNT(*) FROM quarantine_records"),[(0,)])

    def test_invalid_timestamp_and_duplicate_ingest_key(self):
        batch=full()
        batch["upserts"]["orders"][0]["ordered_at"]="garbage"
        with self.assertRaises(ContractError):
            self.app.apply(batch)
        batch=full()
        batch["upserts"]["customers"]*=2
        with self.assertRaises(ContractError):
            self.app.apply(batch)
        self.assertIsNone(self.app.status()["latest_batch"])

    def test_missing_first_full_and_unknown_column(self):
        with self.assertRaises(ContractError):
            self.app.apply(delta(1,"wrong"))
        b=full()
        b["upserts"]["orders"][0]["new_field"]="drift"
        with self.assertRaises(ContractError):
            self.app.apply(b)
        self.assertEqual(self.read("SELECT COUNT(*) FROM raw_orders"),[(0,)])

    def test_unknown_delete_rolls_back_earlier_writes(self):
        self.clean()
        b=delta(2,"delete")
        b["upserts"]["customers"]=[dict(ingest_id=1,customer_id=10,customer_name="Changed",ingested_at=TS)]
        b["deletes"]={"refunds":[999]}
        with self.assertRaises(ContractError):
            self.app.apply(b)
        self.assertEqual(self.read("SELECT customer_name FROM raw_customers"),[("Synthetic",)])

    def test_control_omission_blocks(self):
        b=full()
        b["controls"]=[]
        self.assertEqual(self.app.apply(b).readiness,"BLOCKED")
        self.assertIn("NO_SOURCE_CONTROLS",self.app.status()["blocking_reasons"])

    def test_parent_delete_cascades(self):
        self.clean()
        b=delta(2,"delete-parent")
        b["deletes"]={"customers":[1]}
        self.assertEqual(self.app.apply(b).readiness,"BLOCKED")
        self.assertEqual(self.app.status()["summary"]["quarantined_records"],3)
        self.assertEqual(self.app.published()["active_version"],1)

    def test_exact_retry_ingestion_occurrence(self):
        b=full()
        duplicate=copy.deepcopy(b["upserts"]["payments"][0])
        duplicate["ingest_id"]=2
        b["upserts"]["payments"].append(duplicate)
        self.assertEqual(self.app.run(b,0).published_version,1)
        self.assertEqual(self.app.status()["summary"]["suppressed_records"],1)

    def test_replay_must_reference_current_quarantine_and_touch_key(self):
        self.clean()
        self.app.apply(delta(2,"bad",None))
        self.app.request_replay("r",2,"order_items",1,"operator","fix")
        d=delta(3,"unrelated",request="r")
        d["upserts"]={}
        with self.assertRaises(ContractError):
            self.app.apply(d)
        self.assertEqual(self.read("SELECT COUNT(*) FROM replay_attempts"),[(0,)])
        self.app.apply(delta(3,"next",None))
        with self.assertRaises(Stale):
            self.app.apply(delta(4,"old-request",10000,request="r"))

    def test_replay_attempt_can_still_be_blocked(self):
        self.clean()
        self.app.apply(delta(2,"bad",None))
        self.app.request_replay("r",2,"order_items",1,"operator","fix")
        self.assertEqual(self.app.apply(delta(3,"still-bad",0,request="r")).readiness,"BLOCKED")
        self.assertEqual(self.read("SELECT COUNT(*) FROM replay_attempts"),[(1,)])
        self.assertEqual(self.app.published()["active_version"],1)

    def test_rollback_after_capture_and_before_commit(self):
        self.clean()
        c=connect(self.path,ENGINE)
        try:
            for point in ("after_landing","before_commit"):
                def fail(p):
                    if p==point:
                        raise RuntimeError("injected")
                with self.assertRaises(RuntimeError):
                    apply_batch(c,ENGINE,delta(2,"fault",None),fail)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM ingestion_batches").fetchone()[0],1)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM publication_candidates").fetchone()[0],1)
                self.assertEqual(c.execute("SELECT unit_price_cents FROM raw_order_items").fetchone()[0],10000)
            self.assertEqual(apply_batch(c,ENGINE,delta(2,"fault",None)).readiness,"BLOCKED")
        finally:
            c.close()

    def test_process_crash_before_ingestion_commit(self):
        self.clean()
        payload=Path(self.tmp.name)/"batch.json"
        payload.write_text(json.dumps(delta(2,"crash",None)))
        worker="""
import json,os,sys
from pipeline_inspector.database import connect
from pipeline_inspector.ingestion import apply_batch
c=connect(sys.argv[1],sys.argv[2])
def crash(point):
    if point=='before_commit': os._exit(74)
with open(sys.argv[3]) as stream: apply_batch(c,sys.argv[2],json.load(stream),crash)
"""
        r=subprocess.run([sys.executable,"-c",worker,str(self.path),ENGINE,str(payload)],capture_output=True,text=True,timeout=120)
        self.assertEqual(r.returncode,74,r.stdout+r.stderr)
        self.assertEqual(self.app.status()["latest_batch"]["snapshot_seq"],1)
        self.assertEqual(self.app.published()["active_version"],1)
        self.assertEqual(self.app.apply(delta(2,"crash",None)).readiness,"BLOCKED")

    def test_external_mutation_is_detected(self):
        self.clean()
        c=connect(self.path,ENGINE)
        try:
            c.execute("UPDATE raw_order_items SET unit_price_cents=1")
        finally:
            c.close()
        with self.assertRaises(Stale):
            self.app.apply(delta(2,"next"))
        with self.assertRaises(Stale):
            self.app.publish(1,1)

    def test_no_overwrite_or_implicit_creation(self):
        with self.assertRaises(InspectorError):
            self.app.init()
        absent=self.path.with_name("missing.sqlite")
        with self.assertRaises(InspectorError):
            PipelineInspector(Config(absent,ENGINE)).status()
        self.assertFalse(absent.exists())

    def test_full_replacement_and_late_payment(self):
        b=full()
        b["upserts"]["payments"]=[]
        self.assertEqual(self.app.apply(b).readiness,"BLOCKED")
        d=delta(2,"late")
        d["upserts"]={"payments":full()["upserts"]["payments"]}
        self.assertEqual(self.app.run(d,0).published_version,1)
        f=full()
        f.update(batch_id="replacement",sequence=3,expected_previous_sequence=2)
        self.assertEqual(self.app.run(f,1).published_version,2)

    def test_cli_exit_codes(self):
        payload=Path(self.tmp.name)/"batch.json"
        payload.write_text(json.dumps(full()))
        def cli(*args):
            return subprocess.run([sys.executable,"-m","pipeline_inspector","--database",str(self.path),"--engine",ENGINE,*args],capture_output=True,text=True,timeout=120)
        self.assertEqual(cli("run",str(payload),"--expected-version","0").returncode,0)
        payload.write_text(json.dumps(delta(2,"bad",None)))
        blocked=cli("apply",str(payload))
        self.assertEqual(blocked.returncode,2,blocked.stderr)
        self.assertEqual(json.loads(blocked.stdout)["readiness"],"BLOCKED")
        self.assertEqual(cli("publish","2","--expected-version","1").returncode,2)
        self.assertEqual(cli("publish","1","--expected-version","1").returncode,3)
        payload.write_text('{"batch_id":"a","batch_id":"b"}')
        self.assertEqual(cli("apply",str(payload)).returncode,1)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",choices=["sqlite","duckdb"],default="sqlite")
    ENGINE=p.parse_args().engine
    unittest.main(argv=[__file__],verbosity=2)
