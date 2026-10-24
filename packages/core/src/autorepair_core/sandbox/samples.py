"""Échantillons des données fautives d'un incident (dernier run qui en a fourni)."""

from uuid import UUID

from psycopg.types.json import Jsonb

from autorepair_core.db import Connection
from autorepair_core.sandbox.job import SampleTable


async def incident_samples(conn: Connection, incident_id: UUID) -> dict[str, SampleTable]:
    cur = await conn.execute(
        """
        select s.table_name, s.columns, s.rows
        from app.run_samples s
        where s.run_id = (
          select r.id from app.runs r
          where r.incident_id = %s
            and exists (select 1 from app.run_samples x where x.run_id = r.id)
          order by r.received_at desc limit 1
        )
        """,
        (incident_id,),
    )
    return {
        row["table_name"]: SampleTable(columns=row["columns"], rows=row["rows"])
        for row in await cur.fetchall()
    }


async def store_incident_samples(
    conn: Connection, incident_id: UUID, tables: dict[str, SampleTable]
) -> None:
    """Rattache un échantillon lu dans la source au dernier run de l'incident."""
    cur = await conn.execute(
        "select id from app.runs where incident_id = %s order by received_at desc limit 1",
        (incident_id,),
    )
    run = await cur.fetchone()
    if run is None:
        return
    for name, table in tables.items():
        await conn.execute(
            """
            insert into app.run_samples (tenant_id, run_id, table_name, columns, rows)
            values (app.current_tenant_id(), %s, %s, %s, %s)
            on conflict (tenant_id, run_id, table_name) do nothing
            """,
            (run["id"], name, Jsonb(table.columns), Jsonb(table.rows)),
        )


async def incident_files(conn: Connection, incident_id: UUID) -> dict[str, bytes]:
    """Fichiers bruts du dernier run de l'incident qui en a fourni."""
    cur = await conn.execute(
        """
        select f.name, f.content
        from app.run_files f
        where f.run_id = (
          select r.id from app.runs r
          where r.incident_id = %s
            and exists (select 1 from app.run_files x where x.run_id = r.id)
          order by r.received_at desc limit 1
        )
        """,
        (incident_id,),
    )
    return {row["name"]: bytes(row["content"]) for row in await cur.fetchall()}


async def store_incident_files(
    conn: Connection, incident_id: UUID, files: dict[str, bytes]
) -> None:
    """Rattache des fichiers lus dans la source au dernier run de l'incident : la sandbox les
    retrouve comme s'ils étaient arrivés avec le webhook."""
    cur = await conn.execute(
        "select id from app.runs where incident_id = %s order by received_at desc limit 1",
        (incident_id,),
    )
    run = await cur.fetchone()
    if run is None:
        return
    for name, content in files.items():
        await conn.execute(
            """
            insert into app.run_files (tenant_id, run_id, name, content)
            values (app.current_tenant_id(), %s, %s, %s)
            on conflict do nothing
            """,
            (run["id"], name, content),
        )
