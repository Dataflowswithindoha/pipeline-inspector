# Local verification — 0.1.0rc1

Tested 2026-12-17 on Python 3.12.16, SQLite 3.55.0 and DuckDB 1.4.3, using the downloaded GitHub main snapshot identified by its ZIP archive comment `40504ad4df3a3c3f89c79ecf0d0959fb369543a6`. All six original primary SQL files were compared byte-for-byte with that source and matched; only 07_ingestion_schema.sql was added.

## Regression outcomes

| Suite | SQLite | DuckDB |
|---|---:|---:|
| Original validation | 6/6 | 6/6 |
| Original reconciliation | 10/10 | 10/10 |
| Original publication | 12/12 | 12/12 |
| Original benchmark correctness | 5/5 | 5/5 |
| New managed ingestion / packaging / CLI | 19/19 | 19/19 |
| Total | **52/52** | **52/52** |

Additionally, the original deterministic 29-occurrence fixture's baseline assertions passed on both engines. The initial downloaded repository was run on SQLite before refactoring: all 33 existing tests passed. After refactoring, the test suites used the installed editable package; the wheel itself was then built, installed non-editably and the three-example CLI process executed from a directory outside the checkout against a fresh file for each engine.

Logs: [SQLite original](verification/existing_sqlite.txt), [DuckDB original](verification/existing_duckdb.txt), [SQLite new](verification/ingestion_sqlite.txt), [DuckDB new](verification/ingestion_duckdb.txt), [wheel build/install](verification/wheel.txt), [SQLite installed demo](verification/wheel_demo_sqlite.txt), [DuckDB installed demo](verification/wheel_demo_duckdb.txt).

## Installed-wheel demonstration

Both engines produced the following business outputs:

| Operation | Readiness / status | Active publication | Published gross |
|---|---|---:|---:|
| Apply + publish initial full snapshot | READY | 1 | 10,000 cents |
| Apply corrupted price (null) | BLOCKED, one quarantined occurrence | 1 | 10,000 cents |
| Replay corrected source batch | READY | 2 | 11,000 cents |
| Restore historical version 1 | Explicit restore | 3 | 10,000 cents |

An actual new wheel installation was used, not merely an import from the source tree.

## Primary SQL benchmark smoke

Each engine ran 8 orders, two fault-rate cases (0 and 50% affected orders), both views and materialized strategies, one measured repetition, no warmup. All eight measured trials matched their independent expected output and paired output fingerprints. Raw records were 50 (clean) and 49 (affected). View vs materialized processing times include preparation and fetching four result sets; they exclude source generation/loading.

| Engine | Affected orders | Views (s) | Materialized (s) |
|---|---:|---:|---:|
| SQLite | 0/8 | 3.1758 | 0.0101 |
| SQLite | 4/8 | 1.6937 | 0.0040 |
| DuckDB | 0/8 | 6.3714 | 0.1011 |
| DuckDB | 4/8 | 11.4573 | 0.1256 |

Results: [SQLite](../benchmarks/release_smoke_sqlite/summary.csv), [DuckDB](../benchmarks/release_smoke_duckdb/summary.csv). These are correctness-oriented smoke runs, not statistical performance claims; other local tests were running concurrently. The original nested views are **a known performance bottleneck**. The runtime still uses them; materialized optimization is not implemented in the managed runtime. Do not interpret these numbers as production throughput. Earlier separate M1.6 historical reference data is retained, clearly labeled.

## Not yet verified

- GitHub-hosted CI or a published release/tag for this archive.
- Representative source workloads, large-scale runtime optimization, deployment on actual source/warehouse systems.
- Multi-writer safety; this package intentionally requires a serialized source writer and an explicit operator/adapter.
- Source cutoff/authenticity, external connector, privacy controls, backups, and operational SLAs.
- Python versions other than the locally tested 3.12 runtime.

This is a locally verified single-writer release candidate, not production certification.
