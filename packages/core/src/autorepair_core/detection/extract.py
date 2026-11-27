"""Extraction du message d'erreur, de la trace et du jeu de données depuis les logs (F-09).

Reconnaît les traces Python, les erreurs PostgreSQL et dbt, et les préfixes des logs Airflow.
L'extraction est déterministe : aucun appel au LLM.
"""

import hashlib
import re
from dataclasses import dataclass

_TRACEBACK_START = "Traceback (most recent call last):"
_EXCEPTION_LINE = re.compile(
    r"^(?P<type>[A-Za-z_][\w.]*(?:Error|Exception|Exit|Fault|Failure))(?::\s*(?P<msg>.*))?$"
    # Nom qualifié suivi d'un message : psycopg.errors.CharacterNotInRepertoire: …
    r"|^(?P<qualified>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+):\s*(?P<qmsg>.*)$"
)

# Préfixes de lignes de logs : horodatage, niveau, fichier source (Airflow, logging).
_LOG_PREFIX = re.compile(
    r"^\s*(?:\[[^\]]*\]\s*)*"  # [2026-10-23 10:00:00,123]
    r"(?:\d{4}-\d{2}-\d{2}[T ][\d:.,]+\S*\s+)?"  # 2026-10-23T10:00:00.123Z
    r"(?:\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\s+)?"  # 12:00:02 (dbt)
    r"(?:\{[^}]*\}\s*)?"  # {taskinstance.py:1234}
    r"(?:(?:ERROR|CRITICAL|FATAL|WARNING|INFO)\s*(?:-|:)\s*)?"
)
_PG_ERROR = re.compile(r"^(?:psql:\S*\s+)?ERROR:\s+(?P<msg>.+)$")
_DBT_ERROR = re.compile(
    r"^(?P<kind>Database|Compilation|Runtime) Error in (?:model|seed|snapshot|test) "
    r"(?P<model>[\w.]+)"
)

# Message d'un opérateur qui ne fait qu'enrober l'échec de sa commande (BashOperator…) :
# la vraie cause est plus haut dans les logs.
_WRAPPER_FAILURE = re.compile(
    r"Bash command failed|returned a non-zero exit code|Command exited with return code",
    re.IGNORECASE,
)
_DBT_ENCOUNTERED = re.compile(r"^Encountered an error:?\s*$")
_CAUSE_LINE = re.compile(r"^(?:ERREUR|ERROR|FATAL|fatal|Error|error)\b\s*[:\-]?\s*\S")
_AIRFLOW_NOISE = re.compile(
    r"Task failed with exception|Command exited with return code|Marking task as|"
    r"Failure caused by|Bash command failed",
    re.IGNORECASE,
)

_DATASET_PATTERNS = [
    re.compile(r'column "[^"]+" of relation "(?P<name>[\w.]+)"'),
    re.compile(r'relation "(?P<name>[\w.]+)"'),
    re.compile(r"Table '(?P<name>[\w.]+)' doesn't exist"),
    re.compile(r'table "(?P<name>[\w.]+)"', re.IGNORECASE),
    re.compile(r"no such table: (?P<name>[\w.]+)"),
]

MAX_MESSAGE_LENGTH = 4_000
MAX_TRACEBACK_LENGTH = 20_000


@dataclass(frozen=True)
class ExtractedError:
    error_type: str | None
    message: str
    traceback: str | None
    dataset: str | None


def _strip_prefix(line: str) -> str:
    """Retire les préfixes empilés : Airflow enveloppe les logs de dbt, qui ont les leurs."""
    for _ in range(5):
        stripped = _LOG_PREFIX.sub("", line, count=1)
        if stripped == line:
            break
        line = stripped
    return line.rstrip()


def _last_python_exception(lines: list[str]) -> tuple[str, str, str] | None:
    """(type, message, trace) de la dernière trace Python des logs."""
    starts = [i for i, line in enumerate(lines) if line.strip() == _TRACEBACK_START]
    if not starts:
        return None
    start = starts[-1]
    for end in range(start + 1, len(lines)):
        stripped = lines[end].strip()
        if not lines[end].startswith((" ", "\t")) and (match := _EXCEPTION_LINE.match(stripped)):
            trace = "\n".join(lines[start : end + 1])
            if match["qualified"]:
                return match["qualified"], match["qmsg"].strip(), trace
            return match["type"], (match["msg"] or "").strip(), trace
    return None


def _cause_before(lines: list[str]) -> tuple[str | None, str] | None:
    """(type, message) de la vraie cause quand l'opérateur n'a remonté qu'un échec générique :
    bloc « Encountered an error » de dbt, sinon dernière ligne d'erreur explicite."""
    for index in range(len(lines) - 1, -1, -1):
        if _DBT_ENCOUNTERED.match(lines[index].strip()):
            details = [ln.strip() for ln in lines[index + 1 :] if ln.strip()][:2]
            if details:
                return "dbt.RuntimeError", " : ".join(details)
    for line in reversed(lines):
        text = line.strip()
        if _CAUSE_LINE.match(text) and not _AIRFLOW_NOISE.search(text):
            return None, text
    return None


def _dataset_from(message: str) -> str | None:
    for pattern in _DATASET_PATTERNS:
        if match := pattern.search(message):
            return match["name"]
    return None


def extract(
    *,
    logs: str | None,
    error_type: str | None = None,
    error_message: str | None = None,
    traceback: str | None = None,
    dataset: str | None = None,
) -> ExtractedError:
    """Les champs fournis explicitement par l'événement priment sur ce qu'on lit dans les logs."""
    lines = [_strip_prefix(line) for line in (logs or "").splitlines()]
    found_type: str | None = None
    found_message: str | None = None
    found_trace: str | None = None

    if (python := _last_python_exception(lines)) is not None:
        found_type, found_message, found_trace = python
        if _WRAPPER_FAILURE.search(found_message):
            starts = [i for i, line in enumerate(lines) if line.strip() == _TRACEBACK_START]
            if (cause := _cause_before(lines[: starts[-1]])) is not None:
                found_type = cause[0] or found_type
                found_message = cause[1]

    for index, line in enumerate(lines):
        if match := _DBT_ERROR.match(line.strip()):
            details = next((ln.strip() for ln in lines[index + 1 :] if ln.strip()), "")
            found_type = f"dbt.{match['kind']}Error"
            found_message = details or line.strip()
            dataset = dataset or match["model"]
            break

    if found_message is None:
        for line in reversed(lines):
            if match := _PG_ERROR.match(line.strip()):
                found_type, found_message = "PostgresError", match["msg"]
                break

    if found_message is None:
        found_message = next(
            (ln.strip() for ln in reversed(lines) if "error" in ln.lower()),
            next((ln.strip() for ln in reversed(lines) if ln.strip()), None),
        )

    message = (error_message or found_message or "échec sans message d'erreur").strip()
    trace = traceback or found_trace
    return ExtractedError(
        error_type=error_type or found_type,
        message=message[:MAX_MESSAGE_LENGTH],
        traceback=trace[-MAX_TRACEBACK_LENGTH:] if trace else None,
        dataset=dataset or _dataset_from(message),
    )


_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_TIMESTAMP = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+(?:Z|[+-]\d{2}:?\d{2})?)?\b")
_HEX = re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{16,}\b", re.I)
_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")
_QUOTED = re.compile(r"(?P<q>['\"])(?P<v>.*?)(?P=q)")
_IDENTIFIER = re.compile(r"^[A-Za-z_][\w.]*$")
_SPACES = re.compile(r"\s+")


def normalize_message(message: str) -> str:
    """Retire les valeurs variables (dates, nombres, identifiants…) d'un message d'erreur.

    Les noms entre guillemets qui ressemblent à des identifiants (colonnes, tables) sont
    conservés : ils caractérisent la panne. Les autres littéraux deviennent `<v>`.
    """

    def quoted(match: re.Match[str]) -> str:
        value = match["v"]
        return match[0] if _IDENTIFIER.match(value) else f"{match['q']}<v>{match['q']}"

    text = _QUOTED.sub(quoted, message)
    text = _UUID.sub("<uuid>", text)
    text = _TIMESTAMP.sub("<date>", text)
    text = _HEX.sub("<hex>", text)
    text = _NUMBER.sub("<n>", text)
    return _SPACES.sub(" ", text).strip()


def detection_signature(error: ExtractedError, task_id: str | None) -> str:
    material = "|".join([error.error_type or "", task_id or "", normalize_message(error.message)])
    return hashlib.sha256(material.encode()).hexdigest()[:32]
