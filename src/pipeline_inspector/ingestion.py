"""Strict physical envelope, durable batch identity, and incremental corrections.

Semantic defects are passed to the original SQL rules. Physical/schema errors
reject the envelope before any changes. Source controls are independently
supplied in full at every committed source sequence.
"""
from datetime import datetime
from .database import ENTITIES, digest, encode, inputs, insert_many, now, transaction
from .exceptions import ContractError, Stale, PublicationError
from .models import BatchResult
from .publication import capture_in_transaction

FIELDS = {
    "customers": ("ingest_id","customer_id","customer_name","ingested_at"),
    "orders": ("ingest_id","order_id","customer_id","order_status","currency","ordered_at","ingested_at"),
    "order_items": ("ingest_id","line_id","order_id","quantity","unit_price_cents","ingested_at"),
    "payments": ("ingest_id","payment_id","order_id","amount_cents","ingested_at"),
    "refunds": ("ingest_id","refund_id","payment_id","amount_cents","ingested_at"),
}
CONTROL = ("order_id","expected_item_count","expected_gross_cents","expected_payment_count",
           "expected_paid_cents","expected_refund_count","expected_refunded_cents")

def _object(value, fields, where):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ContractError(f"{where}: exact fields required: {', '.join(fields)}")

def _array(value, where):
    if not isinstance(value, list):
        raise ContractError(f"{where}: expected array")
    return value

def _integer(value, where, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ContractError(f"{where}: expected integer in [{lo}, {hi}]")
    return value

def _text(value, where, limit=4096, nonempty=False):
    if not isinstance(value, str) or len(value) > limit or (nonempty and not value.strip()):
        raise ContractError(f"{where}: invalid string")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise ContractError(f"{where}: invalid Unicode") from exc
    return value

def _time(value, where):
    _text(value, where, 19)
    try:
        dt = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        if dt.strftime("%Y-%m-%d %H:%M:%S") != value:
            raise ValueError("noncanonical timestamp")
    except ValueError as exc:
        raise ContractError(f"{where}: expected UTC YYYY-MM-DD HH:MM:SS") from exc
    return value

def _row(entity, row):
    _object(row,FIELDS[entity],entity)
    for field,value in row.items():
        where=f"{entity}.{field}"
        if field == "ingest_id":
            _integer(value,where,1,2**31-1)
        elif field == "ingested_at":
            _time(value,where)
        elif value is None:
            continue
        elif field == "ordered_at":
            _time(value,where)
        elif field in {"customer_name","order_status","currency"}:
            _text(value,where)
        elif field.endswith("_cents"):
            _integer(value,where,-10**12,10**12)
        elif field == "quantity":
            _integer(value,where,-10**6,10**6)
        else:
            _integer(value,where,-2**31,2**31-1)
    return dict(row)

def _keyed(rows, field, where):
    seen = set()
    for row in rows:
        val = row[field]
        if val in seen:
            raise ContractError(f"{where}: duplicate {field} {val}")
        seen.add(val)
    return sorted(rows, key=lambda r:r[field])

def normalize(envelope):
    base = ("batch_id","sequence","expected_previous_sequence","mode","upserts","deletes","controls")
    if not isinstance(envelope,dict) or set(envelope)-set(base)-{"replay_request_id"} or not set(base)<=set(envelope):
        raise ContractError("batch requires batch_id, sequence, expected_previous_sequence, mode, upserts, deletes, controls; replay_request_id optional")
    batch_id = _text(envelope["batch_id"],"batch_id",128,True)
    seq = _integer(envelope["sequence"],"sequence",1,2**63-1)
    prev = _integer(envelope["expected_previous_sequence"],"expected_previous_sequence",0,2**63-2)
    if seq != prev+1:
        raise ContractError("sequence must equal expected_previous_sequence + 1")
    mode = envelope["mode"]
    if mode not in ("FULL","INCREMENTAL") or (prev==0 and mode!="FULL"):
        raise ContractError("first batch must be FULL; later mode FULL or INCREMENTAL")
    up, de = envelope["upserts"],envelope["deletes"]
    if not isinstance(up,dict) or not isinstance(de,dict) or (set(up)|set(de))-set(ENTITIES):
        raise ContractError("upserts/deletes must map known entities to arrays")
    if mode=="FULL" and set(up)!=set(ENTITIES):
        raise ContractError("FULL requires all five entity arrays, including empty arrays")
    rows, deletes = {}, {}
    for e in ENTITIES:
        rows[e] = _keyed([_row(e,r) for r in _array(up.get(e,[]),e)],"ingest_id",e)
        ids = [_integer(i,e+".delete",1,2**31-1) for i in _array(de.get(e,[]),e+".delete")]
        if len(ids)!=len(set(ids)) or set(ids)&{r["ingest_id"] for r in rows[e]}:
            raise ContractError(f"{e}: duplicate or overlapping delete")
        if mode=="FULL" and ids:
            raise ContractError("FULL replaces all raw rows; explicit deletes not allowed")
        deletes[e] = sorted(ids)
    controls = []
    for row in _array(envelope["controls"],"controls"):
        _object(row,CONTROL,"control")
        for f,v in row.items():
            lo = 1 if f in {"order_id","expected_item_count"} else 0
            _integer(v,f,lo,10**12 if f.endswith("_cents") else 2**31-1)
        controls.append(dict(row))
    controls = _keyed(controls,"order_id","controls")
    request = envelope.get("replay_request_id")
    if request is not None:
        _text(request,"replay_request_id",128,True)
        if mode != "INCREMENTAL":
            raise ContractError("replay requires an INCREMENTAL correction batch")
    return {"batch_id":batch_id,"sequence":seq,"expected_previous_sequence":prev,
            "mode":mode,"upserts":rows,"deletes":deletes,"controls":controls,
            "replay_request_id":request}

def _check_replay(conn, batch, previous):
    req = batch["replay_request_id"]
    if req is None:
        return
    row = conn.execute("SELECT snapshot_seq,entity,ingest_id FROM replay_requests WHERE request_id=?",[req]).fetchone()
    if row is None or row[0]!=previous:
        raise Stale("replay request must reference the latest committed candidate")
    if conn.execute("SELECT 1 FROM replay_attempts WHERE request_id=?",[req]).fetchone():
        raise Stale("request already has a committed attempt")
    _,e,i = row
    if i not in batch["deletes"][e] and i not in {r["ingest_id"] for r in batch["upserts"][e]}:
        raise ContractError("replay correction must explicitly update or delete its quarantined occurrence")

def apply_batch(conn, engine, envelope, failure_hook=None):
    """Atomically apply source deltas, capture candidate, and advance the journal.

    Same normalized batch ID/payload retries return previous acknowledgment.
    BLOCKED is a committed result, not a transaction failure.
    """
    batch = normalize(envelope)
    bid,seq,prev = batch["batch_id"],batch["sequence"],batch["expected_previous_sequence"]
    envelope_hash = digest(batch)
    with transaction(conn,engine):
        old = conn.execute("SELECT snapshot_seq,envelope_digest,input_digest,readiness "
                           "FROM ingestion_batches WHERE batch_id=?",[bid]).fetchone()
        if old:
            if old[1]!=envelope_hash:
                raise Stale("batch ID reused with different contents")
            return BatchResult(bid,old[0],old[3],old[2],True)
        latest = conn.execute("SELECT snapshot_seq,input_digest FROM ingestion_batches ORDER BY snapshot_seq DESC LIMIT 1").fetchone()
        current = latest[0] if latest else 0
        if current != prev:
            raise Stale(f"source sequence is {current}; expected {prev}")
        if latest and inputs(conn)[2]!=latest[1]:
            raise Stale("landing data differs from last committed journal; investigate out-of-band changes")
        candidate_head = conn.execute("SELECT COALESCE(MAX(snapshot_seq),0) FROM publication_candidates").fetchone()[0]
        if candidate_head != current:
            raise Stale("candidate sequence does not agree with managed ingestion journal")
        if not latest:
            raw,controls,_ = inputs(conn)
            if any(raw.values()) or controls:
                raise Stale("first managed batch requires empty landing and controls")
        _check_replay(conn,batch,current)
        for entity in ENTITIES:
            table = f"raw_{entity}"
            if batch["mode"]=="FULL":
                conn.execute(f"DELETE FROM {table}")
            else:
                for i in batch["deletes"][entity]:
                    if not conn.execute(f"SELECT 1 FROM {table} WHERE ingest_id=?",[i]).fetchone():
                        raise ContractError(f"{entity}: cannot delete absent ingest_id {i}")
                    conn.execute(f"DELETE FROM {table} WHERE ingest_id=?",[i])
                for row in batch["upserts"][entity]:
                    conn.execute(f"DELETE FROM {table} WHERE ingest_id=?",[row["ingest_id"]])
            fields = FIELDS[entity]
            insert_many(conn,f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",
                        [tuple(row[f] for f in fields) for row in batch["upserts"][entity]])
        conn.execute("DELETE FROM source_order_control")
        insert_many(conn,"INSERT INTO source_order_control VALUES (?,?,?,?,?,?,?)",
                    [tuple(row[f] for f in CONTROL) for row in batch["controls"]])
        if failure_hook:
            failure_hook("after_landing")
        readiness=capture_in_transaction(conn,seq)
        input_hash=conn.execute("SELECT input_digest FROM publication_candidates WHERE snapshot_seq=?",[seq]).fetchone()[0]
        conn.execute("INSERT INTO ingestion_batches VALUES (?,?,?,?,?,?,?,?,?)",
                     [bid,seq,prev,batch["mode"],envelope_hash,encode(batch),input_hash,readiness,now()])
        if batch["replay_request_id"] is not None:
            conn.execute("INSERT INTO replay_attempts VALUES (?,?,?,?)",
                         [batch["replay_request_id"],bid,seq,now()])
        if failure_hook:
            failure_hook("before_commit")
        return BatchResult(bid,seq,readiness,input_hash)
