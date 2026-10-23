"""Ressources du worker, ouvertes au démarrage de l'application."""

from autorepair_core.db import Database

_db: Database | None = None


def set_db(db: Database | None) -> None:
    global _db
    _db = db


def get_db() -> Database:
    if _db is None:
        raise RuntimeError("base non initialisée : le worker n'a pas démarré")
    return _db
