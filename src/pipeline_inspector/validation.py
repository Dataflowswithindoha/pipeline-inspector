"""Read SQL validation results without reimplementing business rules."""
from .database import select_dicts

def accountability(conn):
    return select_dicts(conn, "SELECT * FROM record_accountability ORDER BY entity")

def findings(conn):
    return select_dicts(conn, "SELECT * FROM record_rule_findings ORDER BY entity,ingest_id,rule_code")

def decisions(conn):
    return select_dicts(conn, "SELECT * FROM record_decisions ORDER BY entity,ingest_id")
