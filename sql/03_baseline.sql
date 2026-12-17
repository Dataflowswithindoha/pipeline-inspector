-- Preview diagnostics, not a production acceptance gate.
CREATE VIEW baseline_findings AS
SELECT 'orders' AS entity, order_id AS business_id,
       'REPEATED_ORDER_ID' AS rule, COUNT(*) AS occurrences
FROM raw_orders GROUP BY order_id HAVING COUNT(*) > 1
UNION ALL
SELECT 'order_items', line_id, 'NULL_PRICE', 1
FROM raw_order_items WHERE unit_price_cents IS NULL
UNION ALL
SELECT 'order_items', line_id, 'NONPOSITIVE_QUANTITY', 1
FROM raw_order_items WHERE quantity <= 0
UNION ALL
SELECT 'order_items', line_id, 'ORPHAN_ORDER', 1
FROM raw_order_items i
WHERE NOT EXISTS (SELECT 1 FROM raw_orders o WHERE o.order_id = i.order_id)
UNION ALL
SELECT 'payments', payment_id, 'REPEATED_PAYMENT_ID', COUNT(*)
FROM raw_payments GROUP BY payment_id HAVING COUNT(*) > 1
UNION ALL
SELECT 'payments', payment_id, 'ORPHAN_ORDER', 1
FROM raw_payments p
WHERE NOT EXISTS (SELECT 1 FROM raw_orders o WHERE o.order_id = p.order_id)
UNION ALL
SELECT 'refunds', refund_id, 'ORPHAN_PAYMENT', 1
FROM raw_refunds r
WHERE NOT EXISTS (SELECT 1 FROM raw_payments p WHERE p.payment_id = r.payment_id)
UNION ALL
SELECT 'refunds', refund_id, 'REFUND_EXCEEDS_PAYMENT', 1
FROM raw_refunds r
WHERE EXISTS (SELECT 1 FROM raw_payments p WHERE p.payment_id = r.payment_id)
  AND NOT EXISTS (SELECT 1 FROM raw_payments p
                  WHERE p.payment_id = r.payment_id
                    AND p.amount_cents >= r.amount_cents);

-- Aggregate each child independently to avoid item x payment fan-out.
-- Deliberately unrepaired baseline: duplicate payments are counted, unknown
-- item revenue stays NULL, orphan records are reported separately above.
CREATE VIEW baseline_reconciliation AS
WITH items AS (
  SELECT order_id, COUNT(*) AS item_count,
         SUM(CASE WHEN quantity IS NULL OR unit_price_cents IS NULL
                  THEN 1 ELSE 0 END) AS unknown_line_count,
         SUM(quantity * unit_price_cents) AS gross_cents
  FROM raw_order_items GROUP BY order_id
),
payments AS (
  SELECT order_id, COUNT(*) AS payment_count,
         SUM(CASE WHEN amount_cents IS NULL THEN 1 ELSE 0 END) AS unknown_payment_count,
         SUM(amount_cents) AS paid_cents
  FROM raw_payments GROUP BY order_id
),
-- Use distinct payment-to-order mapping so a retry cannot multiply refunds.
payment_map AS (
  SELECT payment_id, MIN(order_id) AS order_id FROM raw_payments
  GROUP BY payment_id HAVING COUNT(DISTINCT order_id) = 1 AND COUNT(order_id) = COUNT(*)
),
refunds AS (
  SELECT m.order_id, COUNT(*) AS refund_count,
         SUM(CASE WHEN r.amount_cents IS NULL THEN 1 ELSE 0 END) AS unknown_refund_count,
         SUM(r.amount_cents) AS refunded_cents
  FROM raw_refunds r JOIN payment_map m ON m.payment_id = r.payment_id
  GROUP BY m.order_id
),
orders AS (
  SELECT order_id, COUNT(*) AS raw_order_count FROM raw_orders GROUP BY order_id
),
observed AS (
  SELECT s.order_id, COALESCE(o.raw_order_count, 0) AS raw_order_count,
         s.expected_item_count, COALESCE(i.item_count, 0) AS raw_item_count,
         s.expected_gross_cents,
         CASE WHEN i.item_count IS NULL THEN 0
              WHEN i.unknown_line_count > 0 THEN NULL ELSE i.gross_cents END AS raw_gross_cents,
         s.expected_payment_count, COALESCE(p.payment_count, 0) AS raw_payment_count,
         s.expected_paid_cents,
         CASE WHEN p.payment_count IS NULL THEN 0
              WHEN p.unknown_payment_count > 0 THEN NULL ELSE p.paid_cents END AS raw_paid_cents,
         s.expected_refund_count, COALESCE(r.refund_count, 0) AS raw_refund_count,
         s.expected_refunded_cents,
         CASE WHEN r.refund_count IS NULL THEN 0
              WHEN r.unknown_refund_count > 0 THEN NULL ELSE r.refunded_cents END AS raw_refunded_cents
  FROM source_order_control s
  LEFT JOIN orders o ON o.order_id = s.order_id
  LEFT JOIN items i ON i.order_id = s.order_id
  LEFT JOIN payments p ON p.order_id = s.order_id
  LEFT JOIN refunds r ON r.order_id = s.order_id
)
SELECT *,
       raw_gross_cents - expected_gross_cents AS gross_delta_cents,
       raw_paid_cents - expected_paid_cents AS payment_delta_cents,
       raw_refunded_cents - expected_refunded_cents AS refund_delta_cents,
       CASE WHEN raw_order_count <> 1
              OR raw_item_count <> expected_item_count
              OR raw_payment_count <> expected_payment_count
              OR raw_refund_count <> expected_refund_count
              OR raw_gross_cents IS NULL OR raw_gross_cents <> expected_gross_cents
              OR raw_paid_cents IS NULL OR raw_paid_cents <> expected_paid_cents
              OR raw_refunded_cents IS NULL OR raw_refunded_cents <> expected_refunded_cents
            THEN 'INVESTIGATE' ELSE 'MATCH' END AS reconciliation_status
FROM observed;
