-- M1.7 durable source batches. Journal and candidate share one transaction.
CREATE TABLE inspector_schema (
  singleton INTEGER PRIMARY KEY CHECK (singleton=1),
  version INTEGER NOT NULL
);
INSERT INTO inspector_schema VALUES (1,1);
CREATE TABLE ingestion_batches (
  batch_id VARCHAR PRIMARY KEY,
  snapshot_seq BIGINT UNIQUE NOT NULL CHECK (snapshot_seq>0),
  expected_previous_seq BIGINT NOT NULL CHECK (expected_previous_seq>=0),
  mode VARCHAR NOT NULL CHECK (mode IN ('FULL','INCREMENTAL')),
  envelope_digest VARCHAR NOT NULL,
  envelope_json VARCHAR NOT NULL,
  input_digest VARCHAR NOT NULL,
  readiness VARCHAR NOT NULL CHECK (readiness IN ('READY','BLOCKED')),
  applied_at VARCHAR NOT NULL
);
-- One independently supplied correction attempt per request. This does not
-- imply the correction passed reconciliation; inspect the new candidate.
CREATE TABLE replay_attempts (
  request_id VARCHAR PRIMARY KEY,
  batch_id VARCHAR UNIQUE NOT NULL,
  snapshot_seq BIGINT NOT NULL,
  attempted_at VARCHAR NOT NULL
);
