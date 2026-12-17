"""Reproducible correctness-first SQL snapshot benchmark (fresh DB per trial)."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
import re
import sqlite3
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
TS = "2026-01-01 10:00:00"
LATER = "2026-01-01 11:00:00"
ENTITIES = ("customers","orders","order_items","payments","refunds")
FAULTS = ("missing_payment","null_price","conflicting_order","over_refund")
SQL_FILES = ("01_schema.sql","04_record_validation.sql","05_reconciliation.sql")
STRATEGIES = ("views","materialized")
DECISION_SQL = ("SELECT entity,ingest_id,business_id,disposition,failed_rule_count,"
                "canonical_ingest_id FROM record_decisions ORDER BY entity,ingest_id")
FINDINGS_SQL = "SELECT entity,ingest_id,rule_code FROM record_rule_findings ORDER BY entity,ingest_id,rule_code"
RECON_SQL = ("SELECT order_id,source_present,accepted_present,expected_item_count,accepted_item_count,"
             "expected_gross_cents,accepted_gross_cents,expected_payment_count,accepted_payment_count,"
             "expected_paid_cents,accepted_paid_cents,expected_refund_count,accepted_refund_count,"
             "expected_refunded_cents,accepted_refunded_cents,net_collected_delta_cents,status "
             "FROM order_reconciliation ORDER BY order_id")
SUMMARY_FIELDS = ("expected_order_count","accepted_order_count","matched_orders","missing_orders",
                  "mismatched_orders","unexpected_orders","expected_items","accepted_items",
                  "expected_payments","accepted_payments","expected_refunds","accepted_refunds",
                  "expected_gross_cents","accepted_gross_cents","expected_paid_cents","accepted_paid_cents",
                  "expected_refunded_cents","accepted_refunded_cents","net_collected_delta_cents",
                  "raw_records","accepted_records","suppressed_records","quarantined_records",
                  "accountability_issue_count","readiness")
SUMMARY_SQL = "SELECT "+",".join(SUMMARY_FIELDS)+" FROM reconciliation_summary"


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),
        allow_nan=False,default=str).encode()).hexdigest()


def dataset(n, fault_rate, retry_rate, seed):
    """Construct raw rows and independently declared expected outcomes by fault type."""
    if n<1 or not (0<=fault_rate<=1 and 0<=retry_rate<=1):
        raise ValueError("positive orders and rates between zero and one required")
    rng=random.Random(seed)
    affected=rng.sample(range(1,n+1),int(n*fault_rate+0.5))
    faults={order:FAULTS[i%len(FAULTS)] for i,order in enumerate(affected)}
    clean=[o for o in range(1,n+1) if o not in faults]
    retries=set(rng.sample(clean,int(len(clean)*retry_rate+0.5)))
    tables={f"raw_{e}":[] for e in ENTITIES}
    tables["source_order_control"]=[]
    decisions=[]; findings=[]; recon=[]; counts=Counter(faults.values())

    def add(entity,business_id,payload,state="ACCEPTED",rules=(),canonical=None):
        key=f"raw_{entity}"
        ingest_id=len(tables[key])+1
        tables[key].append((ingest_id,business_id,*payload))
        if state=="ACCEPTED": canonical=ingest_id
        decisions.append((entity,ingest_id,business_id,state,len(rules),canonical))
        findings.extend((entity,ingest_id,rule) for rule in rules)
        return ingest_id

    for cid in range(1, (n+9)//10+1):
        add("customers",cid,(f"Synthetic customer {cid}",TS))
    for order in range(1,n+1):
        cid=(order-1)//10+1
        f=faults.get(order)
        price1=rng.randint(1000,5000); price2=rng.randint(1000,5000)
        gross=price1+price2; pay1=gross//2; pay2=gross-pay1
        refund=max(1,pay1//10)
        line1,line2=order*2-1,order*2
        p1,p2=order*2-1,order*2
        status="MATCH"; present=1; items=2; paid_count=2; refunds=1
        accepted_gross=gross; accepted_paid=gross; accepted_refund=refund
        tables["source_order_control"].append((order,2,gross,2,gross,1,refund))
        if f=="conflicting_order":
            add("orders",order,(cid,"PAID","USD",TS,TS),"QUARANTINED",("CONFLICTING_PAYLOAD",))
            add("orders",order,(cid,"PENDING","USD",TS,LATER),"QUARANTINED",("CONFLICTING_PAYLOAD",))
            add("order_items",line1,(order,1,price1,TS),"QUARANTINED",("ORDER_NOT_ACCEPTED",))
            add("order_items",line2,(order,1,price2,TS),"QUARANTINED",("ORDER_NOT_ACCEPTED",))
            add("payments",p1,(order,pay1,TS),"QUARANTINED",("ORDER_NOT_ACCEPTED",))
            add("payments",p2,(order,pay2,TS),"QUARANTINED",("ORDER_NOT_ACCEPTED",))
            add("refunds",order,(p1,refund,TS),"QUARANTINED",("PAYMENT_NOT_ACCEPTED",))
            present=items=paid_count=refunds=accepted_gross=accepted_paid=accepted_refund=0
            status="MISSING_ORDER"
        else:
            add("orders",order,(cid,"PAID","USD",TS,TS))
            add("order_items",line1,(order,1,price1,TS))
            if f=="null_price":
                add("order_items",line2,(order,1,None,TS),"QUARANTINED",("INVALID_UNIT_PRICE",))
                items=1; accepted_gross=price1; status="MISMATCH"
            else: add("order_items",line2,(order,1,price2,TS))
            canonical=add("payments",p1,(order,pay1,TS))
            if f=="missing_payment":
                paid_count=1; accepted_paid=pay1; status="MISMATCH"
            else: add("payments",p2,(order,pay2,TS))
            if order in retries:
                add("payments",p1,(order,pay1,LATER),"SUPPRESSED",canonical=canonical)
            if f=="over_refund":
                add("refunds",order,(p1,pay1+1,TS),"QUARANTINED",
                    ("REFUND_EXCEEDS_PAYMENT","CUMULATIVE_REFUNDS_EXCEED_PAYMENT"))
                refunds=0; accepted_refund=0; status="MISMATCH"
            else: add("refunds",order,(p1,refund,TS))
        recon.append((order,1,present,2,items,gross,accepted_gross,2,paid_count,gross,accepted_paid,
                      1,refunds,refund,accepted_refund,
                      (accepted_paid-accepted_refund)-(gross-refund),status))
    # Independent golden outcomes from the fixture-generation ledger.
    decisions.sort(); findings.sort(); recon.sort()
    states=Counter(r[3] for r in decisions); statuses=Counter(r[-1] for r in recon)
    summary=(n,sum(r[2] for r in recon),statuses["MATCH"],statuses["MISSING_ORDER"],
             statuses["MISMATCH"],0,sum(r[3] for r in recon),sum(r[4] for r in recon),
             sum(r[7] for r in recon),sum(r[8] for r in recon),
             sum(r[11] for r in recon),sum(r[12] for r in recon),
             sum(r[5] for r in recon),sum(r[6] for r in recon),
             sum(r[9] for r in recon),sum(r[10] for r in recon),
             sum(r[13] for r in recon),sum(r[14] for r in recon),
             sum(r[15] for r in recon),len(decisions),states["ACCEPTED"],states["SUPPRESSED"],
             states["QUARANTINED"],0,"BLOCKED" if faults else "READY")
    expected={"decisions":decisions,"findings":findings,"reconciliation":recon,"summary":[summary]}
    return tables,expected,dict(counts),len(retries)


def connect(engine,threads):
    if engine=="sqlite":
        return sqlite3.connect(":memory:",isolation_level=None),sqlite3.sqlite_version
    import duckdb
    conn=duckdb.connect(":memory:",config={"threads":str(threads)})
    return conn,duckdb.__version__


def script(conn,engine,text):
    (conn.executescript if engine=="sqlite" else conn.execute)(text)


def rss_mib():
    # Whole process high-water RSS; never interpret as SQL-only allocations.
    try:
        import resource
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss/(1024*1024 if sys.platform=="darwin" else 1024)
    except (ImportError,AttributeError):
        return None


def validate(actual,expected):
    for name,wanted in expected.items():
        got=actual[name]
        if got!=wanted:
            example=next(((i,x,y) for i,(x,y) in enumerate(zip(wanted,got)) if x!=y),None)
            raise AssertionError(f"{name}: expected {len(wanted)} rows, got {len(got)}; first mismatch {example}")


def run_case(engine,strategy,n,fault_rate,retry_rate,seed,threads,sql_dir,plan=False):
    if strategy not in STRATEGIES: raise ValueError("unknown strategy")
    texts={f:(Path(sql_dir)/f).read_text(encoding="utf-8") for f in SQL_FILES}
    sql_hash=fingerprint(texts)
    start=time.perf_counter()
    tables,expected,counts,retries=dataset(n,fault_rate,retry_rate,seed)
    generation_s=time.perf_counter()-start
    conn,engine_version=connect(engine,threads)
    try:
        start=time.perf_counter()
        script(conn,engine,texts["01_schema.sql"])
        conn.execute("BEGIN TRANSACTION")
        for t,rows in tables.items():
            if rows:
                conn.executemany(f"INSERT INTO {t} VALUES ({','.join('?' for _ in rows[0])})",rows)
        conn.execute("COMMIT")
        load_s=time.perf_counter()-start
        raw_count=sum(len(tables[f"raw_{e}"]) for e in ENTITIES)
        peak_before=rss_mib()
        start=time.perf_counter()
        for f in SQL_FILES[1:]:
            text=texts[f]
            if strategy=="materialized":
                text,changed=re.subn(r"(?im)^\s*CREATE\s+VIEW\s+", "CREATE TEMP TABLE ",text)
                if changed==0: raise ValueError(f"{f}: no CREATE VIEW statements to materialize")
            script(conn,engine,text)
        prepare_s=time.perf_counter()-start
        start=time.perf_counter()
        actual={"decisions":conn.execute(DECISION_SQL).fetchall(),
                "findings":conn.execute(FINDINGS_SQL).fetchall(),
                "reconciliation":conn.execute(RECON_SQL).fetchall(),
                "summary":conn.execute(SUMMARY_SQL).fetchall()}
        query_s=time.perf_counter()-start
        peak_after=rss_mib()
        validate(actual,expected)
        assert not conn.execute("SELECT COUNT(*) FROM published_order_metrics").fetchone()[0]
        processing_s=prepare_s+query_s
        meta={"engine":engine,"engine_version":engine_version,"strategy":strategy,
              "orders":n,"raw_records":raw_count,"requested_fault_rate":fault_rate,
              "affected_orders":sum(counts.values()),"actual_affected_rate":sum(counts.values())/n,
              "retry_orders":retries,"fault_counts":counts,"requested_retry_rate_clean_orders":retry_rate,
              "seed":seed,"threads":threads if engine=="duckdb" else 1,"sql_sha256":sql_hash,
              "input_sha256":fingerprint(tables),"output_sha256":fingerprint(actual),
              "generation_s":generation_s,"load_s":load_s,"prepare_s":prepare_s,"query_s":query_s,
              "processing_s":processing_s,"load_and_processing_s":load_s+processing_s,
              "raw_rows_per_processing_s":raw_count/processing_s,
              "peak_rss_before_processing_mib":peak_before,"peak_rss_through_processing_mib":peak_after,
              "quarantined_records":expected["summary"][0][22],
              "suppressed_records":expected["summary"][0][21],
              "readiness":expected["summary"][0][-1],"correctness":"PASS"}
        if plan:
            prefix="EXPLAIN QUERY PLAN " if engine=="sqlite" else "EXPLAIN "
            plan_rows=conn.execute(prefix+RECON_SQL).fetchall()
            meta["plan_text"]="\n".join(" | ".join(str(v) for v in row) for row in plan_rows)
        return meta
    finally: conn.close()


def write_csv(path,rows):
    if not rows: raise ValueError("empty CSV")
    with path.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        for row in rows:
            w.writerow({k:json.dumps(v,sort_keys=True) if isinstance(v,dict) else v for k,v in row.items()})


def paired_worker(args,strategy,n,rate,plan):
    cmd=[sys.executable,str(ROOT/"benchmark.py"),"--worker","--engine",args.engine,"--strategy",strategy,
         "--orders",str(n),"--fault-rates",str(rate),"--retry-rate",str(args.retry_rate),"--seed",str(args.seed),
         "--threads",str(args.threads),"--sql-dir",str(args.sql_dir)]
    if plan: cmd.append("--plans")
    p=subprocess.run(cmd,capture_output=True,text=True,timeout=args.timeout)
    if p.returncode:
        raise RuntimeError(f"worker failed: {p.stderr[-4000:]} {p.stdout[-1000:]}")
    return json.loads(p.stdout)


def orchestrate(args):
    # New output directory, never overwrite earlier benchmark evidence.
    out=Path(args.out)
    out.mkdir(parents=True,exist_ok=False)
    (out/"plans").mkdir()
    trials=[]; summaries=[]
    for n in args.orders:
        for rate in args.fault_rates:
            pair_key=(n,rate)
            for run in range(-args.warmups,args.repetitions):
                pair={}
                order=STRATEGIES if run%2==0 else tuple(reversed(STRATEGIES))
                for strategy in order:
                    capture=args.plans and run==0
                    row=paired_worker(args,strategy,n,rate,capture)
                    if capture:
                        (out/"plans"/f"orders_{n}_rate_{rate}_{strategy}.txt").write_text(
                            row.pop("plan_text"),encoding="utf-8")
                    pair[strategy]=row
                a,b=pair["views"],pair["materialized"]
                if (a["input_sha256"],a["output_sha256"],a["sql_sha256"])!=(b["input_sha256"],b["output_sha256"],b["sql_sha256"]):
                    raise AssertionError("strategies did not operate on identical inputs and produce identical outputs")
                if run>=0:
                    for strategy in STRATEGIES:
                        row=pair[strategy]; row["repetition"]=run+1; trials.append(row)
                    print(f"{n} orders fault={rate:g} rep={run+1}: views={a['processing_s']:.4f}s materialized={b['processing_s']:.4f}s PASS",flush=True)
            group=[r for r in trials if (r["orders"],r["requested_fault_rate"])==pair_key]
            av=[r for r in group if r["strategy"]=="views"]; bv=[r for r in group if r["strategy"]=="materialized"]
            for key in ("input_sha256","output_sha256","sql_sha256"):
                if len({r[key] for r in group})!=1:
                    raise AssertionError(f"nondeterministic {key} across repetitions")
            median_a=statistics.median(r["processing_s"] for r in av)
            median_b=statistics.median(r["processing_s"] for r in bv)
            summaries.append({"engine":args.engine,"orders":n,"requested_fault_rate":rate,
                "raw_records":av[0]["raw_records"],"repetitions":args.repetitions,
                "views_median_s":median_a,"views_min_s":min(r["processing_s"] for r in av),
                "views_max_s":max(r["processing_s"] for r in av),
                "materialized_median_s":median_b,"materialized_min_s":min(r["processing_s"] for r in bv),
                "materialized_max_s":max(r["processing_s"] for r in bv),
                "views_median_rows_per_s":statistics.median(r["raw_rows_per_processing_s"] for r in av),
                "materialized_median_rows_per_s":statistics.median(r["raw_rows_per_processing_s"] for r in bv),
                "views_over_materialized_median_ratio":median_a/median_b,"identical_correct_outputs":True})
    meta={"python":platform.python_version(),"platform":platform.platform(),"machine":platform.machine(),
          "cpu_logical_count":os.cpu_count(),"engine":args.engine,"engine_version":trials[0]["engine_version"],
          "threads":args.threads if args.engine=="duckdb" else 1,
          "seed":args.seed,"warmups_per_pair":args.warmups,"repetitions":args.repetitions,
          "orders":args.orders,"fault_rates":args.fault_rates,"retry_rate_clean_orders":args.retry_rate,
          "source_sql_label":"bundled reconstructed reference" if args.sql_dir.resolve()==(ROOT/"reference_sql").resolve() else "caller-provided trusted SQL",
          "timing_scope":"view/table construction plus fetching four result sets; correctness comparison and EXPLAIN excluded; load reported separately",
          "rss_scope":"whole worker process high-water before/through processing, includes generated fixtures and load",
          "sql_sha256":trials[0]["sql_sha256"],"completed":True}
    write_csv(out/"trials.csv",trials); write_csv(out/"summary.csv",summaries)
    (out/"metadata.json").write_text(json.dumps(meta,indent=2),encoding="utf-8")
    print(f"Saved {out} ({len(trials)} measured trials)",flush=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--engine",choices=("duckdb","sqlite"),default="duckdb")
    p.add_argument("--orders",nargs="+",type=int,default=[20,100])
    p.add_argument("--fault-rates",nargs="+",type=float,default=[0,0.25])
    p.add_argument("--retry-rate",type=float,default=0.1)
    p.add_argument("--seed",type=int,default=20261217)
    p.add_argument("--threads",type=int,default=1)
    p.add_argument("--repetitions",type=int,default=3)
    p.add_argument("--warmups",type=int,default=1)
    p.add_argument("--timeout",type=int,default=300)
    p.add_argument("--sql-dir",type=Path,default=ROOT/"reference_sql")
    p.add_argument("--out",default="benchmark_results")
    p.add_argument("--plans",action="store_true")
    p.add_argument("--worker",action="store_true",help=argparse.SUPPRESS)
    p.add_argument("--strategy",choices=STRATEGIES,default="views",help=argparse.SUPPRESS)
    a=p.parse_args()
    if any(n<1 for n in a.orders) or len(set(a.orders))!=len(a.orders) or any(not 0<=r<=1 for r in a.fault_rates) or len(set(a.fault_rates))!=len(a.fault_rates) or not 0<=a.retry_rate<=1 or a.repetitions<1 or a.warmups<0 or a.threads<1 or a.timeout<1:
        p.error("invalid or repeated workload parameters")
    if a.worker:
        print(json.dumps(run_case(a.engine,a.strategy,a.orders[0],a.fault_rates[0],a.retry_rate,
                                 a.seed,a.threads,a.sql_dir,a.plans),allow_nan=False))
    else: orchestrate(a)

if __name__=="__main__": main()
