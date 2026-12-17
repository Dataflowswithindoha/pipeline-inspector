"""Installed, file-backed orchestration API. Single writer per database."""
from contextlib import contextmanager
import json
from pathlib import Path
from .config import Config
from .database import connect, initialize, require_schema, transaction, select_dicts, METRICS
from .exceptions import InspectorError, Stale
from .ingestion import apply_batch
from .models import RunResult
from .publication import publish, head
from .recovery import restore, request_replay
from .quarantine import inspect as inspect_quarantine
from .validation import accountability, findings, decisions
from .reconciliation import evaluate, orders

class PipelineInspector:
    def __init__(self, config: Config):
        self.config = config

    def init(self):
        if self.config.database.exists():
            raise InspectorError("database path already exists; refusing to overwrite")
        conn = connect(self.config.database, self.config.engine)
        try:
            initialize(conn,self.config.engine)
        finally:
            conn.close()

    @contextmanager
    def _connection(self):
        if not self.config.database.is_file():
            raise InspectorError("database missing; initialize it first")
        conn = connect(self.config.database,self.config.engine)
        try:
            require_schema(conn)
            yield conn
        finally:
            conn.close()

    def apply(self, envelope):
        with self._connection() as conn:
            return apply_batch(conn,self.config.engine,envelope)

    def publish(self, sequence, expected_version):
        with self._connection() as conn:
            if not conn.execute("SELECT 1 FROM ingestion_batches WHERE snapshot_seq=?",[sequence]).fetchone():
                raise Stale("snapshot is not in the managed ingestion journal")
            return publish(conn,self.config.engine,sequence,expected_version)

    def run(self, envelope, expected_version):
        """Apply then promote READY data; if promotion fails the candidate remains."""
        batch = self.apply(envelope)
        version = None
        if batch.readiness=="READY":
            version = self.publish(batch.snapshot_seq,expected_version)
        return RunResult(batch,version)

    def status(self):
        with self._connection() as conn, transaction(conn,self.config.engine):
            batch = select_dicts(conn,"SELECT batch_id,snapshot_seq,mode,readiness,input_digest,applied_at FROM ingestion_batches ORDER BY snapshot_seq DESC LIMIT 1")
            summary = None
            reasons = []
            if batch:
                seq=batch[0]["snapshot_seq"]
                row=conn.execute("SELECT summary_json FROM publication_candidates WHERE snapshot_seq=?",[seq]).fetchone()
                summary=json.loads(row[0])
                reasons=[r[0] for r in conn.execute("SELECT rule_code FROM candidate_blocking_reasons WHERE snapshot_seq=? ORDER BY rule_code",[seq]).fetchall()]
            return {"active_version":head(conn),"latest_batch":batch[0] if batch else None,
                    "summary":summary,"blocking_reasons":reasons}

    def validate(self, detailed=False):
        with self._connection() as conn, transaction(conn,self.config.engine):
            result={"accountability":accountability(conn),"findings":findings(conn)}
            if detailed:
                result["decisions"]=decisions(conn)
            return result

    def reconcile(self):
        with self._connection() as conn, transaction(conn,self.config.engine):
            summary,reasons=evaluate(conn)
            return {"summary":summary,"blocking_reasons":reasons,"orders":orders(conn)}

    def quarantine(self, sequence, include_payload=False):
        with self._connection() as conn, transaction(conn,self.config.engine):
            if not conn.execute("SELECT 1 FROM publication_candidates WHERE snapshot_seq=?",[sequence]).fetchone():
                raise Stale("snapshot not found")
            return inspect_quarantine(conn,sequence,include_payload)

    def published(self):
        with self._connection() as conn, transaction(conn,self.config.engine):
            return {"active_version":head(conn),"metrics":select_dicts(conn,f"SELECT {METRICS} FROM published_order_metrics ORDER BY order_id")}

    def restore(self, target_version, expected_version, reason):
        with self._connection() as conn:
            return restore(conn,self.config.engine,target_version,expected_version,reason)

    def request_replay(self, request_id, sequence, entity, ingest_id, requested_by, reason):
        with self._connection() as conn:
            return request_replay(conn,self.config.engine,request_id,sequence,entity,ingest_id,requested_by,reason)
