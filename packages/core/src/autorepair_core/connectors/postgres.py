"""Source PostgreSQL en lecture seule (F-07) : échantillon des tables lues par un modèle.

Le compte est créé et contrôlé par le client, en lecture seule (chapitre 8). La plateforme
ajoute ses propres protections : transaction en lecture seule imposée côté serveur, délai
maximal par requête, nombre de lignes plafonné, tables vérifiées dans le catalogue avant lecture.
"""

from typing import Annotated, Any

import psycopg
from psycopg import sql
from pydantic import BaseModel, Field, StringConstraints

from autorepair_core.sandbox.job import SampleTable

SAMPLE_ROWS = 1_000
STATEMENT_TIMEOUT_MS = 15_000
CONNECT_TIMEOUT_S = 10

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][\w$]{0,62}$")]


class SourceError(Exception):
    pass


class PostgresConfig(BaseModel):
    host: Annotated[
        str, StringConstraints(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9.-]+$")
    ]
    port: int = Field(default=5432, ge=1, le=65535)
    database: Identifier
    user: Identifier
    sslmode: str = Field(
        default="require", pattern=r"^(disable|prefer|require|verify-ca|verify-full)$"
    )
    default_schema: Identifier = "public"


def _connect(config: PostgresConfig, password: str | None) -> psycopg.Connection[Any]:
    try:
        return psycopg.connect(
            host=config.host,
            port=config.port,
            dbname=config.database,
            user=config.user,
            password=password,
            sslmode=config.sslmode,
            connect_timeout=CONNECT_TIMEOUT_S,
            options=(
                f"-c default_transaction_read_only=on -c statement_timeout={STATEMENT_TIMEOUT_MS}"
            ),
            autocommit=False,
        )
    except psycopg.OperationalError as exc:
        raise SourceError(f"source injoignable : {str(exc).splitlines()[0][:200]}") from exc


def check(config: PostgresConfig, password: str | None) -> None:
    with _connect(config, password) as conn:
        conn.execute("select 1")


def sample_tables(
    config: PostgresConfig, password: str | None, tables: list[str], rows: int = SAMPLE_ROWS
) -> dict[str, SampleTable]:
    """Échantillon des tables demandées qui existent ; les autres sont ignorées sans erreur."""
    result: dict[str, SampleTable] = {}
    with _connect(config, password) as conn:
        conn.read_only = True
        for name in tables:
            schema, _, table = name.rpartition(".")
            schema = schema or config.default_schema
            found = conn.execute(
                "select 1 from information_schema.tables "
                "where table_schema = %s and table_name = %s",
                (schema, table),
            ).fetchone()
            if found is None:
                continue
            try:
                # Table vérifiée dans le catalogue ci-dessus, échappée comme identifiant.
                cursor = conn.execute(  # nosemgrep: sqlalchemy-execute-raw-query
                    sql.SQL("select * from {}.{} limit %s").format(
                        sql.Identifier(schema), sql.Identifier(table)
                    ),
                    (rows,),
                )
            except psycopg.Error as exc:
                conn.rollback()
                raise SourceError(
                    f"lecture refusée sur {schema}.{table} : {type(exc).__name__}"
                ) from exc
            columns = [d.name for d in cursor.description or []]
            values = [[_jsonable(v) for v in row] for row in cursor.fetchall()]
            result[table] = SampleTable(columns=columns, rows=values)
    return result


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value)


def table_columns(
    config: PostgresConfig, password: str | None, tables: list[str]
) -> dict[str, list[tuple[str, str]]]:
    """Colonnes (nom, type) des tables demandées, lues dans le catalogue ; une table absente
    n'apparaît pas dans le résultat. Aucune donnée n'est lue."""
    result: dict[str, list[tuple[str, str]]] = {}
    with _connect(config, password) as conn:
        conn.read_only = True
        for name in tables:
            schema, _, table = name.rpartition(".")
            rows = conn.execute(
                "select column_name, data_type from information_schema.columns "
                "where table_schema = %s and table_name = %s order by ordinal_position",
                (schema or config.default_schema, table),
            ).fetchall()
            if rows:
                result[name] = [(str(column), str(kind)) for column, kind in rows]
    return result
