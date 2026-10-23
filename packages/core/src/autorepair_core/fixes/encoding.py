"""Encodage des fichiers source (F-14) : détection sur l'échantillon brut et correctif de lecture.

La détection s'abstient dès qu'un doute existe : un fichier qui mêle UTF-8 et un autre encodage,
ou qui se lit avec des caractères de contrôle, n'admet aucune lecture unique juste. Changer
l'encodage déclaré produirait alors du texte altéré qui passe les tests.
"""

import re
from collections.abc import Callable

UTF8_NAMES = frozenset({"utf8", "utf-8", "utf_8"})
# Encodage Python -> nom PostgreSQL (option ENCODING de COPY). UTF-16 n'existe pas côté client.
POSTGRES_NAMES = {"cp1252": "WIN1252", "utf-8": "UTF8"}

_UTF8_SEQUENCE = re.compile(
    rb"[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
# `encoding="utf-8"` (open, pandas, csv) et `ENCODING 'UTF8'` (COPY PostgreSQL).
_PYTHON_LITERAL = re.compile(r"(?P<head>\bencoding\s*=\s*)(?P<q>['\"])(?P<name>[\w-]+)(?P=q)", re.I)
_SQL_LITERAL = re.compile(r"(?P<head>\bencoding\s+)(?P<q>')(?P<name>[\w-]+)(?P=q)", re.I)


# Encodage déclaré : (début, fin, ligne, "python" ou "sql").
Span = tuple[int, int, int, str]


def is_utf8(name: str) -> bool:
    return name.strip().lower() in UTF8_NAMES


def detect_encoding(data: bytes) -> str | None:
    """Encodage d'un échantillon qui n'est pas de l'UTF-8 valide ; None si UTF-8 ou incertain."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        candidate = "utf-16"
    else:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            return None
        if _UTF8_SEQUENCE.search(data):
            # Des séquences UTF-8 valides côtoient des octets isolés : fichier mélangé.
            return None
        candidate = "cp1252"
    try:
        text = data.decode(candidate)
    except UnicodeDecodeError:
        return None
    return None if _CONTROL.search(text) else candidate


def postgres_name(encoding: str) -> str | None:
    return POSTGRES_NAMES.get(encoding)


def literals(text: str) -> list[Span]:
    """Encodages UTF-8 déclarés dans le texte (Python ou option ENCODING de COPY)."""
    found: list[Span] = []
    for pattern, kind in ((_PYTHON_LITERAL, "python"), (_SQL_LITERAL, "sql")):
        for m in pattern.finditer(text):
            if is_utf8(m["name"]):
                line = text.count("\n", 0, m.start()) + 1
                found.append((m.start("name"), m.end("name"), line, kind))
    return sorted(found)


def replace_literals(text: str, spans: list[Span], encoding: str) -> str | None:
    """Remplace les encodages repérés ; None si l'un ne peut pas recevoir cet encodage."""
    out: list[str] = []
    last = 0
    for start, end, _line, kind in spans:
        name = encoding if kind == "python" else postgres_name(encoding)
        if name is None:
            return None
        out.extend([text[last:start], name])
        last = end
    out.append(text[last:])
    return "".join(out)


def only_encoding_changed(before: str, after: str, encoding: str) -> bool:
    """Vrai si `after` ne diffère de `before` que par des encodages déclarés, passés à `encoding`.
    Garantit que la preuve par décodage porte bien sur tout le correctif."""

    def normalized(text: str) -> tuple[str, list[tuple[str, str]]]:
        names: list[tuple[str, str]] = []

        def keeper(kind: str) -> Callable[[re.Match[str]], str]:
            def keep(m: re.Match[str]) -> str:
                names.append((kind, m["name"]))
                return f"{m['head']}{m['q']}?{m['q']}"

            return keep

        python_done = _PYTHON_LITERAL.sub(keeper("python"), text)
        return _SQL_LITERAL.sub(keeper("sql"), python_done), names

    shape_before, names_before = normalized(before)
    shape_after, names_after = normalized(after)
    if shape_before != shape_after or len(names_before) != len(names_after):
        return False
    # Le nom attendu dépend du contexte : `cp1252` pour Python, `WIN1252` pour COPY.
    expected = {"python": encoding.lower(), "sql": (postgres_name(encoding) or "").lower()}
    changed = [(b, a) for b, a in zip(names_before, names_after, strict=True) if b != a]
    return bool(changed) and all(
        is_utf8(old) and new.lower() == expected[kind] for (kind, old), (_, new) in changed
    )
