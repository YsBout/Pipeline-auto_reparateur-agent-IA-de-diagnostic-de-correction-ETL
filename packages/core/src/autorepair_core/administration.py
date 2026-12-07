"""Espace d'administration du tenant (F-38) : politiques, conservation, export et suppression
des données (RGPD, chapitre 8).

- Politique : seuil de confiance et rayon d'impact au-delà desquels un correctif n'est pas
  soumis, colonnes sensibles à masquer, conservation des échantillons et durées raccourcies.
- Export : toutes les données du tenant en JSON par lignes, sans secrets ni empreintes de clés.
- Suppression : demandée par le propriétaire, exécutée après 7 jours de grâce. Tout est effacé
  sauf le journal d'audit (ajout seul, 5 ans), qui garde la trace des décisions.
"""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from psycopg import sql
from pydantic import BaseModel, Field, StringConstraints

from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

DELETION_GRACE = timedelta(days=7)
EXPORT_FORMAT = "autorepair-export/1"

SpecialistKey = Literal["reviewer", "data_analyst", "category_fixers"]
ColumnName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class Policy(BaseModel):
    min_fix_confidence: float = Field(default=0.0, ge=0, le=1)
    max_changed_files: int = Field(default=10, ge=1, le=100)
    sensitive_columns: list[ColumnName] = Field(default_factory=list, max_length=500)
    keep_samples: bool = False
    runs_retention_days: int = Field(default=90, ge=1, le=90)
    samples_retention_days: int = Field(default=30, ge=1, le=30)
    incidents_retention_days: int = Field(default=730, ge=30, le=730)
    # F-24 : l'auteur de l'incident ne l'approuve pas ; deux validateurs à partir de ce risque.
    four_eyes: bool = False
    dual_approval_risk: Literal["low", "medium", "high"] | None = None
    # F-29 : similarité minimale pour réappliquer un correctif déjà validé ; None : jamais.
    reuse_min_similarity: float | None = Field(default=0.9, ge=0.5, le=1)
    # Chapitre 4 : budgets de l'agent par incident ; jetons LLM (None : sans plafond) et durée.
    incident_token_budget: int | None = Field(default=200_000, ge=1000, le=10_000_000)
    incident_max_minutes: int = Field(default=30, ge=1, le=1440)
    # Rappel d'un correctif soumis resté sans décision ; None : aucun rappel.
    validation_reminder_hours: int | None = Field(default=24, ge=1, le=168)
    # F-02 : les membres doivent se connecter avec la double authentification, ou par SSO.
    require_mfa: bool = False
    require_sso: bool = False
    # Chapitre 4 : graphe d'états (règles et catalogue d'abord) ou LLM d'abord, avec repli.
    agent_engine: Literal["state_graph", "llm"] = "state_graph"
    # Agents spécialisés actifs (docs/SYSTEME_MULTI_AGENT.md) ; aucun par défaut.
    specialist_agents: list[SpecialistKey] = Field(default_factory=list, max_length=10)


class AdministrationError(Exception):
    pass


_POLICY_FIELDS = tuple(Policy.model_fields)


async def policy_for(conn: Connection) -> Policy:
    """Politique du tenant de la transaction, ou les valeurs par défaut."""
    cur = await conn.execute(
        "select min_fix_confidence::float, max_changed_files, sensitive_columns, keep_samples, "
        "runs_retention_days, samples_retention_days, incidents_retention_days, four_eyes, "
        "dual_approval_risk, reuse_min_similarity::float, incident_token_budget, "
        "incident_max_minutes, validation_reminder_hours, require_mfa, require_sso, "
        "agent_engine, specialist_agents from app.tenant_policies"
    )
    row = await cur.fetchone()
    return Policy() if row is None else Policy.model_validate(row)


async def get_policy(db: Database, tenant_id: UUID, user_id: UUID) -> Policy:
    async with db.tenant(tenant_id, user_id) as conn:
        return await policy_for(conn)


async def update_policy(db: Database, tenant_id: UUID, actor: Actor, policy: Policy) -> Policy:
    values = policy.model_dump()
    values["sensitive_columns"] = sorted({c.lower() for c in policy.sensitive_columns})
    values["specialist_agents"] = sorted(set(policy.specialist_agents))
    async with db.tenant(tenant_id, actor.id) as conn:
        before = await policy_for(conn)
        await conn.execute(
            """
            insert into app.tenant_policies
              (tenant_id, min_fix_confidence, max_changed_files, sensitive_columns, keep_samples,
               runs_retention_days, samples_retention_days, incidents_retention_days, four_eyes,
               dual_approval_risk, reuse_min_similarity, incident_token_budget,
               incident_max_minutes, validation_reminder_hours, require_mfa, require_sso,
               agent_engine, specialist_agents)
            values (app.current_tenant_id(), %(min_fix_confidence)s, %(max_changed_files)s,
                    %(sensitive_columns)s, %(keep_samples)s, %(runs_retention_days)s,
                    %(samples_retention_days)s, %(incidents_retention_days)s, %(four_eyes)s,
                    %(dual_approval_risk)s, %(reuse_min_similarity)s, %(incident_token_budget)s,
                    %(incident_max_minutes)s, %(validation_reminder_hours)s, %(require_mfa)s,
                    %(require_sso)s, %(agent_engine)s, %(specialist_agents)s)
            on conflict (tenant_id) do update set
              min_fix_confidence = excluded.min_fix_confidence,
              max_changed_files = excluded.max_changed_files,
              sensitive_columns = excluded.sensitive_columns,
              keep_samples = excluded.keep_samples,
              runs_retention_days = excluded.runs_retention_days,
              samples_retention_days = excluded.samples_retention_days,
              incidents_retention_days = excluded.incidents_retention_days,
              four_eyes = excluded.four_eyes,
              dual_approval_risk = excluded.dual_approval_risk,
              reuse_min_similarity = excluded.reuse_min_similarity,
              incident_token_budget = excluded.incident_token_budget,
              incident_max_minutes = excluded.incident_max_minutes,
              validation_reminder_hours = excluded.validation_reminder_hours,
              require_mfa = excluded.require_mfa,
              require_sso = excluded.require_sso,
              agent_engine = excluded.agent_engine,
              specialist_agents = excluded.specialist_agents,
              updated_at = now()
            """,
            values,
        )
        after = await policy_for(conn)
        changed = {
            name: {"avant": getattr(before, name), "apres": getattr(after, name)}
            for name in _POLICY_FIELDS
            if getattr(before, name) != getattr(after, name)
        }
        await audit.record(conn, actor, "policy.updated", "tenant", tenant_id, changed)
    return after


# Suppression du tenant ------------------------------------------------------------------


class DeletionStatus(BaseModel):
    requested_at: datetime | None
    scheduled_for: datetime | None


async def request_deletion(
    db: Database, tenant_id: UUID, actor: Actor, confirm_slug: str
) -> DeletionStatus:
    """Programme l'effacement dans 7 jours et met l'agent en pause aussitôt."""
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            "select slug, deletion_scheduled_for from app.tenants where id = %s for update",
            (tenant_id,),
        )
        tenant = await fetch_one(cur)
        if confirm_slug != tenant["slug"]:
            raise AdministrationError("confirmation incorrecte : saisir l'identifiant du tenant")
        if tenant["deletion_scheduled_for"] is not None:
            raise AdministrationError("suppression déjà programmée")
        scheduled = datetime.now(UTC) + DELETION_GRACE
        cur = await conn.execute(
            "update app.tenants set deletion_requested_at = now(), "
            "deletion_scheduled_for = %s, agent_paused = true where id = %s "
            "returning deletion_requested_at as requested_at, "
            "deletion_scheduled_for as scheduled_for",
            (scheduled, tenant_id),
        )
        status = DeletionStatus.model_validate(await fetch_one(cur))
        await audit.record(
            conn,
            actor,
            "tenant.deletion_requested",
            "tenant",
            tenant_id,
            {"scheduled_for": scheduled.isoformat()},
        )
    return status


async def cancel_deletion(db: Database, tenant_id: UUID, actor: Actor) -> None:
    """Annule l'effacement. L'agent reste en pause : à relancer explicitement."""
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            "update app.tenants set deletion_requested_at = null, deletion_scheduled_for = null "
            "where id = %s and deletion_scheduled_for is not null and erased_at is null "
            "returning id",
            (tenant_id,),
        )
        if await cur.fetchone() is None:
            raise AdministrationError("aucune suppression programmée")
        await audit.record(conn, actor, "tenant.deletion_cancelled", "tenant", tenant_id)


async def erase_due_tenants(db: Database, limit: int = 10) -> list[UUID]:
    """Effacement des tenants arrivés au terme du délai de grâce (tâche planifiée)."""
    async with db.anonymous() as conn:
        cur = await conn.execute("select tenant_id from app.tenants_due_for_erasure(%s)", (limit,))
        due = [row["tenant_id"] for row in await cur.fetchall()]
    for tenant_id in due:
        async with db.anonymous() as conn:
            await conn.execute("select app.erase_tenant(%s)", (tenant_id,))
    return due


# Export des données -----------------------------------------------------------------------

# Tables exportées et colonnes retirées : ni secrets chiffrés, ni empreintes de clés ou de
# jetons, ni clés de chiffrement du tenant (absentes de la liste).
EXPORTED: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("roles", ()),
    ("memberships", ()),
    ("invitations", ("token_hash",)),
    ("service_accounts", ()),
    ("api_keys", ("secret_hash",)),
    ("scim_configs", ("token_hash",)),
    ("scim_users", ()),
    ("pipelines", ()),
    ("connectors", ()),
    ("data_contracts", ()),
    ("lineage_edges", ()),
    ("bench_runs", ()),
    ("git_connections", ()),
    ("tenant_policies", ()),
    ("agent_profiles", ()),
    ("llm_profiles", ()),
    ("llm_assignments", ()),
    ("llm_calls", ()),
    ("notification_channels", ()),
    ("notifications", ()),
    ("webhook_endpoints", ()),
    ("webhook_deliveries", ()),
    ("incidents", ()),
    ("runs", ()),
    ("run_samples", ()),
    ("run_files", ()),
    ("diagnoses", ()),
    ("incident_memories", ("embedding",)),
    ("fixes", ()),
    ("test_reports", ()),
    ("validations", ()),
    ("fix_approvals", ()),
    ("fix_feedback", ()),
    ("audit_events", ()),
)


def _line(record: dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, default=str) + "\n"


async def export_data(db: Database, tenant_id: UUID, actor: Actor) -> AsyncIterator[str]:
    """Toutes les données du tenant, une ligne JSON par enregistrement (droit d'accès et de
    portabilité). L'export est journalisé avant le premier octet."""
    async with db.tenant(tenant_id, actor.id) as conn:
        await audit.record(conn, actor, "tenant.data_exported", "tenant", tenant_id)
    async with db.tenant(tenant_id, actor.id) as conn:
        yield _line(
            {
                "format": EXPORT_FORMAT,
                "tenant_id": str(tenant_id),
                "exported_at": datetime.now(UTC).isoformat(),
            }
        )
        cur = await conn.execute(
            "select id, name, slug, agent_paused, created_at from app.tenants where id = %s",
            (tenant_id,),
        )
        yield _line({"table": "tenants", "row": await fetch_one(cur)})
        cur = await conn.execute(
            "select u.id, u.email, u.display_name from app.users u "
            "join app.memberships m on m.user_id = u.id order by u.email"
        )
        for row in await cur.fetchall():
            yield _line({"table": "users", "row": row})
        for table, hidden in EXPORTED:
            # Nom de table pris dans la liste fixe ci-dessus, échappé comme identifiant.
            query = sql.SQL("select to_jsonb(t) - %s::text[] as row from app.{} t").format(
                sql.Identifier(table)
            )
            async with conn.cursor() as cursor:
                async for record in cursor.stream(query, (list(hidden),)):
                    yield _line({"table": table, "row": record["row"]})
