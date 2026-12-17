# SQL Reliability Engineering
## Milestone 1.3 — Source-to-target reconciliation and continuous integration

**Status:** Implementation specification (not completed code)  
**Prerequisite:** Milestones 1.1 and 1.2, including the original synthetic fixture and record-level classification tests.  
**Primary engine:** DuckDB (pinned in requirements.txt). SQLite is the portable fallback; successful SQLite tests alone do not establish DuckDB compatibility.

## 1. Engineering objective

Demonstrate whether the accepted staging data accurately represents the independent source controls after invalid and duplicated records have been isolated. A row that passes validation is not necessarily part of a complete, trustworthy batch.

The system must expose both missing and unexpected orders, detect discrepancies in record counts and monetary values, and explain why a batch is or is not eligible for publication. It must not publish data yet.

## 2. Required inputs and assumptions

Reuse the existing accepted staging views:
- accepted_orders, accepted_customers, accepted_order_items, accepted_payments, accepted_refunds;
- source_order_control, with independently specified expected counts and amounts per order;
- record_decisions, record_rule_findings and record_accountability.

All amounts are integer cents in USD. Gross order value is quantity × unit price;
net cash collected is paid minus refunded amounts. These are not equivalent to
recognized revenue. There are no fees, taxes, FX conversions or discount models
in the fixture. Insufficient or missing source controls must not be inferred from
the accepted data itself.

## 3. Functional requirements

| ID | Requirement | Acceptance condition |
|---|---|---|
| REC-01 | Aggregate each child table separately at order grain. | Orders with multiple items, payments and refunds do not suffer join fan-out. |
| REC-02 | Map accepted refunds to orders through accepted payments. | Each refund contributes once to its correct order. |
| REC-03 | Reconcile the complete key universe. | One output row per distinct order ID present in the source controls or accepted orders; missing and unexpected orders are both visible. |
| REC-04 | Reconcile child counts and monetary amounts. | Expected, accepted and signed delta (accepted minus expected) are reported for items, gross, payments, paid, refunds and refunded. |
| REC-05 | Preserve absent-control semantics. | An unexpected order has no expected amount or delta; do not invent a zero expectation. A missing order has zero accepted rows and amounts, not a zero expected amount. |
| REC-06 | Track multiple discrepancy reasons. | A mismatch produces explicit reason codes such as MISSING_ORDER, UNEXPECTED_ORDER, ITEM_COUNT_MISMATCH, GROSS_AMOUNT_MISMATCH, PAYMENT_COUNT_MISMATCH, PAID_AMOUNT_MISMATCH, REFUND_COUNT_MISMATCH or REFUNDED_AMOUNT_MISMATCH. Do not collapse independent failures into a single count. |
| REC-07 | Compare aggregate business totals. | Report independently sourced and accepted gross, paid, refunded and derived net collected; distinguish signed net discrepancies from per-order absolute discrepancies, so offsetting order errors cannot hide. |
| REC-08 | Produce a diagnostic readiness decision. | READY only when nonempty authoritative controls cover the key universe, all order comparisons match, every raw record has exactly one disposition, and no quarantined records exist. Otherwise BLOCKED with reasons. Safe duplicate suppression alone must not block. |
| REC-09 | Preserve the raw audit trail. | No raw rows deleted or rewritten; distinguish row-level findings from order-level discrepancies. |
| REC-10 | Protect publication. | published_order_metrics remains unchanged. This milestone emits a readiness report, not a transactional publisher. |

For cross-engine portability, a union of source and accepted order keys plus LEFT JOINs is a viable alternative to FULL OUTER JOIN. Keep the SQL implementation separate from the Python test runner.

An empty workload is not automatically READY: without an explicit complete-empty source manifest, return BLOCKED/NO_SOURCE_CONTROLS. A valid-but-unexpected order with zero amounts still blocks because its key is unexpected. Quarantined orphan data blocks even if every controlled order's totals match. A known-good clean fixture should return READY.

## 4. Required output interfaces

### order_reconciliation
Grain: one row per order ID in the union of source and accepted orders.
- order_id, source_present, accepted_present;
- expected_item_count, accepted_item_count, item_count_delta;
- expected_gross_cents, accepted_gross_cents, gross_delta_cents;
- expected_payment_count, accepted_payment_count, payment_count_delta;
- expected_paid_cents, accepted_paid_cents, paid_delta_cents;
- expected_refund_count, accepted_refund_count, refund_count_delta;
- expected_refunded_cents, accepted_refunded_cents, refunded_delta_cents;
- expected_net_collected_cents, accepted_net_collected_cents, net_collected_delta_cents;
- status: MATCH, MISSING_ORDER, UNEXPECTED_ORDER or MISMATCH.

### reconciliation_findings
Grain: one row per order ID and discrepancy reason. Multiple findings are allowed.

### reconciliation_summary
One row with order status counts, comparable source and accepted totals,
net differences, absolute discrepancies on source-controlled orders, unexpected
order amounts reported separately, raw/accepted/suppressed/quarantined counts
and an overall READY/BLOCKED state.

Define aggregate comparison scope explicitly: accepted totals across all
accepted orders versus source-controlled totals; include unexpected amounts
separately and do not use a matching aggregate as evidence all orders matched.

### readiness_reasons
One row per blocking reason. No writes to production in M1.3.

## 5. Expected results for the existing synthetic fixture

Expected outcomes were independently specified from the clean controls and
checked against the existing accepted staging views. Amounts below are dollars
for readability; assertions must use integer cents.

| Order ID | Expected gross | Accepted gross | Expected paid | Accepted paid | Expected refund | Accepted refund | Status |
|---|---:|---:|---:|---:|---:|---:|---|
| 1001 | 120 | 120 | 120 | 120 | 10 | 10 | MATCH |
| 1002 | 75 | 0 | 75 | 0 | 0 | 0 | MISSING_ORDER |
| 1003 | 30 | 30 | 30 | 30 | 0 | 0 | MATCH |
| 1004 | 40 | 40 | 40 | 40 | 5 | 0 | MISMATCH |
| 1005 | 20 | 20 | 20 | 0 | 0 | 0 | MISMATCH |
| 1006 | 25 | 25 | 25 | 25 | 0 | 0 | MATCH |

| Measure | Expected | Accepted | Signed delta |
|---|---:|---:|---:|
| Orders | 6 | 5 | -1 |
| Items | 7 | 6 | -1 |
| Payments | 7 | 5 | -2 |
| Refund records | 2 | 1 | -1 |
| Gross (cents) | 31000 | 23500 | -7500 |
| Paid (cents) | 31000 | 21500 | -9500 |
| Refunded (cents) | 1500 | 1000 | -500 |
| Net collected (cents) | 29500 | 20500 | -9000 |

Three matched orders, one missing, two mismatched and zero unexpected.
Raw record accounting remains 29 = 19 accepted + 2 suppressed + 8 quarantined.
Overall readiness = BLOCKED. The original raw baseline findings must continue
to pass unchanged.

## 6. Regression and edge-case test requirements

Write independent expectations; don't calculate the expected results from
the same implementation under test.

| Test ID | Scenario | Required outcome |
|---|---|---|
| T01 | Original corrupted fixture | Exact row and aggregate outcomes above; BLOCKED |
| T02 | Fully reconciled clean fixture | Correct totals and READY; no findings |
| T03 | Same amounts, different payment or item counts | Count discrepancy detected |
| T04 | Missing source-controlled order | Visible as MISSING_ORDER |
| T05 | Unexpected accepted order | Visible as UNEXPECTED_ORDER even if zero gross; expected values and deltas NULL |
| T06 | Two orders have equally opposite amount differences | Total delta may be zero, but both order-level mismatches block readiness |
| T07 | Two order items and two payments with multiple refunds | No multiplication of sums or counts |
| T08 | Safe identical retry added | Same accepted business result; suppressed count increases |
| T09 | Orphan record quarantined, known orders fully matched | BLOCKED despite matching totals |
| T10 | No source controls or empty raw input | No false READY; explicit missing-control reason |
| T11 | Repeated test execution in fresh databases | Identical outputs; all prior milestone tests still pass |
| T12 | Published data check | No production publication or mutation |

Run tests on DuckDB and the SQLite fallback, and label the engine used in output.

## 7. Added requirement — Continuous integration

**Scope:** Implement CI now. Actual deployment is deferred until a deployment
target and transactional publisher exist.

| ID | Requirement |
|---|---|
| CI-01 | Initialize or reuse the Git repository with a main branch and reviewable feature changes. Do not overwrite an existing remote or publish without authorization. |
| CI-02 | Add .github/workflows/ci.yml at repository root. Trigger on pushes to main and pull requests; optionally enable manual dispatch. |
| CI-03 | Use a documented Python version (proposed 3.12) and the existing pinned DuckDB dependency; install from requirements.txt. |
| CI-04 | Run the existing fixture runner, record-validation suite and new reconciliation suite on DuckDB. Also run the SQLite fallback as a separate job or matrix entry. |
| CI-05 | A failed assertion, dependency install or SQL execution must make the CI job fail; no swallowing errors. Configure required checks on protected main when repository settings permit. |
| CI-06 | Keep workflow permissions read-only (contents: read) and avoid deployment credentials or external private data. |
| CI-07 | Record local and hosted test status accurately; do not claim that GitHub Actions passed until an actual workflow run is observed. Retain readable logs. |
| CI-08 | Deliberately break a known expectation on a temporary feature branch to verify nonzero test failure, then restore it. Do not merge broken code. |

Suggested repository layout (assumes source bundle is extracted at repository root):

```
.github/workflows/ci.yml
sql/01_schema.sql
sql/02_fixture.sql
sql/03_baseline.sql
sql/04_record_validation.sql
sql/05_reconciliation.sql
run.py
test_validation.py
test_reconciliation.py
requirements.txt
README.md
.gitignore
```

Commands per engine (replace ENGINE with duckdb or sqlite):
```sh
python -m pip install -r requirements.txt  # DuckDB job
python run.py --engine ENGINE
python test_validation.py --engine ENGINE
python test_reconciliation.py --engine ENGINE
```
Use appropriate checkout/setup Python actions, pinned to reviewed versions.
If the repo contains the project as a subdirectory, set working-directory
accordingly. Branch protection is a repository setting in addition to the
workflow file. Hosted CI is not required to construct the local deliverable,
but it is required before claiming CI verification is complete.

## 8. Learning checkpoints

Follow our learning sequence rather than starting with the final query.
1. Aggregate items, payments and refunds individually. Explain why a direct
   multi-child join creates fan-out.
2. Identify missing orders with an anti-join (NOT EXISTS) and unexpected orders
   with the reverse anti-join.
3. Compare amounts and counts per order using CTEs and CASE; explain why NULL
   and zero represent different conditions.
4. Add grain-safe aggregate reporting and multiple reason codes. Demonstrate
   how +100 and -100 can cancel in a total while preserving both mismatches.
5. Define readiness rules, create tests and run both engines.
6. Implement CI and intentionally test the failure pathway.

Interview review: Explain the difference between validation and reconciliation,
why an accepted order can have no payment, why source controls must be
independent, and why matching counts/amounts cannot prove child identities match
without additional authoritative child IDs or row-level checks.

## 9. Definition of done / deliverables

- [ ] sql/05_reconciliation.sql implements all required interfaces.
- [ ] New test_reconciliation.py covers T01–T12 or equivalent separate assertions.
- [ ] Existing runner and tests continue to work without regression.
- [ ] Expected fixture result independently verified on DuckDB; SQLite checked.
- [ ] CI workflow included; actual hosted run status documented if available.
- [ ] No publishing side effects; all raw data still accounted for.
- [ ] README documents execution, assumptions, expected outcomes and limitations.
- [ ] Reproducible test logs retained with engine/version and commands.
- [ ] Learner can explain the queries and demonstrate a deliberately failing check.

Out of scope: statistical drift, full source child-identity matching, performance
targets, cross-batch idempotency, physical quarantine/replay, deployment and
production publishing.

---

## Next after 1.3 — Milestone 1.4 requirements: incremental processing and recovery

Start this section only after the 1.3 readiness and CI contract is in place.

| ID | Requirement | Expected evidence |
|---|---|---|
| INC-01 | Introduce stable batch IDs, batch manifests, and immutable raw ingestion records. | Retried delivery cannot create duplicate source events; original attempts remain auditable without mutating their business payload. |
| INC-02 | Define source event identity and source version separately from ingestion IDs and arrival timestamps. | Exact retries, genuine versioned updates, stale updates and unresolved conflicting payloads have explicit, different policies. |
| INC-03 | Track a durable ingestion checkpoint per source/table using a deterministic composite cursor (e.g. source sequence + event ID); define late-arrival and backfill policy explicitly. | Restart resumes safely; data with older event timestamps can still be consumed under the documented ingestion cursor. |
| INC-04 | Store batch processing/checkpoint transitions transactionally in the same database where feasible. | Failure before commit rolls back state; reprocessing after commit does not duplicate accepted results. |
| INC-05 | Determine affected order IDs including parents/children of changed records and reconcile affected orders; maintain a full recomputation reference. | Incremental result equals full recomputation for the same complete input. |
| INC-06 | Exercise late payment, same-batch retry, duplicate across batches, newer source version, stale version, out-of-order arrival, crash/restart, and backfill. | Expected results explicitly tested; no skipped or double-counted known events. |
| INC-07 | Extend CI with persistent database integration and failure injection tests. | Tests survive process/database reopen; baseline suites remain green. |

Decisions required before implementation: source sequence semantics and
tie-breaker, identity/version policy, batch completeness control, late-event
cutoff and repair/backfill behavior. Source controls must align with the
snapshot being reconciled. No production swap or release yet (Milestone 1.5).
A database transaction cannot by itself guarantee exactly-once processing across
external systems; document any external delivery/acknowledgment assumptions.

Proposed deliverables: incremental schema/migrations, batch loading/checkpoint
logic, affected-key reconciliation, restart/replay tests, CI extension and a
short operational recovery guide. These are a follow-on specification, not
claims of implemented behavior.
