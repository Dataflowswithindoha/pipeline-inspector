# Source batch contract

Each input is a JSON object, read once and validated before database writes. See the three examples. The source adapter is responsible for an independently computed, complete control snapshot at the same cutoff, trusted upstream occurrence IDs and version ordering. The engine cannot prove completeness or authenticity from a self-reported control file.

| Field | Requirement |
|---|---|
| batch_id | Nonblank string up to 128 characters; immutable identity |
| sequence | Positive integer, exactly previous sequence + 1 |
| expected_previous_sequence | Source sequence observed by caller; zero for first batch |
| mode | FULL for first batch; FULL or INCREMENTAL thereafter |
| upserts | Entity-to-array map; FULL must supply all five entity keys |
| deletes | Entity-to-array of positive ingest IDs; empty on FULL |
| controls | Complete independent per-order control rows, even on incremental input |
| replay_request_id | Optional correlation to one current quarantine correction request |

Entities: customers, orders, order_items, payments, refunds. Field names match SQL column names verbatim; each row must include every field. SQL schema and examples are authoritative. Integer IDs are signed 32-bit, ingest IDs positive; money is integer cents within ±10^12, quantity within ±10^6. Nullable business fields may pass physical validation as null so SQL can diagnose semantic errors. Required ingestion timestamp and non-null order timestamp strings use canonical UTC `YYYY-MM-DD HH:MM:SS`. Null order timestamps are semantic violations. No implicit numeric coercion; booleans, numeric strings, fractional cents, unknown fields and malformed timestamps are rejected. String values are limited to 4096 characters.

Each entity's ingest ID is an occurrence ID, not a business identifier. Distinct occurrence IDs with the same business payload are retained for SQL duplicate suppression. An upsert to an existing occurrence ID explicitly supersedes its previous payload; a delete removes it. The normalized journal keeps each applied envelope including superseded values, so historical input can be reconstructed externally. Conflicts between distinct occurrence IDs are not resolved by arbitrary latest-write selection.

All controls are replaced atomically with the raw changes. Absence of any controls blocks publication, and missing or unexpected order keys fail reconciliation. Expected item count is positive; other counts and amounts nonnegative. Controls must not be calculated from the potentially corrupt landing snapshot.

An envelope's normalized hash sorts record/control arrays by key and delete arrays numerically, and fills missing incremental entity arrays with empty arrays. Same ID + same normalized content acknowledges the original result without writes; reuse with different content or wrong next sequence fails. A retry of an older applied batch can return its historical result, but an old candidate cannot be promoted over a newer one.

FULL replaces the raw snapshot and controls. INCREMENTAL applies explicit occurrence upserts/deletes and replaces controls while retaining unmentioned raw records. No engine-side event-time watermark, upstream CDC log consumption, arbitrary out-of-order batch acceptance or implicit conflict resolution. A late source event may be included in the next monotonic sequence; its business/ingestion timestamps do not determine source sequence.

A replay request is an operator record linked to a quarantined occurrence. The next correction must explicitly upsert or delete that occurrence, link the request ID and provide fresh controls. A committed attempt is recorded even if still BLOCKED; it is not an assertion of successful resolution. A new request can be made against the new quarantine evidence. External correction delivery is outside the engine.

Shape/type failures do not get a row-level DLQ because the batch never safely entered the typed landing schema. Retain rejected source envelopes securely outside the engine if required. SQL semantic failures do enter quarantine.
