"""Explicit configuration; no implicit file creation on normal operations."""
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class Config:
    database: Path
    engine: str = "sqlite"

    def __post_init__(self):
        object.__setattr__(self, "database", Path(self.database))
        if self.engine not in {"sqlite", "duckdb"}:
            raise ValueError("engine must be sqlite or duckdb")
