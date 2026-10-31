"""Démonstration locale (autorepair_core.demo) : de la base « client » au correctif prouvé."""

import os
from pathlib import Path

from core_factories import make_tenant

from autorepair_core import demo, pipelines, validation
from autorepair_core.agent import diagnosis, repair, submit, verify
from autorepair_core.connectors import service as connectors
from autorepair_core.db import Database
from autorepair_core.fixes.repository import LocalDirectories
from autorepair_core.git import decisions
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

    # Dépôt local, pas de Pull Request : le correctif attend quand même la décision humaine.
    sent = await submit.submit_step(db, tid, incident, None)
    assert (sent.outcome, sent.queued, sent.pr_url) == ("no_git_connection", True, None)
    queue = await validation.pending_fixes(db, tid, owner, can_decide=True)
    [item] = queue.items
    assert item.incident_id == incident and item.pr_url is None
    # Correctif préparé depuis le dossier local : la cause est dite au validateur.
    assert item.pr_skipped_reason == "local_repository"
    assert (await submit.submit_step(db, tid, incident, None)).outcome == "already_handled"

    # La décision se prend dans l'interface seule : rien à fusionner chez GitHub.
    class NoHosting:
        async def merge(self, *args: object) -> None:
            raise AssertionError("pas de Pull Request à fusionner")

    outcome = await decisions.approve(db, NoHosting(), tid, owner, item.fix_id)  # type: ignore[arg-type]
    assert outcome == "approved"
    assert (await validation.pending_fixes(db, tid, owner, can_decide=True)).items == []


async def test_demo_keeps_a_hosted_repository(db: Database, admin_url: str, tmp_path: Path) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    first = await demo.run_demo(db, store, tid, owner, admin_url=admin_url, workspaces=tmp_path)

    # Essai GitHub : le pipeline de démonstration pointe vers un vrai dépôt.
    await pipelines.update_pipeline(
        db, tid, Actor(type="user", id=owner), first.pipeline_id,
        repository="acme/shop",
    )  # fmt: skip
    await demo.run_demo(db, store, tid, owner, admin_url=admin_url, workspaces=tmp_path)

    [pipeline] = await pipelines.list_pipelines(db, tid, owner)
    assert (pipeline.repository, pipeline.git_provider) == ("acme/shop", "github")


async def test_dev_routing_keeps_local_folders_next_to_github(tmp_path: Path) -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from autorepair_core.fixes.repository import DevRouting
    from autorepair_core.fixes.workspace import Workspace as Copy
    from autorepair_core.pipelines import Pipeline

    demo.prepare_workspace(tmp_path)
    hosted: list[str] = []

    class GitHub:
        async def load(self, tenant_id, pipeline):  # type: ignore[no-untyped-def]
            hosted.append(pipeline.repository)
            return Copy({"README.md": "github"})

    routing = DevRouting(LocalDirectories(tmp_path), GitHub())

    def pipeline(repository: str) -> Pipeline:
        now = datetime.now(UTC)
        return Pipeline.model_validate(
            {"id": uuid4(), "name": "p", "orchestrator": "dbt", "external_id": "p",
             "repository": repository, "autonomy_level": 1, "agent_paused": False,
             "created_at": now, "updated_at": now}
        )  # fmt: skip

    local = await routing.load(uuid4(), pipeline(demo.REPOSITORY))
    assert local is not None and "models/marts/fct_orders.sql" in local
    assert await routing.load(uuid4(), pipeline("acme/shop")) is not None
    assert hosted == ["acme/shop"]
    assert await routing.load(uuid4(), pipeline("absent")) is None
