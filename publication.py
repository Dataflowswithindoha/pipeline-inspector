"""Single-writer snapshot publication reference; no external side effects."""
from contextlib import contextmanager
from datetime import datetime, date, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parent
POLICY_VERSION = "m1.5-reference-v1"
ENTITIES = ("customers","orders","order_items","payments","refunds")
METRICS = "order_id,customer_id,currency,gross_cents,paid_cents,refunded_cents"

class PublicationError(RuntimeError):
    pass

class Blocked(PublicationError):
    pass

class Stale(PublicationError):
    pass

def connect(path, engine="duckdb"):
    if engine == "sqlite":
        conn = sqlite3.connect(str(path), isolation_level=None, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn
    if engine == "duckdb":
        import duckdb
        return duckdb.connect(str(path))
    raise ValueError("unsupported engine")

def initialize(conn, engine):
    """Fresh database only; never silently overwrite an existing database."""
    for name in ("01_schema.sql","04_record_validation.sql",
                 "05_reconciliation.sql","06_publication_schema.sql"):
        s = (ROOT/"sql"/name).read_text(encoding="utf-8")
        (conn.executescript if engine=="sqlite" else conn.execute)(s)

def now():
    return datetime.now(timezone.utc).isoformat()

def _json_default(value):
    if isinstance(value, (datetime,date)):
        return value.isoformat()
    raise TypeError(f"Unsupported fingerprint value: {type(value).__name__}")

def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",",":"), ensure_ascii=False,
                      allow_nan=False, default=_json_default)

def digest(obj):
    return sha256(encode(obj).encode("utf-8")).hexdigest()

def select_dicts(conn, query, params=None):
    cur = conn.execute(query, params or [])
    columns = [d[0] for d in cur.description]
    return [dict(zip(columns, row)) for row in cur.fetchall()]

def inputs(conn):
    raw = {entity:select_dicts(conn, f"SELECT * FROM raw_{entity} ORDER BY ingest_id")
           for entity in ENTITIES}
    controls = select_dicts(conn,"SELECT * FROM source_order_control ORDER BY order_id")
    return raw, controls, digest({"policy":POLICY_VERSION,"raw":raw,"controls":controls})

@contextmanager
def transaction(conn, engine):
    conn.execute("BEGIN IMMEDIATE" if engine=="sqlite" else "BEGIN TRANSACTION")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise

def head(conn):
    return conn.execute("SELECT active_version FROM publication_head WHERE singleton=1").fetchone()[0]

def _require_sequence(seq):
    if type(seq) is not int or seq <= 0:
        raise ValueError("snapshot_seq must be a positive integer")

def _insert_many(conn, sql, rows):
    if rows:
        conn.executemany(sql, rows)

def capture_candidate(conn, engine, snapshot_seq):
    """Capture one coherent staging/control snapshot and persist DLQ + readiness.

    The caller must supply an increasing, trusted snapshot sequence and ensure
    all raw/control writes were committed as a coherent snapshot (M1.4 adapter).
    This reference checks content identity, not upstream manifest authenticity.
    """
    _require_sequence(snapshot_seq)
    with transaction(conn, engine):
        raw, controls, input_digest = inputs(conn)
        existing = conn.execute(
            "SELECT input_digest,readiness FROM publication_candidates WHERE snapshot_seq=?",
            [snapshot_seq]).fetchone()
        if existing:
            if existing[0] != input_digest:
                raise Stale("snapshot identity reused with changed inputs")
            return existing[1]
        latest = conn.execute("SELECT MAX(snapshot_seq) FROM publication_candidates").fetchone()[0]
        if latest is not None and snapshot_seq <= latest:
            raise Stale("new candidate sequence must advance")
        summary = select_dicts(conn,"SELECT * FROM reconciliation_summary")[0]
        reasons = sorted(r[0] for r in conn.execute("SELECT rule_code FROM readiness_reasons").fetchall())
        if (summary["readiness"]=="READY") != (not reasons):
            raise PublicationError("readiness and blocking reasons disagree")
        rows = conn.execute(
            "SELECT o.order_id,o.customer_id,o.currency,t.gross_cents,t.paid_cents,t.refunded_cents "
            "FROM accepted_orders o JOIN staged_order_totals t ON o.order_id=t.order_id "
            "ORDER BY o.order_id").fetchall()
        if len(rows) != summary["accepted_order_count"]:
            raise PublicationError("candidate row count differs from staged reconciliation")
        timestamp = now()
        conn.execute("INSERT INTO publication_candidates VALUES (?,?,?,?,?,?,?)",
                     [snapshot_seq,input_digest,POLICY_VERSION,timestamp,summary["readiness"],
                      encode(summary),digest(rows)])
        _insert_many(conn,"INSERT INTO candidate_order_metrics VALUES (?,?,?,?,?,?,?)",
                     [(snapshot_seq,*row) for row in rows])
        _insert_many(conn,"INSERT INTO candidate_blocking_reasons VALUES (?,?)",
                     [(snapshot_seq,r) for r in reasons])
        q = conn.execute("SELECT entity,ingest_id,business_id FROM record_decisions "
                         "WHERE disposition='QUARANTINED' ORDER BY entity,ingest_id").fetchall()
        qkeys = {(e,i) for e,i,_ in q}
        if len(qkeys) != len(q) or len(q)!=summary["quarantined_records"]:
            raise PublicationError("quarantine accounting does not reconcile")
        payloads = {(e,r["ingest_id"]):r for e,records in raw.items() for r in records}
        findings = conn.execute("SELECT entity,ingest_id,rule_code FROM record_rule_findings").fetchall()
        if { (e,i) for e,i,_ in findings } != qkeys:
            raise PublicationError("quarantine reason coverage mismatch")
        _insert_many(conn,"INSERT INTO quarantine_records VALUES (?,?,?,?,?,?)",
                     [(snapshot_seq,e,i,b,encode(payloads[(e,i)]),timestamp) for e,i,b in q])
        _insert_many(conn,"INSERT INTO quarantine_rule_findings VALUES (?,?,?,?)",
                     [(snapshot_seq,e,i,rule) for e,i,rule in findings])
        return summary["readiness"]

def _require_head(conn, expected_version):
    if head(conn)!=expected_version:
        raise Stale("publication head changed; refresh and review")

def _install_version(conn, expected_version, snapshot_seq, rows, operation,
                     restored_from, reason, failure_hook):
    version = expected_version+1
    conn.execute("INSERT INTO publication_versions VALUES (?,?,?,?,?,?)",
                 [version,snapshot_seq,operation,restored_from,now(),reason])
    _insert_many(conn,"INSERT INTO version_order_metrics VALUES (?,?,?,?,?,?,?)",
                 [(version,*r) for r in rows])
    conn.execute("DELETE FROM published_order_metrics")
    if failure_hook is not None:
        failure_hook("after_live_delete")
    _insert_many(conn,"INSERT INTO published_order_metrics VALUES (?,?,?,?,?,?)", rows)
    conn.execute("UPDATE publication_head SET active_version=? WHERE singleton=1", [version])
    if failure_hook is not None:
        failure_hook("before_commit")
    return version

def publish(conn, engine, snapshot_seq, expected_version, failure_hook=None):
    """Atomically install a READY candidate, or leave the current version intact."""
    _require_sequence(snapshot_seq)
    with transaction(conn, engine):
        candidate = conn.execute("SELECT input_digest,policy_version,readiness,metrics_digest "
                                 "FROM publication_candidates WHERE snapshot_seq=?",[snapshot_seq]).fetchone()
        if candidate is None:
            raise Stale("candidate not found")
        latest = conn.execute("SELECT MAX(snapshot_seq) FROM publication_candidates").fetchone()[0]
        if latest!=snapshot_seq:
            raise Stale("a newer candidate exists")
        if candidate[1]!=POLICY_VERSION or candidate[0]!=inputs(conn)[2]:
            raise Stale("staging, controls or policy changed since evaluation")
        if candidate[2]!="READY":
            raise Blocked("candidate failed validation or source reconciliation")
        if conn.execute("SELECT COUNT(*) FROM candidate_blocking_reasons WHERE snapshot_seq=?",
                        [snapshot_seq]).fetchone()[0] or conn.execute(
                            "SELECT COUNT(*) FROM quarantine_records WHERE snapshot_seq=?",
                            [snapshot_seq]).fetchone()[0]:
            raise Blocked("candidate has unresolved blocking evidence")
        rows = conn.execute(f"SELECT {METRICS} FROM candidate_order_metrics "
                            "WHERE snapshot_seq=? ORDER BY order_id",[snapshot_seq]).fetchall()
        if not rows or digest(rows)!=candidate[3]:
            raise PublicationError("candidate metrics failed integrity check")
        active = head(conn)
        # If acknowledgment was lost after commit, retrying an already active
        # candidate is a no-op, even if the original expected_version is stale.
        active_candidate = conn.execute("SELECT snapshot_seq FROM publication_versions WHERE version=?",
                                        [active]).fetchone()
        if active_candidate and active_candidate[0]==snapshot_seq:
            live = conn.execute(f"SELECT {METRICS} FROM published_order_metrics ORDER BY order_id").fetchall()
            if live!=rows:
                raise PublicationError("live projection differs from active candidate")
            return active
        _require_head(conn, expected_version)
        return _install_version(conn,expected_version,snapshot_seq,rows,"PUBLISH",None,
                                "READY candidate",failure_hook)

def restore(conn, engine, target_version, expected_version, reason, failure_hook=None):
    """Explicit recovery to a known-good historical version; creates a new version.

    Requires an operator-provided reason and current head; this does not make the
    current ingestion batch READY. Restore is intentionally not auto-triggered.
    """
    if not isinstance(reason,str) or not reason.strip():
        raise ValueError("restore reason required")
    with transaction(conn,engine):
        _require_head(conn,expected_version)
        known = conn.execute("SELECT snapshot_seq FROM publication_versions WHERE version=?",
                             [target_version]).fetchone()
        if not known:
            raise Stale("historical version not found")
        rows = conn.execute(f"SELECT {METRICS} FROM version_order_metrics "
                            "WHERE version=? ORDER BY order_id",[target_version]).fetchall()
        sealed = conn.execute("SELECT metrics_digest,readiness FROM publication_candidates WHERE snapshot_seq=?",
                              [known[0]]).fetchone()
        if not rows or not sealed or sealed[1]!="READY" or digest(rows)!=sealed[0]:
            raise PublicationError("historical version failed integrity check")
        return _install_version(conn,expected_version,known[0],rows,"RESTORE",target_version,
                                reason.strip(),failure_hook)

def request_replay(conn, engine, request_id, snapshot_seq, entity, ingest_id, requested_by, reason):
    """Append an idempotent request. M1.4 owns executing the source event replay."""
    if not all(isinstance(x,str) and x.strip() for x in (request_id,requested_by,reason)):
        raise ValueError("request id, requester and reason required")
    payload = (snapshot_seq,entity,ingest_id,requested_by,reason)
    with transaction(conn,engine):
        existing = conn.execute("SELECT snapshot_seq,entity,ingest_id,requested_by,reason "
                                "FROM replay_requests WHERE request_id=?",[request_id]).fetchone()
        if existing:
            if existing!=payload:
                raise Stale("replay request id reused with different contents")
            return request_id
        if not conn.execute("SELECT 1 FROM quarantine_records WHERE snapshot_seq=? "
                            "AND entity=? AND ingest_id=?",[snapshot_seq,entity,ingest_id]).fetchone():
            raise ValueError("quarantine record not found")
        conn.execute("INSERT INTO replay_requests VALUES (?,?,?,?,?,?,?)",[request_id,*payload,now()])
        return request_id
