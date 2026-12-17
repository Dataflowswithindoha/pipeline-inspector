-- Milestone 1.3: source-control reconciliation, not a production publish.
-- Separate aggregation avoids multiplication of independent child records.
CREATE VIEW staged_order_totals AS
WITH i AS (
  SELECT order_id, COUNT(*) AS item_count, SUM(quantity * unit_price_cents) AS gross_cents
  FROM accepted_order_items GROUP BY order_id
), p AS (
  SELECT order_id, COUNT(*) AS payment_count, SUM(amount_cents) AS paid_cents
  FROM accepted_payments GROUP BY order_id
), r AS (
  SELECT p.order_id, COUNT(*) AS refund_count, SUM(r.amount_cents) AS refunded_cents
  FROM accepted_refunds r JOIN accepted_payments p ON r.payment_id = p.payment_id
  GROUP BY p.order_id
)
SELECT o.order_id, COALESCE(i.item_count,0) AS item_count, COALESCE(i.gross_cents,0) AS gross_cents,
       COALESCE(p.payment_count,0) AS payment_count, COALESCE(p.paid_cents,0) AS paid_cents,
       COALESCE(r.refund_count,0) AS refund_count, COALESCE(r.refunded_cents,0) AS refunded_cents
FROM accepted_orders o
LEFT JOIN i ON i.order_id=o.order_id
LEFT JOIN p ON p.order_id=o.order_id
LEFT JOIN r ON r.order_id=o.order_id;

CREATE VIEW order_reconciliation AS
WITH order_keys AS (
  SELECT order_id FROM source_order_control
  UNION SELECT order_id FROM accepted_orders
), compared AS (
  SELECT k.order_id,
    CASE WHEN s.order_id IS NOT NULL THEN 1 ELSE 0 END AS source_present,
    CASE WHEN t.order_id IS NOT NULL THEN 1 ELSE 0 END AS accepted_present,
    s.expected_item_count, COALESCE(t.item_count,0) AS accepted_item_count,
    s.expected_gross_cents, COALESCE(t.gross_cents,0) AS accepted_gross_cents,
    s.expected_payment_count, COALESCE(t.payment_count,0) AS accepted_payment_count,
    s.expected_paid_cents, COALESCE(t.paid_cents,0) AS accepted_paid_cents,
    s.expected_refund_count, COALESCE(t.refund_count,0) AS accepted_refund_count,
    s.expected_refunded_cents, COALESCE(t.refunded_cents,0) AS accepted_refunded_cents
  FROM order_keys k
  LEFT JOIN source_order_control s ON s.order_id=k.order_id
  LEFT JOIN staged_order_totals t ON t.order_id=k.order_id
)
SELECT *,
  accepted_item_count - expected_item_count AS item_count_delta,
  accepted_gross_cents - expected_gross_cents AS gross_delta_cents,
  accepted_payment_count - expected_payment_count AS payment_count_delta,
  accepted_paid_cents - expected_paid_cents AS paid_delta_cents,
  accepted_refund_count - expected_refund_count AS refund_count_delta,
  accepted_refunded_cents - expected_refunded_cents AS refunded_delta_cents,
  expected_paid_cents - expected_refunded_cents AS expected_net_collected_cents,
  accepted_paid_cents - accepted_refunded_cents AS accepted_net_collected_cents,
  (accepted_paid_cents - accepted_refunded_cents) -
    (expected_paid_cents - expected_refunded_cents) AS net_collected_delta_cents,
  CASE WHEN source_present=0 THEN 'UNEXPECTED_ORDER'
       WHEN accepted_present=0 THEN 'MISSING_ORDER'
       WHEN accepted_item_count<>expected_item_count
         OR accepted_gross_cents<>expected_gross_cents
         OR accepted_payment_count<>expected_payment_count
         OR accepted_paid_cents<>expected_paid_cents
         OR accepted_refund_count<>expected_refund_count
         OR accepted_refunded_cents<>expected_refunded_cents THEN 'MISMATCH'
       ELSE 'MATCH' END AS status
FROM compared;

CREATE VIEW reconciliation_findings AS
WITH codes(rule_code) AS (VALUES ('MISSING_ORDER'),('UNEXPECTED_ORDER'),
  ('ITEM_COUNT_MISMATCH'),('GROSS_AMOUNT_MISMATCH'),('PAYMENT_COUNT_MISMATCH'),
  ('PAID_AMOUNT_MISMATCH'),('REFUND_COUNT_MISMATCH'),('REFUNDED_AMOUNT_MISMATCH'))
SELECT o.order_id, c.rule_code
FROM order_reconciliation o CROSS JOIN codes c
WHERE CASE c.rule_code
  WHEN 'MISSING_ORDER' THEN o.status='MISSING_ORDER'
  WHEN 'UNEXPECTED_ORDER' THEN o.status='UNEXPECTED_ORDER'
  WHEN 'ITEM_COUNT_MISMATCH' THEN o.item_count_delta<>0
  WHEN 'GROSS_AMOUNT_MISMATCH' THEN o.gross_delta_cents<>0
  WHEN 'PAYMENT_COUNT_MISMATCH' THEN o.payment_count_delta<>0
  WHEN 'PAID_AMOUNT_MISMATCH' THEN o.paid_delta_cents<>0
  WHEN 'REFUND_COUNT_MISMATCH' THEN o.refund_count_delta<>0
  WHEN 'REFUNDED_AMOUNT_MISMATCH' THEN o.refunded_delta_cents<>0
  ELSE FALSE END;

-- Compare independently enumerated raw occurrence keys with the decision ledger.
CREATE VIEW decision_accountability_issues AS
WITH keys AS (SELECT entity, ingest_id FROM record_payloads),
d AS (SELECT entity, ingest_id, COUNT(*) AS n,
      SUM(CASE WHEN disposition IN ('ACCEPTED','SUPPRESSED','QUARANTINED') THEN 1 ELSE 0 END) AS valid
      FROM record_decisions GROUP BY entity, ingest_id)
SELECT k.entity, k.ingest_id, 'INVALID_OR_MISSING_DECISION' AS rule_code
FROM keys k LEFT JOIN d ON k.entity=d.entity AND k.ingest_id=d.ingest_id
WHERE COALESCE(d.n,0)<>1 OR COALESCE(d.valid,0)<>1
UNION ALL
SELECT d.entity, d.ingest_id, 'UNEXPECTED_DECISION'
FROM d LEFT JOIN keys k ON k.entity=d.entity AND k.ingest_id=d.ingest_id
WHERE k.ingest_id IS NULL;

CREATE VIEW reconciliation_totals AS
WITH orders AS (
 SELECT
  COALESCE(SUM(source_present),0) AS expected_order_count,
  COALESCE(SUM(accepted_present),0) AS accepted_order_count,
  COALESCE(SUM(CASE WHEN status='MATCH' THEN 1 ELSE 0 END),0) AS matched_orders,
  COALESCE(SUM(CASE WHEN status='MISSING_ORDER' THEN 1 ELSE 0 END),0) AS missing_orders,
  COALESCE(SUM(CASE WHEN status='UNEXPECTED_ORDER' THEN 1 ELSE 0 END),0) AS unexpected_orders,
  COALESCE(SUM(CASE WHEN status='MISMATCH' THEN 1 ELSE 0 END),0) AS mismatched_orders,
  SUM(expected_item_count) AS expected_items, COALESCE(SUM(accepted_item_count),0) AS accepted_items,
  SUM(expected_payment_count) AS expected_payments, COALESCE(SUM(accepted_payment_count),0) AS accepted_payments,
  SUM(expected_refund_count) AS expected_refunds, COALESCE(SUM(accepted_refund_count),0) AS accepted_refunds,
  SUM(expected_gross_cents) AS expected_gross_cents, COALESCE(SUM(accepted_gross_cents),0) AS accepted_gross_cents,
  SUM(expected_paid_cents) AS expected_paid_cents, COALESCE(SUM(accepted_paid_cents),0) AS accepted_paid_cents,
  SUM(expected_refunded_cents) AS expected_refunded_cents, COALESCE(SUM(accepted_refunded_cents),0) AS accepted_refunded_cents,
  SUM(expected_net_collected_cents) AS expected_net_collected_cents,
  COALESCE(SUM(accepted_net_collected_cents),0) AS accepted_net_collected_cents,
  SUM(ABS(gross_delta_cents)) AS gross_absolute_delta_controlled_cents,
  SUM(ABS(paid_delta_cents)) AS paid_absolute_delta_controlled_cents,
  SUM(ABS(refunded_delta_cents)) AS refund_absolute_delta_controlled_cents,
  SUM(ABS(net_collected_delta_cents)) AS net_absolute_delta_controlled_cents,
  COALESCE(SUM(CASE WHEN source_present=0 THEN accepted_gross_cents ELSE 0 END),0) AS unexpected_gross_cents,
  COALESCE(SUM(CASE WHEN source_present=0 THEN accepted_paid_cents ELSE 0 END),0) AS unexpected_paid_cents,
  COALESCE(SUM(CASE WHEN source_present=0 THEN accepted_refunded_cents ELSE 0 END),0) AS unexpected_refunded_cents
 FROM order_reconciliation
), decisions AS (
 SELECT
  COALESCE(SUM(CASE WHEN disposition='ACCEPTED' THEN 1 ELSE 0 END),0) AS accepted_records,
  COALESCE(SUM(CASE WHEN disposition='SUPPRESSED' THEN 1 ELSE 0 END),0) AS suppressed_records,
  COALESCE(SUM(CASE WHEN disposition='QUARANTINED' THEN 1 ELSE 0 END),0) AS quarantined_records
 FROM record_decisions
)
SELECT orders.*, decisions.*,
       (SELECT COUNT(*) FROM record_payloads) AS raw_records,
       (SELECT COUNT(*) FROM decision_accountability_issues) AS accountability_issue_count,
       accepted_items - expected_items AS item_count_delta,
       accepted_payments - expected_payments AS payment_count_delta,
       accepted_refunds - expected_refunds AS refund_count_delta,
       accepted_gross_cents - expected_gross_cents AS gross_delta_cents,
       accepted_paid_cents - expected_paid_cents AS paid_delta_cents,
       accepted_refunded_cents - expected_refunded_cents AS refunded_delta_cents,
       accepted_net_collected_cents - expected_net_collected_cents AS net_collected_delta_cents
FROM orders CROSS JOIN decisions;

CREATE VIEW readiness_reasons AS
WITH codes(rule_code) AS (VALUES ('NO_SOURCE_CONTROLS'),('MISSING_ORDERS'),('UNEXPECTED_ORDERS'),
  ('ORDER_MISMATCHES'),('QUARANTINED_RECORDS'),('ACCOUNTABILITY_ISSUES'))
SELECT c.rule_code
FROM reconciliation_totals t CROSS JOIN codes c
WHERE CASE c.rule_code
  WHEN 'NO_SOURCE_CONTROLS' THEN t.expected_order_count=0
  WHEN 'MISSING_ORDERS' THEN t.missing_orders>0
  WHEN 'UNEXPECTED_ORDERS' THEN t.unexpected_orders>0
  WHEN 'ORDER_MISMATCHES' THEN t.mismatched_orders>0
  WHEN 'QUARANTINED_RECORDS' THEN t.quarantined_records>0
  WHEN 'ACCOUNTABILITY_ISSUES' THEN t.accountability_issue_count>0
     OR t.raw_records<>t.accepted_records+t.suppressed_records+t.quarantined_records
  ELSE FALSE END;

CREATE VIEW reconciliation_summary AS
SELECT t.*,
  CASE WHEN expected_order_count>0 AND missing_orders=0 AND unexpected_orders=0 AND mismatched_orders=0
       AND quarantined_records=0 AND accountability_issue_count=0
       AND raw_records=accepted_records+suppressed_records+quarantined_records
       THEN 'READY' ELSE 'BLOCKED' END AS readiness
FROM reconciliation_totals t;
