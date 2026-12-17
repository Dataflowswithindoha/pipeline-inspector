# SQL Reliability Engineering — Milestone 1.6
## Performance optimization and benchmarking add-on

This is a standalone benchmark add-on for the Phase 1 project. It includes
reconstructed M1.1–1.3 schema/decision/reconciliation SQL, an independently
specified deterministic workload and two equivalent execution strategies.
Previous workspace source files were removed by automated maintenance; the
bundled SQL is a reconstruction of the earlier conversation's interfaces, not
a byte-for-byte recovered M1.5 archive. It does not replace your local project.
Benchmark your actual saved source using `--sql-dir` as shown below.

## Quick start

Extract the archive and open a terminal in the extracted directory.

```sh
python -m pip install -r requirements.txt
python test_benchmark.py
python benchmark.py --engine duckdb --orders 20 100 --fault-rates 0 0.25 --repetitions 3 --warmups 0 --plans --out duckdb_smoke
```

DuckDB 1.4.3 is the intended analytical engine; it was not available in the
creation environment. To reproduce the locally verified smoke benchmark using
only the Python standard library:

```sh
python test_benchmark.py --engine sqlite
python benchmark.py --engine sqlite --orders 20 100 --fault-rates 0 0.25 --retry-rate 0.1 --seed 20261217 --repetitions 3 --warmups 0 --plans --out sqlite_smoke
```

Output directories must be new; results are never overwritten.

### Use your actual Phase 1 project

Use the path containing the trusted original schema, validation and
reconciliation scripts (01_schema.sql, 04_record_validation.sql,
05_reconciliation.sql). The add-on executes them in a fresh in-memory DB and
tests their known M1.2/1.3 interfaces. If your local schema has changed, adapt
the benchmark fixture loader and independent expectations to that schema;
do not silently disable checks. The benchmark does not modify your SQL files.

```sh
python benchmark.py --engine duckdb --sql-dir ../phase1_sql_reliability/sql --orders 20 100 --fault-rates 0 0.25 --repetitions 3 --warmups 0 --plans --out actual_project_smoke
```

Pass only trusted SELECT/view definition scripts: SQL may contain arbitrary
statements. The temporary-table strategy expects ordinary CREATE VIEW
definitions in topological order and transforms them into CREATE TEMP TABLE AS.
It must not be used indiscriminately on mutable/live inputs or DDL with
external side effects. Every measurement starts from frozen input and a fresh
in-memory database in its own worker.

## Compared strategies

| Strategy | How it works |
|---|---|
| views | Original-style nested SQL views; dependent queries may re-evaluate upstream validation and joins. |
| materialized | Same SQL definitions, evaluated once as temporary tables in dependency order; reusable intermediate results. |

Both strategies perform the same row-level classification and per-order
reconciliation. They fetch four identical logical outputs: full record
decisions (including canonical IDs), individual rule findings, per-order
reconciliation and aggregate readiness. The materialized preparation builds
all the intermediate views as tables, including some not directly fetched.
Their build time is included. This is an intentional comparison of a
multi-output snapshot workload, not a claim about isolated single-query
performance. Additional temporary storage and rebuilds on changed input are
tradeoffs of materialization. Do not use stale tables as live publication gates.

## Workload and correctness

Each generated order has two items, two payments and one refund; one synthetic
customer is shared by up to ten orders. Amounts are integer cents. Seeded
selection chooses exactly round-half-up(n × requested_fault_rate) distinct
orders; four known corruption types are assigned round-robin:
1. Missing second payment (reconciliation fault, no phantom rejected record).
2. NULL price (row quarantined; incomplete gross remains visible).
3. Conflicting order payload (both order versions and dependent facts blocked).
4. Excessive refund (per-payment and cumulative violations).
Safe identical payment retries are added to a separate subset of clean orders;
retry rate is measured over clean orders. Zero corruption can still include
retries. Affected orders are not the same as corrupted raw rows.

Expected per-record dispositions, exact rule findings, per-order counts and
financial totals and final readiness are specified at generation time, without
querying either implementation. Both implementations must exactly match
these expectations and each other before their results count. The suite
covers clean, all-fault, mixed, retry, deterministic and falsified output cases.
This is not proof of general production fault detection beyond the defined
synthetic rules and earlier regression suite.

## Measurements and output

- generation_s: Python fixture creation (separate).
- load_s: schema + inserts + transaction commit (separate; row-by-row
  executable fixture loading, not optimized bulk ingest).
- prepare_s: SQL views creation or complete temporary table materialization.
- query_s: execute and fully fetch the four result sets.
- processing_s = prepare_s + query_s; throughput = raw records / processing_s.
- load_and_processing_s = load_s + processing_s.
- peak_rss_before_processing_mib / peak_rss_through_processing_mib: whole
  process high-water mark including Python generator, input loading and native
  DB allocations; **not** SQL allocation delta, and not available on all OSes.
- correctness oracle comparison, fingerprint hashing and EXPLAIN happen
  outside the processing timer. RSS is captured before hashing/plan collection.

Each pair uses the same seed, input and SQL fingerprint; execution order
alternates across repetitions. Fresh subprocesses distinguish worker memory
and avoid accumulating previous trials. The optional discarded warmups are
separate processes, not warm-cache repetitions. Keep comparisons at matching
data size, engine, thread count and output contract.

```text
local_smoke_results/
  metadata.json
  trials.csv
  summary.csv
  plans/
```

The EXPLAIN files show the final reconciliation read strategy; they do not
profile each temporary table's build operators. Use DuckDB EXPLAIN ANALYZE
outside timing runs for operator-level plans of the SELECT bodies of costly
materialization stages. Latency summary is median/min/max; do not infer robust
confidence intervals or p95 from three trials.

## Actual verified local results

| Orders | Raw records | Affected orders | Views median | Materialized median |
|---:|---:|---:|---:|---:|
| 20 | 124 | 0 | 1.4333 s | 0.00501 s |
| 20 | 123 | 5 | 1.6928 s | 0.00459 s |
| 100 | 620 | 0 | 5.4495 s | 0.01271 s |
| 100 | 617 | 25 | 4.7409 s | 0.01307 s |

24 measured trials (four cases × two strategies × three repetitions), all
passed independent correctness assertions and paired/repetition output hash
checks. Five dedicated benchmark tests passed on SQLite 3.55.0. On this small
smoke workload, repeated nested view expansion was much slower than computing
intermediates once. Inspect plans and raw trial evidence. The results are
from a shared execution environment, on small synthetic snapshots, with
Python 3.12.16 and single-threaded SQLite; other test activity overlapped.
They are not a production, DuckDB, or full M1.4/M1.5 end-to-end speed claim.
See the machine-readable trial log and metadata for exact timings.

## CI and release

The included .github/workflows/benchmark.yml assumes the add-on is at repo
root; if copied into a benchmark subdirectory, set working-directory and
artifact path accordingly, and keep the original CI workflow. It runs
correctness tests and a small benchmark on both engines, then retains trial
CSVs and plans. Do not make shared-runner absolute time thresholds required CI
checks. Hosted CI was not run here. Merge into your own repo only after review.

## Remaining sign-off work

1. Verify DuckDB on your own actual Phase 1 implementation.
2. Connect and test the local M1.4 incremental and M1.5 publication boundary.
3. Run larger reproducible benchmarks; record CPU/memory limits, version,
   threads, workload distributions and trial variation.
4. Add real ingestion/write, durable DLQ, publication, restart and replay timing
   separately (this benchmark measures snapshot validation/reconciliation only).
5. Verify prior regression tests, CI and real deployment/release approvals.
6. Review Phase 1 design and results independently before publishing portfolio
   claims. Use the verified SQL baseline when developing the PyArrow gate in
   Phase 2; do not claim 500,000 rows/sec or <15% overhead before measurement.
