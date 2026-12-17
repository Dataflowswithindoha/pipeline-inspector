"""SQL resources, connections, schema setup and transaction boundaries."""
from contextlib import contextmanager
from datetime import datetime, date, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from .exceptions import InspectorError

ROOT = Path(__file__).resolve().parent
SQL_DIR = ROOT / "sql"
SCHEMA_VERSION = 1
POLICY_VERSION = "m1.5-reference-v1"
ENTITIES = ("customers", "orders", "order_items", "payments", "refunds")
METRICS = "order_id,customer_id,currency,gross_cents,paid_cents,refunded_cents"
SCHEMA_FILES = ("01_schema.sql", "04_record_validation.sql", "05_reconciliation.sql",
                "06_publication_schema.sql", "07_ingestion_schema.sql")

def connect(path, engine="duckdb"):
    if engine == "sqlite":
        conn = sqlite3.connect(str(path), isolation_level=None, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn
    if engine == "duckdb":
        try:
            import duckdb
        except ImportError as exc:
            raise InspectorError("DuckDB unavailable; install pipeline-inspector[duckdb]") from exc
        return duckdb.connect(str(path))
    raise ValueError("unsupported engine")

@contextmanager
def transaction(conn, engine):
    conn.execute("BEGIN IMMEDIATE" if engine == "sqlite" else "BEGIN TRANSACTION")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            # Preserve the original failure; the caller closes this connection.
            pass
        raise

def initialize(conn, engine):
    """Initialize a fresh database, atomically, without silently migrating."""
    sql = "\n".join((SQL_DIR / name).read_text(encoding="utf-8") for name in SCHEMA_FILES)
    if engine == "sqlite":
        try:
            conn.executescript("BEGIN IMMEDIATE;\n" + sql + "\nCOMMIT;")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    else:
        with transaction(conn, engine):
            conn.execute(sql)

def require_schema(conn):
    try:
        row = conn.execute("SELECT version FROM inspector_schema WHERE singleton=1").fetchone()
    except Exception as exc:
        raise InspectorError("Not an initialized 0.1 database; use init on a new path") from exc
    if row != (SCHEMA_VERSION,):
        raise InspectorError("Unsupported database schema; migration is not automatic")

def now():
    return datetime.now(timezone.utc).isoformat()

def _json_default(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"Unsupported fingerprint value: {type(value).__name__}")

def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False, default=_json_default)

def digest(obj):
    return sha256(encode(obj).encode("utf-8")).hexdigest()

def select_dicts(conn, query, params=None):
    cur = conn.execute(query, params or [])
    columns = [d[0] for d in cur.description]
    return [dict(zip(columns, row)) for row in cur.fetchall()]

def inputs(conn):
    raw = {entity: select_dicts(conn, f"SELECT * FROM raw_{entity} ORDER BY ingest_id")
           for entity in ENTITIES}
    controls = select_dicts(conn, "SELECT * FROM source_order_control ORDER BY order_id")
    return raw, controls, digest({"policy": POLICY_VERSION, "raw": raw, "controls": controls})

def insert_many(conn, sql, rows):
    if rows:
        conn.executemany(sql, rows)
