"""Démonstration locale (autorepair_core.demo) : de la base « client » au correctif prouvé."""

import os
from pathlib import Path

from core_factories import make_tenant

from autorepair_core import demo, pipelines
from autorepair_core.agent import diagnosis, repair, verify
from autorepair_core.connectors import service as connectors
from autorepair_core.db import Database
from autorepair_core.fixes.repository import LocalDirectories
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy.models import Actor


async def test_demo_repairs_the_renamed_column(
    db: Database, admin_url: str, tmp_path: Path
) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))

    first = await demo.run_demo(db, store, tid, owner, admin_url=admin_url, workspaces=tmp_path)
    assert first.incident_created and first.incident_id is not None
    assert (tmp_path / "shop" / "models/marts/fct_orders.sql").is_file()

    # Relancer ne crée ni doublon ni nouvel incident : l'échec s'ajoute à l'incident ouvert.
    again = await demo.run_demo(db, store, tid, owner, admin_url=admin_url, workspaces=tmp_path)
    assert again.pipeline_id == first.pipeline_id and again.incident_id == first.incident_id
    assert not again.incident_created
    names = [c.name for c in await connectors.list_connectors(db, tid, owner)]
    assert names.count(demo.CONNECTOR) == 1

    # La source rattachée est la base locale, lue par le rôle en lecture seule.
    sample = await connectors.fetch_sample(db, store, tid, again.pipeline_id, ["stg_orders"])
    assert sample["stg_orders"].columns[:2] == ["order_id", "amount"]

    incident = first.incident_id
    assert (await diagnosis.qualify_incident(db, tid, incident)).outcome == "diagnosed"

    async def sampler(pipeline_id, tables):  # type: ignore[no-untyped-def]
        return await connectors.fetch_sample(db, store, tid, pipeline_id, tables)

    fixed = await repair.fix_step(db, tid, incident, LocalDirectories(tmp_path), sampler=sampler)
    assert fixed.outcome == "proposed", fixed
    assert fixed.fix is not None and "amount" in fixed.fix.diff
    tested = await verify.test_step(db, tid, incident, LocalRunner(timeout=60))
    assert tested.outcome == "passed", tested


async def test_demo_keeps_a_hosted_repository(db: Database, admin_url: str, tmp_path: Path) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    first = await demo.run_demo(db, store, tid, owner, admin_url=admin_url, workspaces=tmp_path)

    # Essai GitHub : le pipeline de démonstration pointe vers un vrai dépôt.
    await pipelines.update_pipeline(
        db, tid, Actor(type="user", id=owner), first.pipeline_id,
        repository="acme/shop", git_provider="github",
    )  # fmt: skip
    await demo.run_demo(db, store, tid, owner, admin_url=admin_url, workspaces=tmp_path)

    [pipeline] = await pipelines.list_pipelines(db, tid, owner)
    assert (pipeline.repository, pipeline.git_provider) == ("acme/shop", "github")
