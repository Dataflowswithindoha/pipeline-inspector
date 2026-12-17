"""Structured pipeline results."""
from dataclasses import dataclass

@dataclass(frozen=True)
class BatchResult:
    batch_id: str
    snapshot_seq: int
    readiness: str
    input_digest: str
    duplicate: bool = False

@dataclass(frozen=True)
class RunResult:
    batch: BatchResult
    published_version: int | None
