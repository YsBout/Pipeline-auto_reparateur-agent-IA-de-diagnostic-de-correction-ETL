"""Contrats de données (F-10) : la dérive de schéma détectée avant la panne.

Un contrat fige le schéma attendu (colonnes et types, dans l'ordre) d'une table lue par un
pipeline. Il est capturé depuis la source PostgreSQL du pipeline, puis comparé régulièrement au
schéma réel : colonne disparue ou renommée, type changé, colonne ajoutée. Une nouvelle dérive
est journalisée, donc notifiée (F-32), avant que le prochain run ne casse. Seul le catalogue
est lu, jamais les données.
"""

import asyncio
from datetime import datetime
from typing import Annotated
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel, StringConstraints

from autorepair_core.connectors import postgres
from autorepair_core.connectors import service as connectors
from autorepair_core.connectors.postgres import PostgresConfig, SourceError
from autorepair_core.db import Connection, Database
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

SYSTEM = Actor(type="system")
Relation = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z_][\w$]{0,62}(\.[A-Za-z_][\w$]{0,62})?$")
]


class ContractError(Exception):
    pass


class Column(BaseModel):
    name: str
    type: str


class ChangedColumn(BaseModel):
    name: str
    expected: str
    actual: str


class Drift(BaseModel):
    missing: list[str] = []
    added: list[str] = []
    changed: list[ChangedColumn] = []
    table_missing: bool = False

    @property
    def empty(self) -> bool:
        return not (self.missing or self.added or self.changed or self.table_missing)


class Contract(BaseModel):
    id: UUID
    pipeline_id: UUID
    relation: str
    columns: list[Column]
    drift: Drift | None
    last_checked_at: datetime | None
    updated_at: datetime


def compare(expected: list[Column], actual: list[Column] | None) -> Drift:
    """Écarts entre le contrat et le schéma réel ; None : la table a disparu."""
    if actual is None:
        return Drift(table_missing=True)
    real = {c.name.lower(): c for c in actual}
    wanted = {c.name.lower(): c for c in expected}
    return Drift(
        missing=[c.name for c in expected if c.name.lower() not in real],
        added=[c.name for c in actual if c.name.lower() not in wanted],
        changed=[
            ChangedColumn(name=c.name, expected=c.type, actual=real[c.name.lower()].type)
            for c in expected
            if c.name.lower() in real and real[c.name.lower()].type != c.type
        ],
    )


async def _source(
    db: Database, secrets: SecretStore, tenant_id: UUID, pipeline_id: UUID
) -> tuple[PostgresConfig, str | None] | None:
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select c.id from app.pipelines p "
            "join app.connectors c on c.id = p.source_connector_id "
            "where p.id = %s and c.kind = 'postgres'",
            (pipeline_id,),
        )
        source = await cur.fetchone()
    if source is None:
        return None
    row, secret = await connectors._load(db, secrets, tenant_id, source["id"])
    return PostgresConfig.model_validate(row["config"]), secret


async def _read_schema(
    config: PostgresConfig, secret: str | None, relations: list[str]
) -> dict[str, list[Column]]:
    if reason := await connectors.refused_target("postgres", config.model_dump()):
        raise ContractError(reason)
    try:
        found = await asyncio.to_thread(postgres.table_columns, config, secret, relations)
    except SourceError as exc:
        raise ContractError(str(exc)) from exc
    return {name: [Column(name=n, type=t) for n, t in cols] for name, cols in found.items()}


async def list_contracts(
    db: Database, tenant_id: UUID, user_id: UUID | None, pipeline_id: UUID | None = None
) -> list[Contract]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, pipeline_id, relation, columns, drift, last_checked_at, updated_at "
            "from app.data_contracts where (%s::uuid is null or pipeline_id = %s) "
            "order by relation",
            (pipeline_id, pipeline_id),
        )
        return [Contract.model_validate(r) for r in await cur.fetchall()]


async def capture(
    db: Database,
    secrets: SecretStore,
    tenant_id: UUID,
    actor: Actor,
    pipeline_id: UUID,
    relations: list[str],
) -> list[Contract]:
    """Fige le schéma actuel des tables dans un contrat (création ou remplacement)."""
    source = await _source(db, secrets, tenant_id, pipeline_id)
    if source is None:
        raise ContractError("aucune source PostgreSQL rattachée à ce pipeline")
    schema = await _read_schema(*source, relations)
    unknown = [r for r in relations if r not in schema]
    if unknown:
        raise ContractError(f"tables introuvables dans la source : {', '.join(unknown)}")
    async with db.tenant(tenant_id, actor.id) as conn:
        for relation in relations:
            await conn.execute(
                """
                insert into app.data_contracts
                  (tenant_id, pipeline_id, relation, columns, created_by, last_checked_at)
                values (app.current_tenant_id(), %s, %s, %s, %s, now())
                on conflict (tenant_id, pipeline_id, relation) do update
                  set columns = excluded.columns, drift = null,
                      last_checked_at = now(), updated_at = now()
                """,
                (
                    pipeline_id,
                    relation,
                    Jsonb([c.model_dump() for c in schema[relation]]),
                    actor.id,
                ),
            )
        await audit.record(
            conn, actor, "contract.captured", "pipeline", pipeline_id, {"relations": relations}
        )
    return await list_contracts(db, tenant_id, actor.id, pipeline_id)


async def delete_contract(db: Database, tenant_id: UUID, actor: Actor, contract_id: UUID) -> bool:
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            "delete from app.data_contracts where id = %s returning pipeline_id, relation",
            (contract_id,),
        )
        row = await cur.fetchone()
        if row is None:
            return False
        await audit.record(
            conn, actor, "contract.deleted", "pipeline", row["pipeline_id"],
            {"relation": row["relation"]},
        )  # fmt: skip
    return True


def _describe(drift: Drift) -> list[str]:
    if drift.table_missing:
        return ["table disparue de la source"]
    lines = [f"colonne disparue : {name}" for name in drift.missing]
    lines += [f"type changé : {c.name} ({c.expected} → {c.actual})" for c in drift.changed]
    lines += [f"colonne ajoutée : {name}" for name in drift.added]
    return lines


async def _record_drift(conn: Connection, contract: dict[str, object], drift: Drift) -> bool:
    """Enregistre la comparaison ; renvoie True pour une dérive nouvelle (notifiée)."""
    previous = contract.get("drift")
    current = None if drift.empty else drift.model_dump()
    await conn.execute(
        "update app.data_contracts set drift = %s, last_checked_at = now() where id = %s",
        (Jsonb(current) if current is not None else None, contract["id"]),
    )
    if current is None or current == previous:
        return False
    await audit.record(
        conn,
        SYSTEM,
        "contract.drift_detected",
        "pipeline",
        contract["pipeline_id"],
        {"relation": contract["relation"], "changes": _describe(drift)},
    )
    return True


async def check_contracts(db: Database, secrets: SecretStore, tenant_id: UUID) -> int:
    """Compare chaque contrat du tenant au schéma réel ; renvoie le nombre de dérives
    nouvelles. Une source injoignable est signalée par sa propre sonde, pas comme dérive."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select id, pipeline_id, relation, columns, drift from app.data_contracts"
        )
        contracts = await cur.fetchall()
    by_pipeline: dict[UUID, list[dict[str, object]]] = {}
    for contract in contracts:
        by_pipeline.setdefault(contract["pipeline_id"], []).append(contract)
    new = 0
    for pipeline_id, items in by_pipeline.items():
        source = await _source(db, secrets, tenant_id, pipeline_id)
        if source is None:
            continue
        try:
            schema = await _read_schema(*source, [str(c["relation"]) for c in items])
        except ContractError:
            continue
        async with db.tenant(tenant_id) as conn:
            for contract in items:
                expected = [Column.model_validate(c) for c in contract["columns"]]  # type: ignore[attr-defined]
                drift = compare(expected, schema.get(str(contract["relation"])))
                new += await _record_drift(conn, contract, drift)
    return new


async def tenants_to_check(db: Database, limit: int = 500) -> list[UUID]:
    async with db.anonymous() as conn:
        cur = await conn.execute("select * from app.tenants_with_contracts(%s)", (limit,))
        return [row["tenant_id"] for row in await cur.fetchall()]
