# Pipeline Inspector

**A SQL-first data reliability framework for detecting silent data failures,
reconciling business metrics, and controlling analytical data publication.**

Pipeline Inspector explores a common production data engineering problem: a
pipeline can execute successfully while its output is incomplete, duplicated,
or semantically incorrect. It uses an e-commerce order-to-cash workload to
demonstrate how unreliable data can be identified and prevented from replacing
the last known good analytical snapshot.

> **Project status:** Engineering preview. Snapshot validation, reconciliation,
> quarantine and transactional publication are implemented as reference
> components. SQLite reference tests and small benchmark trials are verified;
> DuckDB execution, hosted CI, and integration with a durable incremental
> ingestion driver require verification.

## What it does

| Failure mode | Reliability mechanism |
|---|---|
| Identical retries | Deterministic duplicate suppression with canonical record IDs |
| Conflicting business records | Quarantine ambiguous payloads and affected dependencies |
| Invalid prices, payments or refunds | Semantic rules and record-level findings |
| Missing transactions | Independent source-to-target count and amount reconciliation |
| Incomplete or invalid batches | Fail-closed publication readiness |
| Interrupted publication | Atomic transactions and retention of the last good version |
| Repeated SQL evaluation | Correctness-preserving comparison of views and materialized tables |

## Architecture

```mermaid
flowchart TD
  A[Raw data snapshot] --> B[Semantic validation and duplicate classification]
  B --> C[Accepted staging records]
  B --> D[Quarantine and rule findings]
  C --> E[Source-to-target reconciliation]
  F[Independent source controls] --> E
  D --> G[Publication readiness gate]
  E --> G
  G -->|READY| H[Atomic versioned publication]
  G -->|BLOCKED| I[Preserve last known good snapshot]
  D --> J[Auditable replay request]
```

The publication reference captures a coherent input snapshot, checks its
identity at publication time, persists rejected records and reasons, and
updates history, the current projection, and the active version in one
database transaction. Actual corrected-event replay from a source-aware
incremental driver remains an integration requirement.

## Reproducible demonstration

The synthetic order-to-cash fixture includes conflicting orders, missing
prices, duplicated payments, missing payments, excessive refunds and orphan
records.

| Record accounting | Count |
|---|---:|
| Raw records | 29 |
| Accepted | 19 |
| Suppressed retries | 2 |
| Quarantined | 8 |
| Unaccounted | 0 |

Even after filtering invalid data, the accepted staging snapshot does not
match its independent controls:

| Business measure | Expected | Accepted | Difference |
|---|---:|---:|---:|
| Gross order value | $310 | $235 | −$75 |
| Paid | $310 | $215 | −$95 |
| Refunded | $15 | $10 | −$5 |
| Net cash collected | $295 | $205 | −$90 |

**Result: BLOCKED.** Removing corrupt rows does not establish business
completeness. Net cash collected (paid less refunds) is not recognized
revenue. Values above are from the deterministic synthetic fixture, not a
customer dataset or real financial loss.

## Quick start

Requirements: Python 3.12 recommended. DuckDB is the intended analytical
engine; use the SQLite fallback to reproduce the reference verification without
installing third-party packages.

```bash
git clone https://github.com/Dataflowswithindoha/pipeline-inspector-v01.git
cd pipeline-inspector-v01
python run.py --engine sqlite
python test_validation.py --engine sqlite
python test_reconciliation.py --engine sqlite
python test_publication.py --engine sqlite
python test_benchmark.py --engine sqlite
```

For the intended DuckDB engine, install the pinned dependency and run the same
commands with `--engine duckdb`:

```bash
python -m pip install -r requirements.txt
python run.py --engine duckdb
```

See [publication.py](publication.py) and
[test_publication.py](test_publication.py) for the file-backed publication,
rollback, restore, stale-snapshot and reader-consistency examples.

## Performance engineering

The benchmark compares nested SQL views with materialized intermediate
tables on a fixed synthetic snapshot. Both strategies must return exactly
the same record decisions, findings, reconciliation and readiness results
as an independently generated oracle.

| Orders | Raw rows | Affected orders | Views median | Materialized median |
|---:|---:|---:|---:|---:|
| 20 | 124 | 0 | 1.433 s | 0.0050 s |
| 20 | 123 | 5 | 1.693 s | 0.0046 s |
| 100 | 620 | 0 | 5.450 s | 0.0127 s |
| 100 | 617 | 25 | 4.741 s | 0.0131 s |

These are **small SQLite 3.55.0 smoke benchmarks**, three measured repetitions
per case and strategy, based on the bundled reference SQL. Timings include
view/table preparation and fetching four result sets; generation and input
loading are reported separately. They do not establish DuckDB, production-scale
or end-to-end pipeline performance.

[Benchmark summary](local_smoke_results/summary.csv) ·
[Raw trials](local_smoke_results/trials.csv) ·
[Run metadata](local_smoke_results/metadata.json) ·
[Execution plans](local_smoke_results/plans/)

Try the benchmark on the repository's primary SQL scripts (adapt the fixture
if the schema has changed):

```bash
python benchmark.py --engine sqlite --sql-dir sql --orders 20 100 --fault-rates 0 0.25 --repetitions 3 --warmups 0 --plans --out project_smoke
```

Omit `--sql-dir sql` to benchmark the bundled reconstructed reference in
`reference_sql/`. Use a new output directory for each run.

## Verification and repository map

Previous reference verification: **28 validation/reconciliation/publication
tests passed** and **5 benchmark tests passed** on SQLite; **24 measured
benchmark trials** matched their independent expected outputs. These are
historical reference results, not a claim that the current main branch or
hosted CI has been rerun.

[Reference verification log](verification_results.txt) ·
[Benchmark test log](test_results.txt) ·
[GitHub Actions](https://github.com/Dataflowswithindoha/pipeline-inspector-v01/actions)

| Path | Purpose |
|---|---|
| [sql/](sql/) | Relational schema, fixtures, validation and reconciliation |
| [publication.py](publication.py) | Transactional publication and quarantine reference |
| [run.py](run.py) | Deterministic fixture runner |
| [benchmark.py](benchmark.py) | Fault-injection and SQL comparison harness |
| [reference_sql/](reference_sql/) | Self-contained benchmark reference |
| [local_smoke_results/](local_smoke_results/) | Measured benchmark artifacts |
| [.github/workflows/](.github/workflows/) | Test and benchmark workflow definitions |

## Roadmap and limitations

- Verify the complete project on DuckDB and its hosted CI matrix.
- Integrate a version-aware incremental ingestion driver and durable
  replay execution with the publication gate.
- Expand workload sizes and add end-to-end ingest, DLQ, recovery and
  publication benchmarks.
- Develop a configurable Python/PyArrow contract gate and compare against
  the SQL correctness reference.
- Evaluate integration patterns for existing ingestion and transformation tools.

This is a single-writer reference implementation using synthetic data, not a
production service. Real deployments require source authenticity and cutoff
guarantees, access controls, privacy and retention policies, concurrency
validation, and operational recovery procedures.

---

Maintained by **Indoha Clovis** · Data engineering and pipeline reliability.

