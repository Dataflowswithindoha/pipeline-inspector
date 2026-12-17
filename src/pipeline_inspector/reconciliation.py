"""Source-to-target reconciliation and readiness interface."""
from .database import select_dicts
from .exceptions import PublicationError

def evaluate(conn):
    summary = select_dicts(conn, "SELECT * FROM reconciliation_summary")[0]
    reasons = [r[0] for r in conn.execute(
        "SELECT rule_code FROM readiness_reasons ORDER BY rule_code").fetchall()]
    if (summary["readiness"] == "READY") != (not reasons):
        raise PublicationError("readiness and blocking reasons disagree")
    return summary, reasons

def orders(conn):
    return select_dicts(conn, "SELECT * FROM order_reconciliation ORDER BY order_id")
