"""Démonstration locale : une vraie panne dbt, réparée par l'agent (développement seulement).

Prépare une base « client » sur le PostgreSQL local (schéma `demo_shop`, rôle en lecture seule),
un dépôt dbt local dont le modèle lit une colonne renommée dans la source, puis, dans le tenant,
le pipeline et sa source PostgreSQL. L'échec du run suit ensuite le chemin normal : qualification,
lecture de l'échantillon dans la base, correctif, sandbox. Utilisé par le bouton « Lancer une
démo » de l'interface et par `scripts/simulate.py`.
"""

import asyncio
import secrets
import shutil
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from pydantic import BaseModel

from autorepair_core import pipelines
from autorepair_core.connectors import service as connectors
from autorepair_core.db import Database, fetch_one
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import IngestResult, RunEvent
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy import audit, service_accounts
from autorepair_core.tenancy.models import Actor

SCHEMA = "demo_shop"
READER = "autorepair_demo_reader"
REPOSITORY = "shop"
PIPELINE = "simulation-shop"
PIPELINE_NAME = "Commandes (démo)"
CONNECTOR = "Base locale de démonstration"
# Compte de service de la variante en ligne de commande (scripts/simulate.py).
SERVICE_ACCOUNT = "simulation-locale"

# Le dépôt du client : le modèle lit `amount_eur`, que la source a renommée `amount`.
FILES = {
    "dbt_project.yml": "name: shop\nversion: '1.0.0'\nprofile: shop\nmodel-paths: ['models']\n",
    "models/marts/fct_orders.sql": (
        "{{ config(materialized='table') }}\n"
        "select\n    order_id,\n    amount_eur\nfrom {{ ref('stg_orders') }}\n"
    ),
    "README.md": "Dépôt de démonstration du pipeline auto-réparateur (docs/SIMULATION.md).\n",
}
# Ce qu'écrirait `dbt run` en échouant.
LOGS = "\n".join(
    [
        "12:00:01  Running with dbt=1.9.0",
        "12:00:02  1 of 1 START sql table model marts.fct_orders .................. [RUN]",
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
        "12:00:02  Done. PASS=0 WARN=0 ERROR=1 SKIP=0 TOTAL=1",
    ]
)
ROWS = [(1, 10.50, "2026-10-01"), (2, 7.00, "2026-10-01"), (3, 23.90, "2026-10-02")]


class DemoSetup(BaseModel):
    pipeline_id: UUID
    connector_id: UUID


class DemoRun(DemoSetup):
    incident_id: UUID | None
    incident_created: bool


def prepare_source(admin_url: str) -> str:
    """Base « client » et rôle en lecture seule ; renvoie le nouveau mot de passe du rôle."""
    password = secrets.token_urlsafe(18)
    with psycopg.connect(admin_url, autocommit=True, connect_timeout=5) as conn:
        exists = conn.execute("select 1 from pg_roles where rolname = %s", (READER,)).fetchone()
        statement = "alter" if exists else "create"
        statement += " role {} login password {}"
        # Nom constant du module, échappé comme identifiant ; mot de passe en littéral échappé.
        conn.execute(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
            sql.SQL(statement).format(sql.Identifier(READER), sql.Literal(password))
        )
        conn.execute(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
            sql.SQL(
                "create schema if not exists {schema};"
                "create table if not exists {schema}.stg_orders"
                " (order_id integer primary key, amount numeric(10, 2), ordered_at date);"
                "grant usage on schema {schema} to {reader};"
                "grant select on all tables in schema {schema} to {reader};"
            ).format(schema=sql.Identifier(SCHEMA), reader=sql.Identifier(READER))
        )
        with conn.cursor() as cur:
            cur.executemany(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
                sql.SQL(
                    "insert into {}.stg_orders values (%s, %s, %s) on conflict do nothing"
                ).format(sql.Identifier(SCHEMA)),
                ROWS,
            )
    return password


def prepare_workspace(root: Path) -> Path:
    """Dépôt dbt local. L'agent ne le modifie jamais : il propose seulement."""
    base = root / REPOSITORY
    for name, content in FILES.items():
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    return base


async def prepare_tenant(
    db: Database,
    store: SecretStore,
    tenant_id: UUID,
    user_id: UUID,
    source_url: str,
    password: str,
) -> DemoSetup:
    """Pipeline relié au dépôt de démonstration, avec la base locale pour source."""
    actor = Actor(type="user", id=user_id)
    existing = await pipelines.list_pipelines(db, tenant_id, user_id)
    found = [p for p in existing if p.external_id == PIPELINE]
    if found:
        # Pipeline relié à un dépôt GitHub (essai de l'App) : on le garde ; sinon, retour au
        # dossier local de la démonstration, quoi qu'on y ait saisi.
        hosted = "/" in (found[0].repository or "")
        pipeline = await pipelines.update_pipeline(
            db, tenant_id, actor, found[0].id,
            repository=None if hosted else REPOSITORY,
            autonomy_level=pipelines.AutonomyLevel.SUGGESTION,
        )  # fmt: skip
    else:
        pipeline = await pipelines.create_pipeline(
            db, tenant_id, actor, name=PIPELINE_NAME, orchestrator="dbt",
            external_id=PIPELINE, repository=REPOSITORY,
        )  # fmt: skip

    # Connecteur recréé à chaque fois : il porte le mot de passe du rôle, renouvelé à chaque fois.
    for old in await connectors.list_connectors(db, tenant_id, user_id):
        if old.name == CONNECTOR:
            await connectors.delete_connector(db, store, tenant_id, actor, old.id)
    target = conninfo_to_dict(source_url)
    connector = await connectors.create_connector(
        db, store, tenant_id, actor, kind="postgres", name=CONNECTOR,
        config={
            "host": target.get("host") or "127.0.0.1", "port": int(target.get("port") or 5432),
            "database": target.get("dbname") or "postgres", "user": READER,
            "sslmode": "disable", "default_schema": SCHEMA,
        },
        secret=password,
    )  # fmt: skip
    await connectors.attach_source(db, tenant_id, actor, pipeline.id, connector.id)
    return DemoSetup(pipeline_id=pipeline.id, connector_id=connector.id)


def failure_event() -> dict[str, Any]:
    return {
        "pipeline": {"external_id": PIPELINE, "orchestrator": "dbt", "name": PIPELINE_NAME},
        "run": {"external_id": f"demo-{secrets.token_hex(4)}", "status": "failed"},
        "logs": LOGS,
    }


async def run_demo(
    db: Database,
    store: SecretStore,
    tenant_id: UUID,
    user_id: UUID,
    *,
    admin_url: str,
    workspaces: Path,
) -> DemoRun:
    """Prépare tout, puis signale l'échec du run comme le ferait l'orchestrateur."""
    password = await asyncio.to_thread(prepare_source, admin_url)
    await asyncio.to_thread(prepare_workspace, workspaces)
    setup = await prepare_tenant(db, store, tenant_id, user_id, admin_url, password)
    result: IngestResult = await detection.ingest_run(
        db, tenant_id, Actor(type="user", id=user_id), RunEvent.model_validate(failure_event())
    )
    return DemoRun(
        **setup.model_dump(),
        incident_id=result.incident_id,
        incident_created=result.incident_created,
    )


class DemoCleanup(BaseModel):
    pipelines: int
    incidents: int
    connectors: int
    service_accounts: int
    source_dropped: bool


def drop_source(admin_url: str) -> bool:
    """Retire la base « client » de démonstration et son rôle de lecture ; False s'il n'y avait
    rien à retirer."""
    with psycopg.connect(admin_url, autocommit=True, connect_timeout=5) as conn:
        schema = conn.execute("select 1 from pg_namespace where nspname = %s", (SCHEMA,)).fetchone()
        role = conn.execute("select 1 from pg_roles where rolname = %s", (READER,)).fetchone()
        if schema:
            # Nom constant du module, échappé comme identifiant.
            conn.execute(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
                sql.SQL("drop schema {} cascade").format(sql.Identifier(SCHEMA))
            )
        if role:
            conn.execute(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
                sql.SQL("drop role {}").format(sql.Identifier(READER))
            )
    return bool(schema or role)


async def cleanup(
    db: Database,
    store: SecretStore,
    tenant_id: UUID,
    user_id: UUID,
    *,
    admin_url: str | None,
    workspaces: Path | None,
) -> DemoCleanup:
    """Efface tout ce que la démonstration a créé : pipeline, incidents, correctifs et souvenirs
    associés, connecteur de la base locale, compte de service de la simulation ; puis la base
    « client » locale et le dépôt local. Le journal d'audit, lui, est conservé."""
    actor = Actor(type="user", id=user_id)
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select count(*) as incidents from app.incidents i "
            "join app.pipelines p on p.id = i.pipeline_id where p.external_id = %s",
            (PIPELINE,),
        )
        incidents = int((await fetch_one(cur))["incidents"])
        # Souvenirs : sans eux, la prochaine démonstration repart du catalogue, pas de la mémoire.
        await conn.execute(
            "delete from app.incident_memories where incident_id in ("
            "select i.id from app.incidents i join app.pipelines p on p.id = i.pipeline_id "
            "where p.external_id = %s)",
            (PIPELINE,),
        )
        cur = await conn.execute("delete from app.pipelines where external_id = %s", (PIPELINE,))
        removed_pipelines = cur.rowcount
    connectors_removed = 0
    for connector in await connectors.list_connectors(db, tenant_id, user_id):
        if connector.name == CONNECTOR:
            await connectors.delete_connector(db, store, tenant_id, actor, connector.id)
            connectors_removed += 1
    accounts_disabled = 0
    for account in await service_accounts.list_service_accounts(db, tenant_id, user_id):
        if account.name == SERVICE_ACCOUNT and not account.disabled_at:
            await service_accounts.disable_service_account(db, tenant_id, user_id, account.id)
            accounts_disabled += 1
    dropped = bool(admin_url) and await asyncio.to_thread(drop_source, admin_url or "")
    if workspaces is not None:
        await asyncio.to_thread(_remove_workspace, workspaces)
    result = DemoCleanup(
        pipelines=removed_pipelines,
        incidents=incidents,
        connectors=connectors_removed,
        service_accounts=accounts_disabled,
        source_dropped=dropped,
    )
    async with db.tenant(tenant_id, user_id) as conn:
        await audit.record(conn, actor, "demo.cleaned", "tenant", tenant_id, result.model_dump())
    return result


def _remove_workspace(root: Path) -> None:
    target = (root / REPOSITORY).resolve()
    if target.is_relative_to(root.resolve()) and target.is_dir():
        shutil.rmtree(target)
