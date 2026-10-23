"""Tableau de bord (F-34) : incidents, réparation, temps de correction, fausses corrections,
origine des correctifs et coût LLM, sur une période."""

from uuid import UUID

from pydantic import BaseModel

from autorepair_core.db import Database, fetch_one


class Dashboard(BaseModel):
    days: int
    open_incidents: int
    incidents_by_status: dict[str, int]
    incidents_opened: int
    closed_incidents: int
    repair_rate: float | None
    mean_time_to_validation_minutes: float | None
    mean_time_to_resolution_minutes: float | None
    applied_fixes: int
    false_corrections: int
    false_correction_rate: float | None
    fixes_by_origin: dict[str, int]
    escalations: int
    llm_calls: int
    llm_cost: float


async def dashboard(db: Database, tenant_id: UUID, user_id: UUID, days: int = 30) -> Dashboard:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            """
            with period as (select now() - make_interval(days => %(days)s) as since),
            incidents as (
              select i.* from app.incidents i, period where i.created_at >= period.since
            ),
            fixes as (select f.* from app.fixes f join incidents i on i.id = f.incident_id),
            approved as (
              select f.* from fixes f
              join app.validations v on v.fix_id = f.id and v.decision = 'approved'
            ),
            submitted as (
              select f.incident_id, min(e.created_at) as at
              from fixes f join app.audit_events e
                on e.action = 'fix.submitted' and e.object_id = f.id::text
              group by f.incident_id
            ),
            calls as (select c.* from app.llm_calls c, period where c.created_at >= period.since)
            select
              (select count(*) from app.incidents
                where status not in ('resolved', 'rejected')) as open_incidents,
              (select coalesce(jsonb_object_agg(status, n), '{}')
                 from (select status, count(*) as n from incidents group by status) s) as by_status,
              (select count(*) from incidents) as opened,
              (select count(*) from incidents where status in ('resolved', 'rejected')) as closed,
              (select count(*) from incidents where status = 'resolved') as resolved,
              (select avg(extract(epoch from s.at - i.created_at)) / 60
                 from submitted s join incidents i on i.id = s.incident_id) as mttv,
              (select avg(extract(epoch from i.resolved_at - i.created_at)) / 60
                 from incidents i where i.status = 'resolved') as mttr,
              (select count(*) from approved) as applied,
              (select count(*) from approved where status = 'rolled_back') as false_corrections,
              (select coalesce(jsonb_object_agg(origin, n), '{}')
                 from (select origin, count(*) as n from fixes group by origin) o) as by_origin,
              (select count(*) from app.audit_events e, period
                 where e.action = 'agent.escalated' and e.created_at >= period.since)
                as escalations,
              (select count(*) from calls) as llm_calls,
              (select coalesce(sum(cost), 0)::float from calls) as llm_cost
            """,
            {"days": days},
        )
        row = await fetch_one(cur)
    closed, applied = int(row["closed"]), int(row["applied"])
    return Dashboard(
        days=days,
        open_incidents=row["open_incidents"],
        incidents_by_status=row["by_status"],
        incidents_opened=row["opened"],
        closed_incidents=closed,
        repair_rate=round(row["resolved"] / closed, 4) if closed else None,
        mean_time_to_validation_minutes=round(float(row["mttv"]), 1)
        if row["mttv"] is not None
        else None,
        mean_time_to_resolution_minutes=round(float(row["mttr"]), 1)
        if row["mttr"] is not None
        else None,
        applied_fixes=applied,
        false_corrections=row["false_corrections"],
        false_correction_rate=round(row["false_corrections"] / applied, 4) if applied else None,
        fixes_by_origin=row["by_origin"],
        escalations=row["escalations"],
        llm_calls=row["llm_calls"],
        llm_cost=round(row["llm_cost"], 4),
    )


async def purge_expired(db: Database) -> dict[str, int]:
    async with db.anonymous() as conn:
        cur = await conn.execute("select item, removed from app.purge_expired()")
        return {row["item"]: int(row["removed"]) for row in await cur.fetchall()}
