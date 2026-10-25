"""Lignée OpenLineage (F-31) : graphe des dépendances pour l'analyse d'impact en aval.

Les orchestrateurs et outils du client (Airflow, dbt, Spark, Dagster…) émettent des
événements OpenLineage. Chacun relie un job aux jeux de données qu'il lit et écrit ; la
plateforme n'en garde que ces arêtes, jamais les facettes de schéma, de statistiques ou de
données. Pour une panne, on remonte le graphe vers l'aval : jeux de données que le job
n'alimentera pas, jobs qui les lisent, et ainsi de suite, à profondeur bornée.
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from autorepair_core.db import Connection, Database

Name = Annotated[str, StringConstraints(min_length=1, max_length=500)]
MAX_DATASETS = 200
MAX_DEPTH = 5
MAX_NODES = 200


class Job(BaseModel):
    namespace: Name
    name: Name


class Dataset(BaseModel):
    namespace: Name
    name: Name


class RunEvent(BaseModel):
    """Sous-ensemble d'un `RunEvent` OpenLineage ; les autres champs sont ignorés."""

    eventType: str | None = None
    eventTime: str | None = None
    job: Job
    inputs: list[Dataset] = Field(default_factory=list, max_length=MAX_DATASETS)
    outputs: list[Dataset] = Field(default_factory=list, max_length=MAX_DATASETS)


class LineageReceived(BaseModel):
    edges: int


class ImpactedJob(BaseModel):
    namespace: str
    name: str
    depth: int
    pipeline_id: UUID | None


class ImpactedDataset(BaseModel):
    namespace: str
    name: str
    depth: int


class Impact(BaseModel):
    source: Literal["openlineage"] = "openlineage"
    # Job OpenLineage reconnu pour le pipeline (nom = identifiant externe du pipeline).
    job: Job | None
    datasets: list[ImpactedDataset]
    jobs: list[ImpactedJob]
    truncated: bool


async def record(db: Database, tenant_id: UUID, event: RunEvent) -> LineageReceived:
    """Enregistre les arêtes de l'événement ; un événement déjà vu ne fait que les rafraîchir."""
    edges = [("input", d) for d in event.inputs] + [("output", d) for d in event.outputs]
    async with db.tenant(tenant_id) as conn:
        for direction, dataset in edges:
            await conn.execute(
                """
                insert into app.lineage_edges
                  (tenant_id, job_namespace, job_name, dataset_namespace, dataset_name, direction)
                values (app.current_tenant_id(), %s, %s, %s, %s, %s)
                on conflict (tenant_id, job_namespace, job_name, dataset_namespace, dataset_name,
                             direction)
                do update set last_seen_at = now()
                """,
                (event.job.namespace, event.job.name, dataset.namespace, dataset.name, direction),
            )
    return LineageReceived(edges=len(edges))


async def _job_for_pipeline(conn: Connection, pipeline_id: UUID) -> Job | None:
    cur = await conn.execute(
        """
        select e.job_namespace, e.job_name from app.lineage_edges e
        join app.pipelines p on p.id = %s
        where e.job_name = p.external_id or e.job_name = p.name
        order by (e.job_name = p.external_id) desc, e.last_seen_at desc
        limit 1
        """,
        (pipeline_id,),
    )
    row = await cur.fetchone()
    return None if row is None else Job(namespace=row["job_namespace"], name=row["job_name"])


async def downstream(db: Database, tenant_id: UUID, pipeline_id: UUID) -> Impact:
    """Jeux de données et jobs en aval du job du pipeline, par niveaux."""
    async with db.tenant(tenant_id) as conn:
        job = await _job_for_pipeline(conn, pipeline_id)
        if job is None:
            return Impact(job=None, datasets=[], jobs=[], truncated=False)
        cur = await conn.execute("select id, external_id, name from app.pipelines")
        pipelines = await cur.fetchall()
        seen_jobs = {(job.namespace, job.name)}
        seen_datasets: set[tuple[str, str]] = set()
        datasets: list[ImpactedDataset] = []
        jobs: list[ImpactedJob] = []
        frontier = [(job.namespace, job.name)]
        truncated = False
        for depth in range(1, MAX_DEPTH + 1):
            if not frontier:
                break
            outputs = await _neighbours(conn, _OUTPUTS, frontier)
            new_datasets = [d for d in outputs if d not in seen_datasets]
            seen_datasets.update(new_datasets)
            datasets += [
                ImpactedDataset(namespace=ns, name=n, depth=depth) for ns, n in new_datasets
            ]
            readers = await _neighbours(conn, _READERS, new_datasets)
            frontier = [j for j in readers if j not in seen_jobs]
            seen_jobs.update(frontier)
            jobs += [
                ImpactedJob(namespace=ns, name=n, depth=depth, pipeline_id=_pipeline(pipelines, n))
                for ns, n in frontier
            ]
            if len(datasets) + len(jobs) >= MAX_NODES:
                truncated = True
                break
        else:
            truncated = bool(frontier)
    return Impact(
        job=job, datasets=datasets[:MAX_NODES], jobs=jobs[:MAX_NODES], truncated=truncated
    )


def _pipeline(pipelines: list[dict[str, Any]], job_name: str) -> UUID | None:
    for pipeline in pipelines:
        if job_name in {pipeline["external_id"], pipeline["name"]}:
            return UUID(str(pipeline["id"]))
    return None


_OUTPUTS = """
    select dataset_namespace as ns, dataset_name as name from app.lineage_edges
    where direction = 'output'
      and (job_namespace, job_name) in (select * from unnest(%s::text[], %s::text[]))
    group by 1, 2 order by 1, 2
"""
_READERS = """
    select job_namespace as ns, job_name as name from app.lineage_edges
    where direction = 'input'
      and (dataset_namespace, dataset_name) in (select * from unnest(%s::text[], %s::text[]))
    group by 1, 2 order by 1, 2
"""


async def _neighbours(
    conn: Connection, query: str, keys: list[tuple[str, str]]
) -> list[tuple[str, str]]:
    if not keys:
        return []
    cur = await conn.execute(query, ([k[0] for k in keys], [k[1] for k in keys]))
    return [(row["ns"], row["name"]) for row in await cur.fetchall()]
