# Milestone 1.6 — Performance engineering and reproducible benchmarking

## Objective
Establish a correctness-preserving SQL baseline against which Phase 2's
PyArrow engine can compete. Investigate why repeated evaluation of dependent
views may cost more than materializing intermediate results and what tradeoffs
arise from temporary storage and fixed-snapshot lineage.

## Requirements / acceptance criteria

| ID | Requirement | Evidence |
|---|---|---|
| PERF-01 | Equivalent workload | Same seeded input, same validation/reconciliation rules, same outputs and identical source fingerprint. |
| PERF-02 | Independent correctness oracle | Verify all dispositions, canonical IDs, findings, counts, totals and readiness. No timing result accepted when correctness differs. |
| PERF-03 | Explicit timing boundaries | Separate generation, load, preparation, full result fetch and combined times. |
| PERF-04 | Repeated trials | Alternate strategy order, use fresh worker/database, record exact seed/parameters, report median/min/max; run more repetitions for tail estimates. |
| PERF-05 | Fault injection | Clean plus mixed affected-order rates; distinguish missing events, quarantines and safe retries. |
| PERF-06 | Memory | Process RSS high-water with limitations; later add native allocation instrumentation, temporary/disk footprint and spills. |
| PERF-07 | Explain plans | Retain query plans per size/rate/strategy; inspect repeated scans, joins, sorts and window operators; profile CTAS stages separately when using DuckDB. |
| PERF-08 | Scalability | Start with local smoke, then expand gradually on the intended engine; do not exceed available memory. Stop on timeout/failure and record unsuccessful configurations separately. |
| PERF-09 | Operational measurement | Add independently timed ingest, persistent quarantine, publication, recovery and replay at M1.4/1.5 boundaries. |
| PERF-10 | CI | Benchmark correctness gate, machine-readable measured artifacts and reproducible commands; no noisy hard latency threshold in ordinary shared CI. |
| PERF-11 | Evidence | Report version, workload, hardware and limitations, raw and summary CSV, plans, correctness tests. |
| PERF-12 | Portfolio integrity | Do not generalize smoke results to production or describe unverified benchmarks as measured. Preserve all previous correctness and recovery tests. |

## Scaling matrix (proposed, not yet measured)
Use manageable geometric sizes in DuckDB: 100, 1,000, 10,000 and 100,000
orders. Larger sizes only after evaluating memory and runtime. Our generator
creates about 6.1 raw records/order, so order counts are not row counts.
At each size: 0%, 1%, 10%, 25% and 50% affected orders, deterministic seed and
retry rate, at least 5 measured repeats for median/dispersion; increase samples
for meaningful percentile estimates. Benchmark separate seeds as robustness
tests. A timeout is an experimental finding, not a speed measurement.

Example incremental local run:
```sh
python benchmark.py --engine duckdb --orders 100 1000 --fault-rates 0 0.1 --repetitions 5 --warmups 1 --threads 1 --timeout 300 --plans --out duckdb_medium
```
The default Python fixture generator and executemany loader are memory- and
time-intensive at large scale; bulk Parquet/Arrow loading and streaming
independent truth generation are needed before million-row campaigns. Keep
separate load and query boundaries consistent for every candidate. Do not
compare a staged SQL correctness workload to an unvalidated Arrow load and
claim equivalent performance.

## Learning structure and technical interview checkpoints

1. **Execution plans:** Inspect EXPLAIN of a simple GROUP BY before adding
   joins. Explain a scan, aggregate, sort and join. Inspect the repeated
   nested-view plan and materialized-read plan from the included evidence.
2. **Materialization:** Explain the distinction between a view and temporary
   table. Predict which approach pays a one-time computation cost and which
   can reevaluate logic. Explain why snapshot invalidation matters.
3. **Grain and query optimization:** Compare independent aggregate joins with
   a naive multi-child join. Never trade correctness for apparent speed.
4. **Instrumentation:** Design timer boundaries. Distinguish elapsed time,
   throughput, memory allocation and process peak RSS. Explain why
   `tracemalloc` does not see all native database allocations.
5. **Comparative experiments:** Run same seeded input at two sizes and two
   fault rates. Compare median and variation and identify confounding factors.
6. **Regression testing:** Intentionally remove a result row or change an
   expected amount. Verify the correctness oracle rejects the benchmark.
7. **Production review:** Explain impacts of frozen snapshot materialization,
   full data rebuild costs, transaction lifetime, source-control identity
   and isolation. Define when you would choose each approach.

## Phase 1 closing checklist
- [ ] Intended DuckDB engine independently verified on the complete project.
- [ ] M1.4 incremental state and M1.5 atomic publisher integrated and tested.
- [ ] Exact reference results maintained under each supported fault.
- [ ] Reproducible performance results on the intended engine and representative workload.
- [ ] Benchmarks include documented end-to-end integration overhead separately.
- [ ] CI verified with versioned artifacts; README and technical limitations complete.
- [ ] Learner can independently explain SQL, recovery, transaction and benchmark decisions.

## Handoff to Phase 2 — Python ETL and PyArrow
Reuse the same synthetic source workload, expected dispositions/findings,
source controls and readiness definition. Implement a vectorized pre-load
contract gate plus deterministic quarantine. Compare at equal data semantics
and equivalent output/IO boundaries to the optimized SQL reference and
row-wise Python validation. Treat throughput and memory targets as hypotheses.
The benchmarking add-on is not a substitute for the actual 1.4/1.5 integration.
