import re
from dataclasses import dataclass, field
from decimal import Decimal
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
    # Plus petite et plus grande valeur numérique par colonne, sur tout l'échantillon : une
    # valeur aberrante isolée ne doit pas échapper au repérage (F-14).
    observed_ranges: dict[str, tuple[float, float]] = field(default_factory=dict)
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
_PLAIN_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")


def context_from_samples(
    tables: dict[str, Any], dialect: str = "postgres", files: dict[str, bytes] | None = None
) -> FixContext:
    """Colonnes et valeurs (texte, bornées) des échantillons du run en échec."""
    columns: list[str] = []
    values: dict[str, tuple[str, ...]] = {}
    ranges: dict[str, tuple[float, float]] = {}
    for table in tables.values():
        names, rows = list(table.columns), table.rows
        columns.extend(names)
        for index, name in enumerate(names):
            texts = [
                str(row[index]) for row in rows[:MAX_OBSERVED_VALUES] if isinstance(row[index], str)
            ]
            if texts:
                values[name] = tuple(texts)
            figures = [
                float(value)
                for row in rows
                if isinstance(value := row[index], int | float | Decimal)
                and not isinstance(value, bool)
            ]
            if texts and not figures and all(_PLAIN_NUMBER.match(t) for t in texts):
                # Nombres reçus en texte (zone d'atterrissage) : leur plage compte aussi.
                figures = [float(t) for t in texts]
            if figures:
                low, high = min(figures), max(figures)
                if name in ranges:
                    low, high = min(low, ranges[name][0]), max(high, ranges[name][1])
                ranges[name] = (low, high)
    return FixContext(
        dialect=dialect,
        observed_columns=tuple(columns),
        observed_values=values,
        observed_ranges=ranges,
        files=dict(files or {}),
    )
