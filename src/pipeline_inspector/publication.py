"""Single-writer, versioned publication. Public operations own transactions."""
from .database import (ROOT, POLICY_VERSION, METRICS, ENTITIES, connect, initialize,
    transaction, now, encode, digest, inputs, select_dicts, insert_many as _insert_many)
from .exceptions import PublicationError, Blocked, Stale
from .reconciliation import evaluate
from .quarantine import persist

def head(conn):
    return conn.execute("SELECT active_version FROM publication_head WHERE singleton=1").fetchone()[0]

def _require_sequence(seq):
    if type(seq) is not int or seq <= 0:
        raise ValueError("snapshot_seq must be a positive integer")

def capture_candidate(conn, engine, snapshot_seq):
    """Capture a coherent snapshot; for managed sources use apply_batch instead."""
    _require_sequence(snapshot_seq)
    with transaction(conn, engine):
        return capture_in_transaction(conn, snapshot_seq)

def capture_in_transaction(conn, snapshot_seq):
    """Internal helper; caller must hold a transaction and ensure sequence identity."""
    _require_sequence(snapshot_seq)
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
    summary, reasons = evaluate(conn)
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
    persist(conn, snapshot_seq, raw, summary, timestamp)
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

