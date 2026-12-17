# Milestone 1.7 — Productization and release readiness

## Technical objective

Transform the SQL capstone into an installable, testable local reliability engine without rewriting or losing the proven business rules. Integrate the previously missing source ingestion/replay execution path so a source batch, reconciliation result and publication version have explicit identities.

## Requirements and acceptance

| ID | Requirement | Local evidence |
|---|---|---|
| R1 | Importable src package; no third-party dependency for SQLite; optional DuckDB | Built wheel and installed CLI demo on both engines |
| R2 | Original schema/fixture/rules/reconciliation/publication SQL preserved | Six byte-identical files; original regression suites on both engines |
| R3 | Source envelope physical contract; no implicit numeric coercion | New contract tests, wrong type/unknown field/timestamp rejection |
| R4 | FULL/incremental occurrence changes; ordered source checkpoint and stable ID | Journal, late payment, key deletion, gaps, collision and exact retry tests |
| R5 | Apply data, evaluate, capture quarantine and commit journal atomically | Exception injection at two boundaries and process crash test on both engines |
| R6 | Independent controls required; no faulty promotion | Existing reconciliation and publication tests plus end-to-end blocked case |
| R7 | Explicit replay correction attempts, version restore and last-good output | Three-example walkthrough and replay tests |
| R8 | Consistent wheel resources and repository SQL | Mirror test; wheel demo outside checkout |
| R9 | CI build/install/test and benchmark smoke matrix | Workflows prepared, hosted execution pending |
| R10 | Reproducible performance evidence and limitations | 8 local smoke trials, both strategies against primary SQL; workload scaling pending |

## Development area

Python packaging, modular application architecture, schema/type boundaries, transaction management, source ordering, idempotency, crash recovery, CLI behavior, reproducible test evidence, CI/CD release discipline and operator runbooks.

## Review exercises

1. Explain the difference between the source sequence, candidate sequence and publication version.
2. Why is a BLOCKED batch still committed to the journal? Why must publication be separate?
3. Why does the original SQL compare keys and per-order amounts, not just global financial sums?
4. Distinguish retries of the same envelope from duplicate business payloads within different ingestion occurrences.
5. Explain why reconciliation controls must originate independently from the landing records.
6. Explain why a replay attempt is audit evidence rather than proof that a correction was valid.
7. Describe exactly what survives a process crash before ingestion commit versus after ingestion commit and before publication.

## Deliverable

Version 0.1.0rc1, source ZIP with packaged wheel, examples, regression tests, SQL mirror, operational and release documentation, CI workflows and verified smoke artifacts. GitHub prerelease and deployment-specific acceptance are separate steps.
