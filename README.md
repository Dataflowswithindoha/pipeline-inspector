# Pipeline Inspector

**SQL-first data reliability for order-to-cash pipelines.**

Pipeline Inspector stops incomplete or inconsistent analytical snapshots from replacing the last known good version. It combines deterministic SQL validation, financial reconciliation, durable quarantine, incremental source ingestion, and transactional publication, with an installable Python API and CLI.

**Release status: v0.1.0-rc.1** — single-database, single-writer engineering release candidate. SQLite and optional DuckDB are supported test targets. See [verification](docs/verification.md) and [release gate](docs/release-checklist.md) for the measured results and remaining production prerequisites.

## Reliability controls

| Failure mode | Control |
|---|---|
| Repeated ingestion occurrence | Deterministic canonical record selection |
| Conflicting business keys, null prices, orphan relationships or excessive refunds | SQL semantic validation, per-occurrence reasons and quarantine |
| Missing orders or offsetting amount errors | Independent per-order count and financial reconciliation |
| Wrong batch ordering, conflicting retries or interrupted ingestion | Transactional source journal, sequence checks and immutable batch identity |
| Failed or stale candidate | Fail-closed readiness and last-known-good publication |
| Interrupted publication | Atomic version history, projection and active head |
| Corrected source data | Explicit replay request plus separately supplied, revalidated correction |

## Architecture

```mermaid
flowchart TD
    A[Source batch + independent controls] --> B[Physical contract and batch identity]
    B --> C[Atomic landing + candidate + journal]
    C --> D[SQL validation]
    D --> E[Accepted staging]
    D --> F[Persistent quarantine + rule evidence]
    E --> G[Per-order reconciliation]
    G --> H{READY?}
    F --> H
    H -->|No| I[Keep last good version]
    H -->|Yes + explicit promotion| J[Transactional publication]
    J --> K[Versioned metrics + current projection]
    F --> L[Replay request]
    L --> M[Corrected incremental source batch]
    M --> B
    K --> N[Explicit restore to historical version]
```

The initial release is a local database engine, not a hosted service. Controls are supplied independently from the source; the engine does not generate controls from the landing rows.

## Quick start

Python 3.12 is the verified runtime. Clone this repository or extract the release ZIP in a fresh directory.

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install .
pipeline-inspector --version
pipeline-inspector --help
```

SQLite has no additional runtime dependency. For DuckDB:

```bash
python -m pip install ".[duckdb]"
```

Use `--engine duckdb --database inspector.duckdb` before the command instead of the SQLite options below.

### Demonstrate a silent failure and controlled recovery

```bash
pipeline-inspector --database demo.sqlite init
pipeline-inspector --database demo.sqlite run examples/01_clean.json --expected-version 0
pipeline-inspector --database demo.sqlite apply examples/02_corrupt.json
# Expected exit 2: candidate 2 is BLOCKED and version 1 remains published.
pipeline-inspector --database demo.sqlite status
pipeline-inspector --database demo.sqlite quarantine 2
pipeline-inspector --database demo.sqlite published

pipeline-inspector --database demo.sqlite request-replay repair-1 2 order_items 1 --requested-by operator --reason "Correct source price"
pipeline-inspector --database demo.sqlite run examples/03_corrected.json --expected-version 1
pipeline-inspector --database demo.sqlite published
pipeline-inspector --database demo.sqlite restore 1 --expected-version 2 --reason "Demonstrate rollback"
```

Expected published gross: 10,000 cents in version 1; unchanged after blocked candidate 2; 11,000 cents in version 2 after an independently supplied correction; 10,000 cents in restore version 3. The examples are fictional, USD only.

`apply` never publishes. `run` applies then promotes a READY candidate with an explicit expected head; the two commits are deliberately separate so a publication failure does not discard the captured evidence. See [source contract](docs/source-contract.md) and [operations](docs/operations.md).

| Exit code | Meaning |
|---|---|
| 0 | Successful action or READY result |
| 1 | Contract, I/O or database error |
| 2 | BLOCKED (for apply/run the candidate is committed) |
| 3 | Stale identity, batch sequence or publication head |

Argument parsing errors may also exit 2 before any database change.

### Python API

```python
import json
from pathlib import Path
from pipeline_inspector import Config, PipelineInspector

inspector = PipelineInspector(Config(Path("api.sqlite")))
inspector.init()  # new path only
batch = json.loads(Path("examples/01_clean.json").read_text())
result = inspector.run(batch, expected_version=0)
print(result.published_version)
print(inspector.status())
```

## Preserved SQL capstone

The original 29-record synthetic fixture remains unchanged, as do its baseline, validation and reconciliation SQL. It contains 19 accepted records, 2 suppressed retries and 8 quarantined records. Net cash collected is $205 against $295 expected: a $90 shortfall in the candidate. Publication must remain BLOCKED. Net cash collected is not recognized revenue.

```bash
python run.py --engine sqlite
python -m tests.test_validation --engine sqlite
python -m tests.test_reconciliation --engine sqlite
python -m tests.test_publication --engine sqlite
python -m tests.test_benchmark --engine sqlite
python -m tests.test_ingestion --engine sqlite
```

Replace `sqlite` with `duckdb` after installing the optional engine. The legacy root entry points are retained.

## Benchmarking

The M1.6 harness compares nested views and materialized tables against an independently generated oracle. It is separate from the runtime package.

```bash
python -m benchmarks.benchmark --engine sqlite --sql-dir sql --orders 20 100 --fault-rates 0 0.25 --repetitions 2 --warmups 0 --out benchmark_results
```

Historical M1.6 results in [benchmarks/local_smoke_results](benchmarks/local_smoke_results) used the bundled reconstructed reference SQL, not necessarily the primary SQL. They remain small smoke benchmarks, not throughput evidence for production. The managed ingestion runtime still evaluates the original views; the benchmark materialized strategy is not silently substituted.

## Repository

```text
src/pipeline_inspector/   Installable application, CLI and packaged SQL
sql/                      Human-readable canonical SQL (mirror checked by tests)
tests/                    Original regression suites + managed-ingestion tests
benchmarks/               Correctness-first benchmarks and historical evidence
examples/                 Reproducible clean, corrupted and corrected batches
docs/                     Contract, operations, architecture, release gates
.github/workflows/        Wheel installation, test matrix and benchmark smoke CI
pyproject.toml            Package metadata and optional DuckDB dependency
```

## Scope and roadmap

This release enforces full independent controls for each source sequence, USD integer cents, source-defined occurrence IDs, a single writer, and explicit publication. Shape/type errors reject the entire envelope before mutation; semantically bad typed records are quarantined and block publication. No automatic upstream connector, Kafka offset integration, multi-writer service, PII policy, authentication, distributed warehouse transaction, or large-scale performance claim is included. Real deployment requires source-authenticity and cutoff agreements, access control, backups, retention and workload validation.

Phase 2 will compare a vectorized Apache Arrow contract gate to this SQL correctness reference.

Maintainer: **Indoha Clovis** • [GitHub repository](https://github.com/Dataflowswithindoha/pipeline-inspector)
