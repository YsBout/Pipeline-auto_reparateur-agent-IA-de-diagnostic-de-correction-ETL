"""Analyse statique d'un correctif avant toute exécution (garde-fou du chapitre 4).

Refus d'un correctif qui toucherait au réseau, au système de fichiers hors de son dossier,
à des sous-processus ou à des secrets, ou qui écrirait au lieu de lire. Appliquée à tout
correctif généré par le LLM, avant la sandbox.
"""

import ast
import re
from pathlib import PurePosixPath

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from autorepair_core.fixes.sql import mask_jinja
from autorepair_core.fixes.workspace import FileChange

ALLOWED_SUFFIXES = (".sql", ".py", ".yml", ".yaml")
FORBIDDEN_FILES = {"profiles.yml", "profiles.yaml", "dbt_project.yml", ".env"}
_ALLOWED_JINJA = re.compile(
    r"^\{\{\s*(ref|source|config)\s*\(.*\)\s*\}\}$|^\{\{\s*this\s*\}\}$", re.DOTALL
)
_JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.DOTALL)
_DANGEROUS_SQL_FUNCTIONS = {
    "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "lo_import", "lo_export", "dblink",
    "dblink_exec", "http_get", "http_post", "pg_sleep", "pg_terminate_backend", "set_config",
    "current_setting", "read_csv", "read_csv_auto", "read_parquet", "read_json", "read_text",
    "read_blob", "system", "getenv",
}  # fmt: skip
_READ_ONLY_ROOTS = (exp.Select, exp.Union, exp.Except, exp.Intersect)
_FORBIDDEN_IMPORTS = {
    "os", "sys", "subprocess", "socket", "shutil", "pathlib", "ctypes", "importlib", "pickle",
    "marshal", "requests", "httpx", "urllib", "urllib3", "http", "ftplib", "smtplib", "paramiko",
    "boto3", "multiprocessing", "threading", "asyncio", "pty", "signal",
}  # fmt: skip
_FORBIDDEN_CALLS = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "open",
    "input",
    "breakpoint",
    "globals",
    "vars",
}


class StaticCheckError(Exception):
    pass


def check_path(path: str) -> None:
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or any(p.startswith(".") for p in pure.parts):
        raise StaticCheckError(f"chemin interdit : {path}")
    if pure.name in FORBIDDEN_FILES:
        raise StaticCheckError(f"fichier de configuration protégé : {path}")
    if not path.endswith(ALLOWED_SUFFIXES):
        raise StaticCheckError(f"type de fichier non autorisé : {path}")


def check_sql(text: str) -> None:
    for block in _JINJA.findall(text):
        if not _ALLOWED_JINJA.match(block):
            raise StaticCheckError(f"Jinja non autorisé : {block[:60]}")
    try:
        statements = [s for s in sqlglot.parse(mask_jinja(text), read="postgres") if s is not None]
    except SqlglotError as exc:
        raise StaticCheckError("SQL illisible") from exc
    if len(statements) != 1:
        raise StaticCheckError("une seule requête attendue")
    [tree] = statements
    if not isinstance(tree, _READ_ONLY_ROOTS):
        raise StaticCheckError(f"seules les lectures sont permises ({type(tree).__name__})")
    for node in tree.walk():
        if isinstance(
            node,
            exp.Command | exp.Insert | exp.Update | exp.Delete | exp.Create | exp.Drop | exp.Copy,
        ):
            raise StaticCheckError("écriture ou commande dans la requête")
        if isinstance(node, exp.Func):
            name = (node.sql_name() if not isinstance(node, exp.Anonymous) else node.name).lower()
            if name in _DANGEROUS_SQL_FUNCTIONS:
                raise StaticCheckError(f"fonction interdite : {name}")


def check_python(text: str) -> None:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise StaticCheckError("Python illisible") from exc
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            modules = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
            )
            for module in modules:
                if module.split(".")[0] in _FORBIDDEN_IMPORTS:
                    raise StaticCheckError(f"import interdit : {module}")
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _FORBIDDEN_CALLS
        ):
            raise StaticCheckError(f"appel interdit : {node.func.id}()")
        elif isinstance(node, ast.Attribute) and node.attr in {
            "environ",
            "system",
            "popen",
            "__subclasses__",
            "__globals__",
        }:
            raise StaticCheckError(f"accès interdit : .{node.attr}")


def check_changes(changes: list[FileChange]) -> None:
    if not changes:
        raise StaticCheckError("correctif vide")
    for change in changes:
        check_path(change.path)
        if change.path.endswith(".sql"):
            check_sql(change.after)
        elif change.path.endswith(".py"):
            check_python(change.after)
