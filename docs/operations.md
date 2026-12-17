# Operations and failure recovery

## Deployment boundary

One process/writer owns mutations to a local database file; use an orchestrator or OS-level scheduling lock to serialize all commands that modify it. SQLite uses WAL and BEGIN IMMEDIATE; DuckDB is a tested optional local engine, not a multi-process server. Commands do not implement authentication or a distributed lock. Do not expose arbitrary SQL access to writers outside this package. SQLite readers may use the current projection within a read transaction; DuckDB concurrency is limited to its documented connection/process model. Do not assume multi-process concurrent access.

Use private storage and restrict filesystem access. Quarantine and the immutable journal contain raw payloads, potentially sensitive. The CLI omits quarantine payload by default. The journal is append-only by application convention, not tamper-proof against a DB administrator. No automatic PII redaction, retention/compaction or backup rotation. Define these before real source onboarding. Back up using engine-supported consistent backup/export mechanisms; do not copy a live SQLite file without its WAL or a verified consistent snapshot.

A database created by the pre-1.7 scripts is not automatically migrated. Initialize a fresh 0.1 database and load independently sourced data; archive old state, and verify old/current metrics before switching consumers.

## Runbook

1. Initialize a new file. Do not use init on an existing database.
2. Deliver FULL source snapshot with independent controls and sequence 1.
3. Apply the batch. Exit 2 means committed BLOCKED; inspect status and quarantine. Exit 1 means failure; inspect logs and use the same immutable source batch when retrying. Exit 3 means sequence or identity conflict: investigate, do not blindly increment identifiers.
4. If READY, publish the latest captured sequence with the expected active publication version. A stale head or input digest fails closed. Same active candidate retry is safe.
5. If BLOCKED, the existing published version remains usable (unless no prior version). Escalate to the source owner and collect independently corrected data. Optionally record a replay request; the correction batch must explicitly modify the quarantined occurrence.
6. Apply corrected source data as the next sequence, reevaluate, publish only when READY. A failed replay attempt remains audit evidence.
7. Restore only when specifically authorized with target known-good version, current expected head and reason. Restore creates a new publication version, does not change current landing/journal and does not clear BLOCKED candidates.

Failure after raw writes, candidate capture or journal write but before ingestion commit rolls back all three. Publication composes version history, current projection, and head in one separate transaction; failure leaves the prior version. If process dies between apply and publish, inspect the committed candidate and perform explicit promotion after verifying current state. If acknowledgment is lost after commit, retry the exact normalized batch, or retry promotion of the active candidate.

For production integration, collect batch ID, source sequence, readiness, quarantine count, reconciliation deltas, publication version, duration and exit code in your scheduler/monitor. Do not log raw payloads or credentials. Alert on BLOCKED/stale/error states and stale publication age. Keep the source cutoff, correction ownership, and independent controls auditable. Actual rate/latency limits must be measured on representative workloads.

## Policy/schema evolution

The SQL rules are part of the release contract; editing them requires regression tests and a policy version change, schema changes require an explicit migration plan. Source SQL under /sql is mirrored into package resources, checked by tests. No live automatic migration or policy upgrade is implemented. 
