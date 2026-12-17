# Phase 1 — Milestone 1.4: Incremental processing and recovery

**Status:** new implementation requirements and starter package. M1.3 source
reconciliation reference is included; M1.4 recovery code is not implemented.
Do not overwrite your own M1.3 implementation with the reference without
reviewing the differences.

## 1. Problem statement and technical value

A correct single-batch pipeline can still duplicate records during retries,
lose progress after a crash, miss an older business event delivered late,
or overwrite newer state with stale data. Make the batch lifecycle durable
and design incremental processing whose business result equals a full
recomputation for the same complete input.

## 2. Proposed scope and decisions

- DuckDB is the primary engine and SQLite the portable test fallback. Persist
  test databases to disk, close and reopen connections, and test state recovery
  with actual new processes where feasible.
- Keep the existing typed USD e-commerce domain. Handle inserts and versioned
  updates; deletes/tombstones are deferred unless explicitly implemented.
- Each source has an immutable event identity and a monotonically assigned
  delivery sequence independent of the business event timestamp. A version is
  separately assigned per business key by the source. A stable event ID alone
  is not a source version. If either source guarantee is missing, block or
  reconcile against an explicit source manifest instead of inferring it.
- An event arriving after the prior sequence may have an earlier event
  timestamp. Do not rely solely on MAX(event_time) to fetch new data.
- One coherent source-control snapshot per batch defines as-of order totals
  and coverage. A stale control snapshot must not be compared with a new
  staging snapshot without an explicit matching cutoff.
- This is single-writer processing within one local database. No claim of
  exactly-once delivery across external systems, no external acknowledgment
  transaction and no real production publication.

## 3. Functional requirements

| ID | Required behavior | Evidence |
|---|---|---|
| INC-01 | Durable batch manifest, event history, ingestion-attempt log, checkpoint and staged-state tables. | Batch ID, source, cursor range, expected event count, payload identity, status and timestamps are queryable. Original payload history is append-only for committed events. |
| INC-02 | Validate batch identity and integrity. | Same batch ID and same canonical payload/manifest are safe replay; same ID with changed content is rejected. Missing expected events or untrusted sequence gaps block advancement. |
| INC-03 | Maintain per-source durable ingestion checkpoints. | Move checkpoint only once the source delivery range is durably accounted for; reset/rollback/backfill requires an explicit policy. A quarantined event still has an accounted ingestion result; ingestion checkpoint is not publication readiness. |
| INC-04 | Preserve source-event identity across batches. | Same source and event ID plus identical immutable payload is a retry, even in a different batch. Changed payload at the same event ID is an integrity violation, not an update. |
| INC-05 | Choose state by valid source version. | Newer versions supersede old ones, older arrivals don't revert state, conflicting payloads at the same version block relevant key, and a latest invalid version quarantines/blocks key rather than silently falling back to an older valid value. |
| INC-06 | Resolve affected order keys. | Changed order, item, payment, refund or customer triggers reconciliation of relevant orders. On changed parent references include both old and new order keys; customer changes can affect several orders. Include newly missing/unexpected keys and changed controls. |
| INC-07 | Update incremental staging and reconciliation in one database transaction with checkpoint progression. | A crash before commit leaves prior committed data/checkpoint intact; crash after commit and before acknowledgment permits a safe replay. |
| INC-08 | Preserve audit distinctions. | Record delivery attempts, canonical event identities, current business state and quarantine findings at their separate grains. Historical superseded versions are not erroneous duplicates. |
| INC-09 | Compare incremental output with an independent full-recomputation reference. | Same complete history and controls produce identical current-state tables, order reconciliations and readiness. Recompute from immutable event history, not the incremental outputs. |
| INC-10 | Retain all M1.3 safety rules. | Unexpected/missing keys, quarantine and count/amount errors still block readiness. No writes to published_order_metrics. |
| INC-11 | Support bounded repair/backfill. | Explicit authorized cursor range or event identity, idempotent replay through the same validation path, no silent checkpoint rewind. Late repair that changes state triggers reconciliation. |
| INC-12 | Fail safely for unsupported input. | NULL/invalid identity, invalid version/sequence, version conflicts, incomplete manifests and missing control coverage are diagnosed, never silently dropped. |

An integrity violation on an existing event ID should durably block its source
or batch and be recorded as an incident. Do not overwrite the original event
history or acknowledge the conflicting delivery as ordinary progress. If
transactional ingestion fails entirely, log the failure separately from the
rolled-back transaction; do not represent that failure log as a committed batch.

## 4. Proposed schema and grains

Design and justify the actual DDL rather than copying this mechanically.

| Table/view | Grain and key |
|---|---|
| batch_manifest | one per (source, batch_id), canonical input digest, start/end delivery sequence, expected count, source control snapshot and status |
| ingestion_attempt | one per delivery attempt; attempt ID links to batch; distinguish successful replay and failed attempt |
| source_event_history | one immutable row per (source, event_id); includes entity, business key, source version, event time, arrival sequence, payload and original batch |
| source_checkpoint | one per source/stream; last fully accounted contiguous delivery position |
| current_entity_state | one per (entity, stable business key), selected source event version and current accepted/blocked status |
| current_rule_findings | one per failing rule and current state key; link historical records |
| affected_orders | one per (batch execution, order_id) |
| incremental_order_reconciliation | one per order key at an explicitly tracked snapshot |
| recovery_run_log | one per recovery attempt including result, last committed checkpoint and reason |

Use PKs, uniqueness, CHECKs and database transactions where appropriate.
For source-specific event cursors store a stable sequence or a composite cursor
with a total ordering. A sequence gap is detectable only if source contract
defines contiguous sequences or supplies expected event identities. Do not
claim completeness from a max cursor alone.

### Distinguish four clocks/identifiers
- **ingest_id:** unique occurrence inside our landing layer.
- **event_id:** immutable source event; cross-batch idempotency key.
- **source_version:** business-record ordering for legitimate updates.
- **delivery_sequence vs. event_time:** checkpoint ordering vs. when something
  happened in the business domain.

## 5. Batch transaction contract

1. Validate the source, manifest, declared range and expected count.
2. Check whether the batch/event identity was previously processed.
3. Begin transaction; insert new immutable events and classify duplicate delivery attempts.
4. Update or block current business state using version policy.
5. Resolve dependency-affected orders and recompute their staging/reconciliation.
6. Persist durable decision/readiness metadata, mark batch committed, advance the checkpoint only across fully accounted input.
7. Commit. An acknowledgment outside the database is not automatically atomic.

When interrupted between steps 3 and 6, roll back. On retry, do not skip the
failed range. If interrupted after commit, detect committed identity and replay
safely. Separate ingestion progress from publish eligibility (a committed batch
can be BLOCKED for publication).

## 6. Controlled sequential test scenario

Use an isolated new fixture to avoid unrelated corruption in the M1.3 fixture.

Source order 1010 is independently expected to have one item at 10000 cents,
one payment of 10000 cents, no refund; controls cover the same snapshot.

| Delivery | Event | Expected accepted paid cents | Expected readiness |
|---|---|---:|---|
| B1 | Customer/order/one item, payment missing | 0 | BLOCKED |
| B2 | Payment arrives with business time older than B1 but higher delivery sequence | 10000 | READY |
| B2 retry | Identical batch identity/payload | 10000 | READY |
| B3 | Identical payment event retransmitted with different delivery ID | 10000 | READY |
| B4 | Attempt legitimate payment update with version 2 and updated authoritative controls (e.g. 9000 cents); inject crash before commit | 10000 (prior committed state) | Prior committed readiness unchanged; failed attempt recorded |
| B4 retry | Same update completes | 9000 | READY for updated controls |
| B5 | Older payment version delivered after version 2 | 9000 | READY; stale event cannot revert current state |
| B6 | Conflicting payload for same version (different event ID) | No trusted current payment for that key | BLOCKED |
| B7 | Explicit trustworthy version 3 repairs conflict; independent controls match | Per updated controls | READY if all current findings resolved |

In B1/B2 and B4/B5 the control snapshots are intentionally chosen to match
the stated business expectations; report them explicitly. The scenario tests
state evolution, not recognized revenue or state-transition semantics.
For the earlier fixture, repairing only order 1005's missing 2000-cent payment
does not resolve all corruption and must not make the batch READY.

## 7. Required automated tests

| ID | Test | Acceptance criteria |
|---|---|---|
| IT01 | First batch | Persist manifest, current state, reconciliation and checkpoint |
| IT02 | Identical full batch retry | No duplicate committed event, same business result, attempt recorded |
| IT03 | Same ID, altered batch payload | Reject without mutating committed snapshot/checkpoint |
| IT04 | Same event replay across batches | Exactly one canonical event, unchanged business amount |
| IT05 | Same event ID with altered payload | Integrity block, original event preserved, no false progress |
| IT06 | Late event with older event timestamp | Consumed by delivery cursor, accurate reconciliation |
| IT07 | Newer valid source version | Updated state and matching source-control snapshot |
| IT08 | Older version arrives afterward | No regression of current state |
| IT09 | Conflicting same-version payload | Affected key blocked, dependent state not silently trusted |
| IT10 | Latest invalid version | No silent use of old valid amount; preserve historical payload |
| IT11 | Failure after event insert but before checkpoint commit | Rollback and persist prior checkpoint; safe retry |
| IT12 | Failure after commit but before acknowledgment | Reopen database and replay without duplicate writes |
| IT13 | Missing event range, duplicate sequence, stale controls | Fail or explicitly block as documented; never skip gap |
| IT14 | Changed child/parent link and customer dependency | Old and new order keys are recomputed |
| IT15 | Explicit backfill of a delivered range | Idempotent, no unauthorized cursor rewind |
| IT16 | Incremental vs full recomputation | Exact equality of current state and per-order results across batches |
| IT17 | Empty/incomplete batch | Explicit status, no false readiness |
| IT18 | Prior tests and publication safety | All prior tests remain green; no production writes |

Require durable-file integration tests, not solely in-memory tests. A controlled
exception before commit is useful; also test abrupt process termination before
and after commit with a temporary database and deterministic synchronization.
Document what has actually been exercised; don't claim crash tolerance from
an ordinary successful rerun.

## 8. Additional CI / DevOps requirements

- Extend the supplied workflow with test_incremental.py on both DuckDB and
  SQLite; don't add it as an active step until that test file exists.
- Use temporary file-backed databases per test. No production paths, permissions,
  secrets, cloud services or shared state.
- Ensure failed SQL, rollback assertions or recovery tests propagate a nonzero
  process exit code. Keep prior record-validation and reconciliation jobs.
- Document engine versions and exact commands with logs; optionally retain
  non-sensitive test artifacts. Run a known failing case on a feature branch.
- Enable required checks on main only with repository owner access and approval.
  The supplied CI file is configuration only; no hosted CI run is claimed.
- Production deployment, container publisher and release workflows remain M1.5+.

## 9. Structured learning and implementation sequence

1. **Checkpoint basics:** Contrast ORDER BY event_time with ORDER BY source
   delivery_sequence. Explain why late payments may be lost by a time-only
   watermark. Write a deterministic cursor query.
2. **Cross-batch identity:** GROUP BY immutable event keys; identify exact
   retry versus conflicting payload. Explain why business IDs alone are unsafe.
3. **Version ranking:** Use ROW_NUMBER or DENSE_RANK with trustworthy source
   version, not ingest time. Treat ambiguity explicitly.
4. **Transactions:** BEGIN/COMMIT/ROLLBACK on a file-backed database. Predict
   which state is visible after a failed transaction and restart.
5. **Affected-key reconciliation:** Use UNION, anti-joins and parent lookups for
   old/new relationships. Derive a small impacted set and compare with full scan.
6. **Test recovery:** Run normal ingestion, retry, failure-before-commit,
   failure-after-commit and stale/backfill cases. Add CI.
7. **Interview review:** Explain why exactly-once claims require upstream
   assumptions; what a persisted checkpoint does/doesn't mean; version vs.
   arrival ordering; source snapshot alignment; and atomic update boundaries.

## 10. Deliverables and definition of done

Proposed files: sql/06_incremental_schema.sql, sql/07_incremental_processing.sql,
incremental_runner.py (or a small transactional driver), test_incremental.py,
updated .github/workflows/ci.yml, README recovery procedure and test results.

- [ ] Document source identity, version, sequence and backfill contract.
- [ ] Durable schema and transaction boundaries implemented.
- [ ] Replay and stale/new/conflicting versions classified deterministically.
- [ ] Checkpoint cannot advance past unaccounted deliveries.
- [ ] Incremental reconciliation equals a full reference recomputation.
- [ ] 18 scenarios above covered by independent expectations.
- [ ] Prior validation/reconciliation tests pass; local DuckDB verified.
- [ ] File-backed restart and failure tests run; real hosted CI status recorded.
- [ ] No production publication or external exactly-once claim.
- [ ] Learner can explain, execute and diagnose the recovery process.

## Next: M1.5 — physical quarantine and transactional publication

Retain the last known good published snapshot, preserve quarantined payloads
and reasons in a durable DLQ, implement controlled replay/recovery, and publish
only from a reconciled snapshot with a matching control/version identity.
Add atomic publish rollback, fail-closed circuit breaker and concurrent-reader
tests. The M1.4 ingestion checkpoint is separate from the published version.
