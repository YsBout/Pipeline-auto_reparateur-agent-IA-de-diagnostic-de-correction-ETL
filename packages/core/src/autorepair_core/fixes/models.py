from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from autorepair_core.fixes.workspace import FileChange


class FixForm(StrEnum):
    """Les trois formes de correctif (F-16)."""

    CODE = "code"
    MAPPING = "mapping"
    QUARANTINE = "quarantine"


@dataclass(frozen=True)
class FixContext:
    dialect: str = "postgres"
    # Colonnes réellement présentes dans la source, lues sur l'échantillon (F-07, F-12).
    observed_columns: tuple[str, ...] = ()


@dataclass(frozen=True)
class FixProposal:
    rule_id: str
    form: FixForm
    summary: str
    changes: tuple[FileChange, ...]
    confidence: float
    notes: tuple[str, ...] = ()
    parameters: dict[str, Any] = field(default_factory=dict)

    @property
    def diff(self) -> str:
        return "".join(change.diff() for change in self.changes)
