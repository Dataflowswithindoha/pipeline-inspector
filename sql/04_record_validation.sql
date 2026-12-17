-- M1.2: validation and deterministic classification. Raw tables remain intact.
-- Payload columns compare business content; ingestion metadata is excluded.
-- Separate fields avoid ambiguous delimiter-concatenation or hashes.
CREATE VIEW record_payloads AS
SELECT 'customers' AS entity, ingest_id, customer_id AS business_id,
       ingested_at, customer_name AS p1,
       CAST(NULL AS VARCHAR) AS p2, CAST(NULL AS VARCHAR) AS p3,
       CAST(NULL AS VARCHAR) AS p4
FROM raw_customers
UNION ALL
SELECT 'orders', ingest_id, order_id, ingested_at,
       CAST(customer_id AS VARCHAR), order_status, currency, CAST(ordered_at AS VARCHAR)
FROM raw_orders
UNION ALL
SELECT 'order_items', ingest_id, line_id, ingested_at,
       CAST(order_id AS VARCHAR), CAST(quantity AS VARCHAR),
       CAST(unit_price_cents AS VARCHAR), NULL
FROM raw_order_items
UNION ALL
SELECT 'payments', ingest_id, payment_id, ingested_at,
       CAST(order_id AS VARCHAR), CAST(amount_cents AS VARCHAR), NULL, NULL
FROM raw_payments
UNION ALL
SELECT 'refunds', ingest_id, refund_id, ingested_at,
       CAST(payment_id AS VARCHAR), CAST(amount_cents AS VARCHAR), NULL, NULL
FROM raw_refunds;

CREATE VIEW record_duplicate_profile AS
WITH ranked AS (
  SELECT *,
    DENSE_RANK() OVER (
      PARTITION BY entity, business_id ORDER BY p1, p2, p3, p4
    ) AS payload_variant,
    ROW_NUMBER() OVER (
      PARTITION BY entity, business_id, p1, p2, p3, p4
      ORDER BY ingested_at, ingest_id
    ) AS occurrence_rank,
    FIRST_VALUE(ingest_id) OVER (
      PARTITION BY entity, business_id, p1, p2, p3, p4
      ORDER BY ingested_at, ingest_id
    ) AS first_ingest_id
  FROM record_payloads
)
SELECT *, MAX(payload_variant) OVER (PARTITION BY entity, business_id) AS variant_count
FROM ranked;

-- One row per failed rule per ingestion occurrence. Keep every reason.
CREATE VIEW local_rule_findings AS
SELECT entity, ingest_id, 'INVALID_BUSINESS_ID' AS rule_code
FROM record_duplicate_profile WHERE business_id IS NULL OR business_id <= 0
UNION ALL
SELECT entity, ingest_id, 'CONFLICTING_PAYLOAD'
FROM record_duplicate_profile WHERE business_id > 0 AND variant_count > 1
UNION ALL
SELECT 'customers', ingest_id, 'MISSING_CUSTOMER_NAME'
FROM raw_customers WHERE customer_name IS NULL OR TRIM(customer_name) = ''
UNION ALL
SELECT 'orders', ingest_id, 'INVALID_CUSTOMER_ID'
FROM raw_orders WHERE customer_id IS NULL OR customer_id <= 0
UNION ALL
SELECT 'orders', ingest_id, 'INVALID_ORDER_STATUS'
FROM raw_orders WHERE order_status IS NULL OR order_status NOT IN ('PAID','PENDING','CANCELLED')
UNION ALL
SELECT 'orders', ingest_id, 'UNSUPPORTED_CURRENCY'
FROM raw_orders WHERE currency IS NULL OR currency <> 'USD'
UNION ALL
SELECT 'orders', ingest_id, 'MISSING_ORDER_TIMESTAMP'
FROM raw_orders WHERE ordered_at IS NULL
UNION ALL
SELECT 'order_items', ingest_id, 'INVALID_ORDER_ID'
FROM raw_order_items WHERE order_id IS NULL OR order_id <= 0
UNION ALL
SELECT 'order_items', ingest_id, 'INVALID_QUANTITY'
FROM raw_order_items WHERE quantity IS NULL OR quantity <= 0
UNION ALL
SELECT 'order_items', ingest_id, 'INVALID_UNIT_PRICE'
FROM raw_order_items WHERE unit_price_cents IS NULL OR unit_price_cents < 0
UNION ALL
SELECT 'payments', ingest_id, 'INVALID_ORDER_ID'
FROM raw_payments WHERE order_id IS NULL OR order_id <= 0
UNION ALL
SELECT 'payments', ingest_id, 'INVALID_PAYMENT_AMOUNT'
FROM raw_payments WHERE amount_cents IS NULL OR amount_cents <= 0
UNION ALL
SELECT 'refunds', ingest_id, 'INVALID_PAYMENT_ID'
FROM raw_refunds WHERE payment_id IS NULL OR payment_id <= 0
UNION ALL
SELECT 'refunds', ingest_id, 'INVALID_REFUND_AMOUNT'
FROM raw_refunds WHERE amount_cents IS NULL OR amount_cents <= 0;

CREATE VIEW local_canonical_candidates AS
SELECT p.entity, p.ingest_id, p.business_id
FROM record_duplicate_profile p
WHERE p.occurrence_rank = 1
  AND NOT EXISTS (
    SELECT 1 FROM local_rule_findings f
    WHERE f.entity = p.entity AND f.ingest_id = p.ingest_id
  );

-- Establish valid parent keys in dependency order, not merely raw existence.
CREATE VIEW eligible_customers AS
SELECT c.* FROM raw_customers c
JOIN local_canonical_candidates x ON x.entity = 'customers' AND x.ingest_id = c.ingest_id;

CREATE VIEW eligible_orders AS
SELECT o.* FROM raw_orders o
JOIN local_canonical_candidates x ON x.entity = 'orders' AND x.ingest_id = o.ingest_id
JOIN eligible_customers c ON c.customer_id = o.customer_id;

CREATE VIEW eligible_payments AS
SELECT p.* FROM raw_payments p
JOIN local_canonical_candidates x ON x.entity = 'payments' AND x.ingest_id = p.ingest_id
JOIN eligible_orders o ON o.order_id = p.order_id;

-- For a positive reference, distinguish missing upstream data from a parent
-- that exists but cannot safely be selected.
CREATE VIEW relationship_rule_findings AS
SELECT 'orders' AS entity, o.ingest_id,
       CASE WHEN EXISTS (SELECT 1 FROM raw_customers c WHERE c.customer_id=o.customer_id)
            THEN 'CUSTOMER_NOT_ACCEPTED' ELSE 'CUSTOMER_NOT_FOUND' END AS rule_code
FROM raw_orders o
WHERE o.customer_id > 0
  AND NOT EXISTS (SELECT 1 FROM eligible_customers c WHERE c.customer_id=o.customer_id)
UNION ALL
SELECT 'order_items', i.ingest_id,
       CASE WHEN EXISTS (SELECT 1 FROM raw_orders o WHERE o.order_id=i.order_id)
            THEN 'ORDER_NOT_ACCEPTED' ELSE 'ORDER_NOT_FOUND' END
FROM raw_order_items i
WHERE i.order_id > 0
  AND NOT EXISTS (SELECT 1 FROM eligible_orders o WHERE o.order_id=i.order_id)
UNION ALL
SELECT 'payments', p.ingest_id,
       CASE WHEN EXISTS (SELECT 1 FROM raw_orders o WHERE o.order_id=p.order_id)
            THEN 'ORDER_NOT_ACCEPTED' ELSE 'ORDER_NOT_FOUND' END
FROM raw_payments p
WHERE p.order_id > 0
  AND NOT EXISTS (SELECT 1 FROM eligible_orders o WHERE o.order_id=p.order_id)
UNION ALL
SELECT 'refunds', r.ingest_id,
       CASE WHEN EXISTS (SELECT 1 FROM raw_payments p WHERE p.payment_id=r.payment_id)
            THEN 'PAYMENT_NOT_ACCEPTED' ELSE 'PAYMENT_NOT_FOUND' END
FROM raw_refunds r
WHERE r.payment_id > 0
  AND NOT EXISTS (SELECT 1 FROM eligible_payments p WHERE p.payment_id=r.payment_id);

-- Count each locally eligible refund once. If their sum exceeds the eligible
-- payment, quarantine that payment's refund group rather than choosing winners.
CREATE VIEW over_refunded_payments AS
SELECT p.payment_id
FROM raw_refunds r
JOIN local_canonical_candidates x ON x.entity = 'refunds' AND x.ingest_id = r.ingest_id
JOIN eligible_payments p ON p.payment_id = r.payment_id
GROUP BY p.payment_id, p.amount_cents
HAVING SUM(r.amount_cents) > p.amount_cents;

CREATE VIEW refund_rule_findings AS
SELECT 'refunds' AS entity, r.ingest_id, 'REFUND_EXCEEDS_PAYMENT' AS rule_code
FROM raw_refunds r JOIN eligible_payments p ON p.payment_id=r.payment_id
WHERE r.amount_cents > p.amount_cents
UNION ALL
SELECT 'refunds', r.ingest_id, 'CUMULATIVE_REFUNDS_EXCEED_PAYMENT'
FROM raw_refunds r JOIN over_refunded_payments p ON p.payment_id=r.payment_id;

CREATE VIEW record_rule_findings AS
SELECT entity, ingest_id, rule_code FROM local_rule_findings
UNION ALL SELECT entity, ingest_id, rule_code FROM relationship_rule_findings
UNION ALL SELECT entity, ingest_id, rule_code FROM refund_rule_findings;

-- Rule violations take precedence over duplicate suppression. Therefore an
-- invalid retry is quarantined, never marked as a safe duplicate.
CREATE VIEW record_decisions AS
WITH counts AS (
  SELECT entity, ingest_id, COUNT(*) AS failed_rule_count
  FROM record_rule_findings GROUP BY entity, ingest_id
),
classified AS (
  SELECT p.entity, p.ingest_id, p.business_id, p.ingested_at,
         p.variant_count, p.first_ingest_id,
         COALESCE(c.failed_rule_count,0) AS failed_rule_count,
         CASE WHEN c.failed_rule_count > 0 THEN 'QUARANTINED'
              WHEN p.occurrence_rank > 1 THEN 'SUPPRESSED'
              ELSE 'ACCEPTED' END AS disposition
  FROM record_duplicate_profile p
  LEFT JOIN counts c ON c.entity=p.entity AND c.ingest_id=p.ingest_id
)
SELECT entity, ingest_id, business_id, ingested_at, disposition, failed_rule_count,
       CASE WHEN disposition <> 'QUARANTINED' THEN first_ingest_id ELSE NULL END AS canonical_ingest_id
FROM classified;

CREATE VIEW record_accountability AS
SELECT entity, COUNT(*) AS raw_count,
  SUM(CASE WHEN disposition='ACCEPTED' THEN 1 ELSE 0 END) AS accepted_count,
  SUM(CASE WHEN disposition='SUPPRESSED' THEN 1 ELSE 0 END) AS suppressed_count,
  SUM(CASE WHEN disposition='QUARANTINED' THEN 1 ELSE 0 END) AS quarantined_count
FROM record_decisions GROUP BY entity;

-- These are eligible staging views, not production publications.
CREATE VIEW accepted_customers AS SELECT r.* FROM raw_customers r
JOIN record_decisions d ON d.entity='customers' AND d.ingest_id=r.ingest_id
WHERE d.disposition='ACCEPTED';
CREATE VIEW accepted_orders AS SELECT r.* FROM raw_orders r
JOIN record_decisions d ON d.entity='orders' AND d.ingest_id=r.ingest_id
WHERE d.disposition='ACCEPTED';
CREATE VIEW accepted_order_items AS SELECT r.* FROM raw_order_items r
JOIN record_decisions d ON d.entity='order_items' AND d.ingest_id=r.ingest_id
WHERE d.disposition='ACCEPTED';
CREATE VIEW accepted_payments AS SELECT r.* FROM raw_payments r
JOIN record_decisions d ON d.entity='payments' AND d.ingest_id=r.ingest_id
WHERE d.disposition='ACCEPTED';
CREATE VIEW accepted_refunds AS SELECT r.* FROM raw_refunds r
JOIN record_decisions d ON d.entity='refunds' AND d.ingest_id=r.ingest_id
WHERE d.disposition='ACCEPTED';
