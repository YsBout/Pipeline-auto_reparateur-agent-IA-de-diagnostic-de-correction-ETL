"""Fixtures partagées : base PostgreSQL jetable, migrée comme en production.

Chaque session de tests crée une base neuve sur le serveur désigné par `TEST_ADMIN_DATABASE_URL`
(par défaut Supabase local), y applique `supabase/migrations/*.sql` puis `supabase/seed.sql`.
Sans serveur, les tests de base sont ignorés ; avec `REQUIRE_DB=1` (CI), ils échouent.
"""

import os
import secrets
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from autorepair_core.db import Database

ROOT = Path(__file__).parent
ADMIN_URL = os.environ.get(
    "TEST_ADMIN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)
APP_ROLE = ("autorepair_app", "autorepair_app")


def _with_db(url: str, dbname: str, **overrides: str) -> str:
    params = conninfo_to_dict(url) | {"dbname": dbname} | overrides
    return make_conninfo(**params)  # type: ignore[arg-type]


@pytest.fixture(scope="session")
def admin_url() -> Iterator[str]:
    """URL superutilisateur d'une base de test migrée (pour préparer ou altérer les données)."""
    try:
        admin = psycopg.connect(ADMIN_URL, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        if os.environ.get("REQUIRE_DB") == "1":
            raise
        pytest.skip(f"PostgreSQL indisponible ({ADMIN_URL}) : {exc}")

    dbname = f"autorepair_test_{secrets.token_hex(4)}"
    with admin:
        # Nom de base généré par le test, échappé comme identifiant.
        admin.execute(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
            sql.SQL("create database {}").format(sql.Identifier(dbname))
        )
    url = _with_db(ADMIN_URL, dbname)
    try:
        with psycopg.connect(url, autocommit=True) as conn:
            for path in [
                *sorted((ROOT / "supabase/migrations").glob("*.sql")),
                ROOT / "supabase/seed.sql",
            ]:
                conn.execute(path.read_text())  # type: ignore[call-overload]
        yield url
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
                sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(dbname))
            )


@pytest.fixture(scope="session")
def app_url(admin_url: str) -> str:
    """Même base, vue par le rôle applicatif soumis à la RLS."""
    user, password = APP_ROLE
    return _with_db(admin_url, conninfo_to_dict(admin_url)["dbname"], user=user, password=password)  # type: ignore[arg-type]


@pytest.fixture
async def db(app_url: str) -> AsyncIterator[Database]:
    database = Database(app_url, min_size=1, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()
