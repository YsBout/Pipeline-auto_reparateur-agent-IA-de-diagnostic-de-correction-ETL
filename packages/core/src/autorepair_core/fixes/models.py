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
    # Valeurs textuelles observées par colonne (échantillon borné), pour lever les ambiguïtés.
    observed_values: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Premiers octets des fichiers lus par le run (nom -> contenu brut), pour l'encodage.
    files: dict[str, bytes] = field(default_factory=dict)


@dataclass(frozen=True)
class FixProposal:
    # Règle du catalogue ; None pour un correctif généré par le LLM.
    rule_id: str | None
    form: FixForm
    summary: str
    changes: tuple[FileChange, ...]
    confidence: float
    notes: tuple[str, ...] = ()
    parameters: dict[str, Any] = field(default_factory=dict)

    @property
    def diff(self) -> str:
        return "".join(change.diff() for change in self.changes)


MAX_OBSERVED_VALUES = 200


def context_from_samples(
    tables: dict[str, Any], dialect: str = "postgres", files: dict[str, bytes] | None = None
) -> FixContext:
    """Colonnes et valeurs (texte, bornées) des échantillons du run en échec."""
    columns: list[str] = []
    values: dict[str, tuple[str, ...]] = {}
    for table in tables.values():
        names, rows = list(table.columns), table.rows
        columns.extend(names)
        for index, name in enumerate(names):
            texts = [
                str(row[index]) for row in rows[:MAX_OBSERVED_VALUES] if isinstance(row[index], str)
            ]
            if texts:
                values[name] = tuple(texts)
    return FixContext(
        dialect=dialect,
        observed_columns=tuple(columns),
        observed_values=values,
        files=dict(files or {}),
    )
