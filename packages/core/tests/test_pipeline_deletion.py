"""Suppression d'un pipeline : tout ce qui en dépend part avec lui, sauf le journal d'audit ;
refusée tant qu'un correctif attend une décision ; un canal qui ne suivait que ce pipeline est
désactivé plutôt qu'élargi à tous les pipelines."""

import os
import secrets as token
from uuid import UUID

import psycopg
import pytest
from core_factories import make_tenant

from autorepair_core import pipelines
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.notifications import service as notifications
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor


async def failed_run(db: Database, tenant_id: UUID, external_id: str) -> UUID:
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": external_id, "orchestrator": "dbt"},
            "run": {"external_id": token.token_hex(4)},
            "logs": 'ERROR: column "amount" does not exist',
        }
    )
    result = await detection.ingest_run(db, tenant_id, Actor(type="system"), event)
    assert result.incident_id is not None
    return result.incident_id


async def test_pipeline_is_deleted_with_what_depends_on_it(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    incident_id = await failed_run(db, tid, "ventes")
    await failed_run(db, tid, "stocks")
    ventes, stocks = sorted(
        await pipelines.list_pipelines(db, tid, created.owner.id), key=lambda p: p.external_id,
        reverse=True,
    )  # fmt: skip
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    only = await notifications.create_channel(
        db, store, tid, actor,
        notifications.ChannelCreate(
            kind="email", name="Ventes", recipients=["a@exemple.fr"], pipeline_ids=[ventes.id]
        ),
    )  # fmt: skip
    both = await notifications.create_channel(
        db, store, tid, actor,
        notifications.ChannelCreate(
            kind="email", name="Tous deux", recipients=["b@exemple.fr"],
            pipeline_ids=[ventes.id, stocks.id],
        ),
    )  # fmt: skip

    summary = await pipelines.delete_pipeline(db, tid, actor, ventes.id)

    assert summary == {"incidents": 1, "runs": 1, "channels_disabled": 1}
    assert [p.id for p in await pipelines.list_pipelines(db, tid, created.owner.id)] == [stocks.id]
    with psycopg.connect(admin_url) as conn:
        assert (
            conn.execute("select 1 from app.incidents where id = %s", (incident_id,)).fetchone()
            is None
        )
        channels = {
            row[0]: (row[1], row[2])
            for row in conn.execute(
                "select id, enabled, pipeline_ids from app.notification_channels "
                "where tenant_id = %s",
                (tid,),
            ).fetchall()
        }
    # Seul suivi : désactivé, pas élargi à tous. Suivi parmi d'autres : retiré de la liste.
    assert channels[only.id] == (False, [ventes.id])
    assert channels[both.id] == (True, [stocks.id])
    events = await audit.list_events(db, tid, created.owner.id)
    assert events[-1].action == "pipeline.deleted" and events[-1].data["name"] == ventes.name


async def test_deletion_waits_for_pending_decisions(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    incident_id = await failed_run(db, tid, "ventes")
    [pipeline] = await pipelines.list_pipelines(db, tid, created.owner.id)
    with psycopg.connect(admin_url) as conn:
        conn.execute(
            "update app.incidents set status = 'awaiting_validation' where id = %s", (incident_id,)
        )

    with pytest.raises(pipelines.PipelineDeletionRefusedError):
        await pipelines.delete_pipeline(db, tid, actor, pipeline.id)
    assert len(await pipelines.list_pipelines(db, tid, created.owner.id)) == 1
