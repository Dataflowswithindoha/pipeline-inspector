"""Persistent quarantine evidence; callers control the enclosing transaction."""
from .database import encode, insert_many, select_dicts
from .exceptions import PublicationError
from .validation import findings

def persist(conn, snapshot_seq, raw, summary, timestamp):
    q = conn.execute("SELECT entity,ingest_id,business_id FROM record_decisions "
                     "WHERE disposition='QUARANTINED' ORDER BY entity,ingest_id").fetchall()
    qkeys = {(e,i) for e,i,_ in q}
    if len(qkeys) != len(q) or len(q) != summary["quarantined_records"]:
        raise PublicationError("quarantine accounting does not reconcile")
    payloads = {(e,r["ingest_id"]):r for e,records in raw.items() for r in records}
    rules = [(r["entity"],r["ingest_id"],r["rule_code"]) for r in findings(conn)]
    if {(e,i) for e,i,_ in rules} != qkeys:
        raise PublicationError("quarantine reason coverage mismatch")
    insert_many(conn,"INSERT INTO quarantine_records VALUES (?,?,?,?,?,?)",
                [(snapshot_seq,e,i,b,encode(payloads[(e,i)]),timestamp) for e,i,b in q])
    insert_many(conn,"INSERT INTO quarantine_rule_findings VALUES (?,?,?,?)",
                [(snapshot_seq,e,i,rule) for e,i,rule in rules])

def inspect(conn, snapshot_seq, include_payload=False):
    cols = "snapshot_seq,entity,ingest_id,business_id,captured_at"
    if include_payload:
        cols += ",raw_payload_json"
    return {
        "records": select_dicts(conn,f"SELECT {cols} FROM quarantine_records WHERE snapshot_seq=? ORDER BY entity,ingest_id",[snapshot_seq]),
        "findings": select_dicts(conn,"SELECT * FROM quarantine_rule_findings WHERE snapshot_seq=? ORDER BY entity,ingest_id,rule_code",[snapshot_seq]),
    }
