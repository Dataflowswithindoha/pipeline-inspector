"""Explicit restore and replay request lifecycle."""
from .database import METRICS, transaction, digest, now
from .exceptions import PublicationError, Stale
from .publication import _require_head, _install_version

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
    """Append an idempotent request. A later source correction batch can reference this request."""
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
