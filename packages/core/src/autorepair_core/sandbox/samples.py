"""Échantillon des données fautives d'un incident (dernier run qui en a fourni un)."""

from uuid import UUID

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
