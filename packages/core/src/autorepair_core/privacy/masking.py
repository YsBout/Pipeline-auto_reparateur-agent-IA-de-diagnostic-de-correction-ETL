"""Masquage des données sensibles (F-12, chapitre 8).

Les valeurs sensibles sont remplacées par des jetons stables (`<EMAIL_1>`) : une même valeur
reçoit toujours le même jeton dans un envoi, ce qui garde les doublons et les jointures
lisibles par le modèle sans révéler la donnée. Les secrets (clés, mots de passe, jetons) sont
masqués à tous les niveaux d'envoi, même « échantillon brut ».
"""

import re
from collections.abc import Iterable
from typing import Any, Literal

PrivacyLevel = Literal["metadata", "masked", "raw"]

# Colonnes jugées sensibles d'après leur nom, en plus de celles marquées par le client.
_SENSITIVE_NAME = re.compile(
    r"(^|_)(e?mail|courriel|phone|tel(ephone)?|mobile|portable|nom|name|prenom|first_?name|"
    r"last_?name|surname|address|adresse|street|rue|iban|bic|ssn|nir|secu|birth|naissance|"
    r"dob|password|passwd|mot_?de_?passe|token|secret|card|carte|cvv|ip(_?address)?)($|_)",
    re.IGNORECASE,
)

_SECRET_PATTERNS = [
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}\b"),  # OpenAI, Stripe…
    re.compile(r"\bark_[0-9a-f]{12}_[A-Za-z0-9_-]{20,}\b"),  # nos clés d'API
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),  # GitHub
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),  # JWT
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"(?i)((?:password|passwd|pwd|secret|token|api[_-]?key)\s*[=:]\s*)(\S+)"),
    re.compile(r"(?i)(postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^\s:@/]+:[^\s@/]+@"),
]

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,4})?\b")),
    ("CARTE", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("NIR", re.compile(r"\b[12]\s?\d{2}\s?\d{2}\s?\d{2}\s?\d{3}\s?\d{3}(?:\s?\d{2})?\b")),
    (
        "TEL",
        re.compile(r"(?<![\w.])(?:\+\d{1,3}[\s.-]?(?:\(0\))?\d|0\d)(?:[\s.-]?\d{2}){4}(?![\w.])"),
    ),
    ("IP", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")),
]


def _luhn(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


def is_sensitive_column(name: str, marked: Iterable[str] = ()) -> bool:
    return name.lower() in {m.lower() for m in marked} or bool(_SENSITIVE_NAME.search(name))


class Masker:
    """Un masqueur par envoi : les jetons ne valent que pour cet envoi."""

    def __init__(self, marked_columns: Iterable[str] = ()) -> None:
        self._marked = {c.lower() for c in marked_columns}
        self._tokens: dict[tuple[str, str], str] = {}
        self._counts: dict[str, int] = {}

    def _token(self, kind: str, value: str) -> str:
        key = (kind, value)
        if key not in self._tokens:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            self._tokens[key] = f"<{kind}_{self._counts[kind]}>"
        return self._tokens[key]

    @property
    def replacements(self) -> int:
        return len(self._tokens)

    def secrets(self, text: str) -> str:
        """Secrets seuls : appliqué à tous les niveaux, échantillon brut compris."""
        for pattern in _SECRET_PATTERNS:
            if pattern.groups >= 2:
                text = pattern.sub(lambda m: m[1] + self._token("SECRET", m[2]), text)
            elif pattern.groups == 1:
                text = pattern.sub(lambda m: f"{m[1]} {self._token('SECRET', m[0])}", text)
            else:
                text = pattern.sub(lambda m: self._token("SECRET", m[0]), text)
        return text

    def text(self, text: str) -> str:
        text = self.secrets(text)
        for kind, pattern in _PATTERNS:

            def replace(match: re.Match[str], kind: str = kind) -> str:
                value = match[0]
                if kind == "CARTE" and not _luhn(re.sub(r"\D", "", value)):
                    return value
                return self._token(kind, value)

            text = pattern.sub(replace, text)
        return text

    def value(self, column: str, value: Any) -> Any:
        if value is None or isinstance(value, bool):
            return value
        if is_sensitive_column(column, self._marked):
            return self._token(column.upper()[:20], str(value))
        return self.text(value) if isinstance(value, str) else value


def describe_columns(columns: list[str], rows: list[list[Any]]) -> list[dict[str, Any]]:
    """Niveau « métadonnées seules » : statistiques de colonnes, aucune valeur."""
    stats = []
    for index, name in enumerate(columns):
        values = [row[index] for row in rows]
        present = [v for v in values if v is not None]
        stats.append(
            {
                "column": name,
                "types": sorted({type(v).__name__ for v in present}),
                "rows": len(values),
                "nulls": len(values) - len(present),
                "distinct": len({str(v) for v in present}),
                "max_length": max((len(str(v)) for v in present), default=0),
            }
        )
    return stats


def prepare_sample(
    tables: dict[str, tuple[list[str], list[list[Any]]]],
    level: PrivacyLevel,
    masker: Masker,
    *,
    max_rows: int = 20,
) -> dict[str, Any]:
    """Échantillon tel qu'il peut partir vers le modèle, selon le niveau d'envoi du profil."""
    prepared: dict[str, Any] = {}
    for name, (columns, rows) in tables.items():
        entry: dict[str, Any] = {"columns": describe_columns(columns, rows)}
        if level == "masked":
            entry["rows"] = [
                [masker.value(c, v) for c, v in zip(columns, row, strict=True)]
                for row in rows[:max_rows]
            ]
        elif level == "raw":
            entry["rows"] = [
                [masker.secrets(v) if isinstance(v, str) else v for v in row]
                for row in rows[:max_rows]
            ]
        prepared[name] = entry
    return prepared
