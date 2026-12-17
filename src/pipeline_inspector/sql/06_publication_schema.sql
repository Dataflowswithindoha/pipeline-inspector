-- M1.5 reference: immutable captured candidates and versioned publication.
-- The existing published_order_metrics table is the current-reader projection.
CREATE TABLE publication_candidates (
  snapshot_seq BIGINT PRIMARY KEY CHECK (snapshot_seq > 0),
  input_digest VARCHAR NOT NULL,
  policy_version VARCHAR NOT NULL,
  captured_at VARCHAR NOT NULL,
  readiness VARCHAR NOT NULL CHECK (readiness IN ('READY','BLOCKED')),
  summary_json VARCHAR NOT NULL,
  metrics_digest VARCHAR NOT NULL
);
CREATE TABLE candidate_order_metrics (
  snapshot_seq BIGINT NOT NULL,
  order_id INTEGER NOT NULL,
  customer_id INTEGER NOT NULL,
  currency VARCHAR NOT NULL CHECK (currency='USD'),
  gross_cents BIGINT NOT NULL CHECK (gross_cents>=0),
  paid_cents BIGINT NOT NULL CHECK (paid_cents>=0),
  refunded_cents BIGINT NOT NULL CHECK (refunded_cents>=0 AND refunded_cents<=paid_cents),
  PRIMARY KEY (snapshot_seq,order_id)
);
CREATE TABLE candidate_blocking_reasons (
  snapshot_seq BIGINT NOT NULL,
  rule_code VARCHAR NOT NULL,
  PRIMARY KEY (snapshot_seq,rule_code)
);
-- One raw occurrence per captured candidate; multiple independent reasons below.
CREATE TABLE quarantine_records (
  snapshot_seq BIGINT NOT NULL,
  entity VARCHAR NOT NULL,
  ingest_id INTEGER NOT NULL,
  business_id INTEGER,
  raw_payload_json VARCHAR NOT NULL,
  captured_at VARCHAR NOT NULL,
  PRIMARY KEY (snapshot_seq,entity,ingest_id)
);
CREATE TABLE quarantine_rule_findings (
  snapshot_seq BIGINT NOT NULL,
  entity VARCHAR NOT NULL,
  ingest_id INTEGER NOT NULL,
  rule_code VARCHAR NOT NULL,
  PRIMARY KEY (snapshot_seq,entity,ingest_id,rule_code)
);
-- Request queue only. Actual source correction/replay must use the M1.4 driver.
CREATE TABLE replay_requests (
  request_id VARCHAR PRIMARY KEY,
  snapshot_seq BIGINT NOT NULL,
  entity VARCHAR NOT NULL,
  ingest_id INTEGER NOT NULL,
  requested_by VARCHAR NOT NULL,
  reason VARCHAR NOT NULL,
  requested_at VARCHAR NOT NULL
);
CREATE TABLE publication_versions (
  version BIGINT PRIMARY KEY CHECK (version>0),
  snapshot_seq BIGINT NOT NULL,
  operation VARCHAR NOT NULL CHECK (operation IN ('PUBLISH','RESTORE')),
  restored_from_version BIGINT,
  published_at VARCHAR NOT NULL,
  reason VARCHAR NOT NULL,
  CHECK ((operation='PUBLISH' AND restored_from_version IS NULL) OR
         (operation='RESTORE' AND restored_from_version IS NOT NULL))
);
CREATE TABLE version_order_metrics (
  version BIGINT NOT NULL,
  order_id INTEGER NOT NULL,
  customer_id INTEGER NOT NULL,
  currency VARCHAR NOT NULL CHECK (currency='USD'),
  gross_cents BIGINT NOT NULL CHECK (gross_cents>=0),
  paid_cents BIGINT NOT NULL CHECK (paid_cents>=0),
  refunded_cents BIGINT NOT NULL CHECK (refunded_cents>=0 AND refunded_cents<=paid_cents),
  PRIMARY KEY (version,order_id)
);
CREATE TABLE publication_head (
  singleton INTEGER PRIMARY KEY CHECK (singleton=1),
  active_version BIGINT NOT NULL CHECK (active_version>=0)
);
INSERT INTO publication_head VALUES (1,0);

CREATE VIEW published_versioned_metrics AS
SELECT h.active_version AS version, m.*
FROM publication_head h
JOIN version_order_metrics m ON m.version=h.active_version;
