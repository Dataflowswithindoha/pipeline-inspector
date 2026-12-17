-- Reconstructed from the Phase 1 schema for self-contained benchmarking.
CREATE TABLE raw_customers (ingest_id INTEGER PRIMARY KEY, customer_id INTEGER, customer_name VARCHAR, ingested_at TIMESTAMP NOT NULL);
CREATE TABLE raw_orders (ingest_id INTEGER PRIMARY KEY, order_id INTEGER, customer_id INTEGER, order_status VARCHAR, currency VARCHAR, ordered_at TIMESTAMP, ingested_at TIMESTAMP NOT NULL);
CREATE TABLE raw_order_items (ingest_id INTEGER PRIMARY KEY, line_id INTEGER, order_id INTEGER, quantity INTEGER, unit_price_cents BIGINT, ingested_at TIMESTAMP NOT NULL);
CREATE TABLE raw_payments (ingest_id INTEGER PRIMARY KEY, payment_id INTEGER, order_id INTEGER, amount_cents BIGINT, ingested_at TIMESTAMP NOT NULL);
CREATE TABLE raw_refunds (ingest_id INTEGER PRIMARY KEY, refund_id INTEGER, payment_id INTEGER, amount_cents BIGINT, ingested_at TIMESTAMP NOT NULL);
CREATE TABLE source_order_control (
 order_id INTEGER PRIMARY KEY, expected_item_count INTEGER NOT NULL CHECK(expected_item_count>0),
 expected_gross_cents BIGINT NOT NULL CHECK(expected_gross_cents>=0),
 expected_payment_count INTEGER NOT NULL CHECK(expected_payment_count>=0),
 expected_paid_cents BIGINT NOT NULL CHECK(expected_paid_cents>=0),
 expected_refund_count INTEGER NOT NULL CHECK(expected_refund_count>=0),
 expected_refunded_cents BIGINT NOT NULL CHECK(expected_refunded_cents>=0));
CREATE TABLE published_order_metrics (order_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL,
 currency VARCHAR NOT NULL CHECK(currency='USD'), gross_cents BIGINT NOT NULL CHECK(gross_cents>=0),
 paid_cents BIGINT NOT NULL CHECK(paid_cents>=0), refunded_cents BIGINT NOT NULL CHECK(refunded_cents>=0 AND refunded_cents<=paid_cents));
