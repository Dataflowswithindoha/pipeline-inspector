# SQL Reliability Engineering — M1.4 starter (M1.3 reference)
A small, deterministic reference workload for silent data failure detection in
e-commerce order-to-cash pipelines. This is a starter and not a production gate.

## Run
Python 3.10+; use a fresh terminal inside the extracted project:
```sh
python -m pip install -r requirements.txt
python run.py
python test_validation.py
python test_reconciliation.py
```
Dependency-free fallback for exploring the portable starter SQL:
```sh
python run.py --engine sqlite
python test_validation.py --engine sqlite
python test_reconciliation.py --engine sqlite
```
The runner always uses a new in-memory database. It creates the tables, loads
the fixture, builds diagnostic views, checks independently written expected
results, then prints findings and discrepancies. DuckDB is the intended
analytical engine; the SQLite fallback was tested in the creation environment.
DuckDB execution remains unverified because its package download timed out.

## Project layout
- sql/01_schema.sql: raw landing tables, source control totals, empty published table.
- sql/02_fixture.sql: 29 raw records across five tables; 6 expected order controls.
- sql/03_baseline.sql: initial fault diagnostics and per-order reconciliation.
- sql/04_record_validation.sql: snapshot row-level validation, decisions and accepted staging views.
- run.py: deterministic runner and smoke assertions.
- test_validation.py: six independent fixture and edge-case test scenarios.
- requirements.txt: pinned DuckDB dependency.

## Data contract / initial assumptions
- One raw row per ingestion occurrence; ingest_id is unique within each table.
  The business identifiers may repeat or be invalid in raw data.
- Customer grain: customer_id; order grain: order_id; item grain: line_id;
  payment grain: payment_id; refund grain: refund_id.
- An order can have multiple items and payments. A payment can have multiple
  refunds. The business domain is simplified: USD only, no tax, shipping fees,
  discounts, chargebacks, FX conversion or partial capture state transitions.
- Prices and amounts in integer cents, not floats. Gross order value is
  sum(quantity * unit_price_cents). Paid and refunded amounts are distinct
  measures, not revenue recognition. A NULL input makes the corresponding
  amount unknown; an absent child collection contributes zero, with cardinality
  separately checked against the controls.
- Event IDs alone do not prove exact duplicates; compare the business payload.
  Conflicting orders have no trustworthy source version in this fixture.
- The raw schema admits typed semantic failures, not arbitrary unparseable JSON.
  Raw type coercion and schema version handling are deferred.
- The fixture's source control totals are independently specified clean totals.
  In a real system these must come from a trustworthy independently reconciled
  source, not the same corrupted landing tables.

## Fault catalogue
| Record | Injected condition | Expected observation |
|---|---|---|
| Order 1001 | Exact repeated order | Repeated order ID, totals can still match |
| Order 1002 | Conflicting customer on same order | Repeated order ID; amount unknown |
| Line 503 | Missing price | Gross unknown instead of zero |
| Line 507 | Negative quantity and orphan order | Two findings for one record |
| Payment 704 | Repeated payment | Order 1003 paid +$30 |
| Order 1005 | Missing payment | Paid -$20 |
| Payment 707 | Orphan order | Orphan finding |
| Refund 902 | Refund exceeds payment | Order 1004 refunded +$40 |
| Refund 903 | Missing payment parent | Orphan finding |
| Order 1006 | Uncorrupted control | MATCH |

The first two SQL views are diagnostic previews, not a complete fault classifier:
they do not distinguish exact duplicate rows from conflicting payloads, detect
all possible rules, test every unexpected business key, quarantine records, or
publish data. They can report multiple findings per entity. Reconciliation
starts from known source controls; unexpected orders must later be checked with
anti-joins or full outer reconciliation. The refund diagnostic is per-record,
not cumulative across all refunds. The published table is intentionally empty.

## Review before moving to Milestone 1.2
1. Why does the raw table enforce ingest_id uniqueness but not order_id?
2. Why is a NULL price different from a zero price?
3. Order 1001 has 2 item rows and 2 payment rows. What goes wrong if you join
   items and payments directly before aggregating? What happens if you also
   join the duplicated raw order rows?
4. Why does order 1001 fail reconciliation even when all financial totals match?
5. How can you distinguish identical payload retries from conflicting duplicates?

## Milestone 1.2 — Row-level classification

All 29 raw fixture records are accounted for, with 19 accepted, 2 suppressed,
and 8 quarantined. The 8 quarantined records have 11 rule findings. A finding
is a rule violation, not a record count.

### Policy
- Payload fields are compared individually, excluding ingestion metadata.
  We use DENSE_RANK to count distinct variants per business ID, ROW_NUMBER to
  choose the first identical occurrence, and FIRST_VALUE to identify it.
  The tie-breaker is ingested_at followed by ingest_id. This is snapshot
  determinism, not evidence of persistent cross-batch idempotency.
- A conflicting business ID without a reliable source version is ambiguous:
  quarantine all its occurrences instead of assuming the newest is correct.
- Invalid copies are quarantined even when their payload is identical.
- Local rules cover positive identifiers, nonblank customer names, allowed
  order statuses (PAID/PENDING/CANCELLED), USD, presence of order timestamps,
  positive quantity, nonnegative price, and positive payments/refunds.
- Children must reference eligible parent records; distinguish not found from
  not accepted. Customer conflicts can block orders, items, payments and
  refunds downstream.
- Cumulative refunds are evaluated after counting each locally eligible
  refund payload once. If the total exceeds an eligible payment, all its
  refund occurrences are quarantined; no arbitrary partial refund selection.
- A decision is keyed by (entity, ingest_id). Rule reasons live in a separate
  one-to-many view. A suppressed record links to the accepted canonical row.
  Quarantined rows retain their original raw record; no deletes or publishing.

### Tests
Run the dedicated suite to verify the original fixture, timestamp ties and
reverse insertion order, invalid duplicate retries, parent failure cascade,
cumulative refunds (including retransmissions), NULL/zero boundary cases,
and empty input. Tests assert exact expected states/findings and accountability.

### Boundaries
The results are snapshot SQL views, not an immutable audit log or physical DLQ.
Rules are for the simplified typed fixture only. No lifecycle/state-transition
verification, numeric overflow limits, cutoff/freshness policies, schema
drift, real source completeness, or performance comparison are implemented.
A matched or accepted row is not authorization to publish; missing payment
1005 illustrates a batch-level completeness fault with no malformed payment row.
Do not assume filtering quarantined rows restores true revenue. The actual
source totals still require reconciliation. SQLite is tested; DuckDB remains
unverified and is the intended analytical engine. SQLite's permissive types
mean this fallback does not establish strict DuckDB type enforcement. Input
timestamps use consistent ISO format in the fallback.

Next (M1.3): reconcile accepted staging records against independent source
controls, account for absent and unexpected keys, quantify residual
discrepancies, and produce an explicit publish-readiness report.


## Included M1.3 reference / M1.4 handoff

This separate starter does not incorporate your local M1.3 changes.
- sql/05_reconciliation.sql: accepted-stage reconciliation, per-order flags,
  source-controlled and unexpected aggregates, and diagnostics for readiness.
- test_reconciliation.py: 10 tests covering the original fixture, clean and
  empty paths, missing/unexpected keys, count mismatch, offsetting discrepancies,
  join fan-out, safe retry, orphan, determinism and no publishing.
- .github/workflows/ci.yml: proposed read-only GitHub Actions matrix for both engines.
  No hosted run or branch protection has been configured or verified.
- milestone_1_3_requirements_and_ci.md: original specification.
- milestone_1_4_requirements.md: incremental processing/recovery specification,
  sequential scenario, 18 independent test requirements, CI extension and review.

Known fixture: three orders match, one missing, two mismatched, none unexpected;
net collected delta = -9000 cents; readiness BLOCKED. Both existing and added
test suites pass on SQLite; DuckDB is not installed in this environment and
execution on it is unverified. SQL is a correctness reference, not optimized
for large input. Matching aggregate metrics alone do not prove child identity
or business completeness absent trustworthy controls. M1.4 code is not yet
implemented; the requirements describe the next milestone.

## Milestone 1.5 publication reference (new)

Run `python test_publication.py --engine sqlite` to exercise the file-backed
reference; omit the engine flag for intended DuckDB. See
`milestone_1_5_requirements.md` for the complete scope and learning sequence.

- `sql/06_publication_schema.sql`: sealed candidates, DLQ, replay request queue,
  history and head.
- `publication.py`: capture, fail-closed publish, explicit restore and request
  replay methods, with transaction boundaries.
- `test_publication.py`: file-backed database tests, abrupt process crash,
  concurrent-reader checks, stale input/head, replay request and restoration.
- Updated CI includes these tests; no hosted run has been performed.

This is a snapshot publication reference built on M1.3, not an implementation
of M1.4. The user's local incremental driver is not included. The 1.4-to-1.5
snapshot interface and actual corrected-event replay still require integration.
The reference treats the single database as trusted and single-writer, uses
strict zero-quarantine readiness, and computes a full-input digest in memory;
benchmark overhead later. No production deployment or security hardening.
