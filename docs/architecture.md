# Architecture and milestone mapping

| Module | Responsibility |
|---|---|
| config.py | Explicit database and engine |
| database.py | Connection, installed SQL resources, schema checks, transaction, deterministic digest |
| validation.py | SQL decisions/accountability/findings interface |
| reconciliation.py | Source-to-target comparison and gate reasons |
| quarantine.py | Durable rejected occurrence payload and all reasons |
| publication.py | Candidate capture and transactional versioned publication |
| recovery.py | Restore known-good version and replay request queue |
| ingestion.py | Strict envelope, incremental/full changes, source sequence checkpoint, journal, correction attempt |
| models.py | Typed batch and run results |
| pipeline.py | File-backed public orchestration API |
| cli.py | Operator commands and stable outcomes |
| exceptions.py | Domain errors |
| demo.py | Original fixture runner |

Milestone 1.1–1.3 SQL preserved byte-for-byte from the downloaded repository. M1.4 source adapter had been a documented gap; this milestone implements an explicit sequence-aware source batch adapter rather than claiming connector/CDC support. M1.5 publication code was split into database, reconciliation, quarantine, publication and recovery responsibilities, preserving its transaction contracts. M1.6 benchmark stays independent with its historical reference SQL and evidence.

The candidate captures the full current logical snapshot, even when source updates are incremental. Thus incremental writes are not incremental SQL recomputation; every candidate is validated and reconciled against full controls. This is intentionally a correctness-first architecture with a known workload scaling limitation.

The current input digest binds the rows, controls and policy identifier. Candidate metric digest detects accidental row mutation. These are consistency checks, not cryptographic source authentication or a full tamper-evident log.
