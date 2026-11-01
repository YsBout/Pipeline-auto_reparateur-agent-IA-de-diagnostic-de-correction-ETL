import secrets
from pathlib import Path
from uuid import UUID

import psycopg
from core_factories import TenantWithOwner, make_tenant

from autorepair_core import pipelines
from autorepair_core.agent import diagnosis, memory, repair
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.fixes.repository import DevRouting, LocalDirectories, NoRepository
from autorepair_core.fixes.service import list_fixes
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.git.github import GitHubApp
from autorepair_core.git.hosting import GitHosting
from autorepair_core.pipelines import AutonomyLevel, Pipeline
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

MODEL = "select\n    order_id,\n    amount_eur\nfrom {{ ref('stg_orders') }}\n"
LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
    ]
)


class FakeRepository:
    def __init__(self, files: dict[str, str]) -> None:
        self.files = files
        self.loaded: list[str | None] = []

    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace | None:
        self.loaded.append(pipeline.repository)
        return Workspace(self.files)


REPO = FakeRepository({"dbt_project.yml": "name: shop\n", "models/marts/fct_orders.sql": MODEL})


async def diagnosed_incident(db: Database, created: TenantWithOwner) -> UUID:
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "marts", "orchestrator": "dbt"},
            "run": {"external_id": secrets.token_hex(4)},
            "logs": LOGS,
        }
    )
    result = await detection.ingest_run(db, created.tenant.id, Actor(type="system"), event)
    assert result.incident_id is not None
    await diagnosis.qualify_incident(db, created.tenant.id, result.incident_id)
    return result.incident_id


async def test_catalogue_fix_is_proposed_and_recorded(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await diagnosed_incident(db, created)

    result = await repair.fix_step(db, created.tenant.id, incident_id, REPO)

    assert result.outcome == "proposed" and result.fix is not None
    assert result.fix.rule_id == "fix.rename_column"
    assert result.fix.origin == "rule"
    assert "+    amount as amount_eur\n" in result.fix.diff
    assert result.fix.status == "proposed"
    [stored] = await list_fixes(db, created.tenant.id, created.owner.id, incident_id)
    assert stored.id == result.fix.id
    events = await audit.list_events(db, created.tenant.id, created.owner.id)
    assert events[-1].action == "fix.proposed"
    assert events[-1].data["files"] == ["models/marts/fct_orders.sql"]

    again = await repair.fix_step(db, created.tenant.id, incident_id, REPO)
    assert again.outcome == "already_handled"


async def test_observation_level_never_proposes(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await diagnosed_incident(db, created)
    [pipeline] = await pipelines.list_pipelines(db, created.tenant.id, created.owner.id)
    await pipelines.update_pipeline(
        db,
        created.tenant.id,
        Actor(type="user", id=created.owner.id),
        pipeline.id,
        autonomy_level=AutonomyLevel.OBSERVATION,
    )

    result = await repair.fix_step(db, created.tenant.id, incident_id, REPO)
    assert result.outcome == "observation_only"


async def test_without_repository(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await diagnosed_incident(db, created)
    result = await repair.fix_step(db, created.tenant.id, incident_id, NoRepository())
    assert result.outcome == "no_repository"
    # Le pipeline créé par l'échec reçu n'a pas de dépôt : la cause est dite telle quelle.
    assert result.detail is not None and "aucun dépôt renseigné" in result.detail


async def test_the_missing_repository_cause_is_named(db: Database, tmp_path: Path) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    incident_id = await diagnosed_incident(db, created)
    [pipeline] = await pipelines.list_pipelines(db, tid, created.owner.id)
    actor = Actor(type="user", id=created.owner.id)
    await pipelines.update_pipeline(db, tid, actor, pipeline.id, repository="acme/Shop")

    # Dépôt GitHub, mais pas d'App configurée : seul le dossier local est lu.
    local = await repair.fix_step(db, tid, incident_id, LocalDirectories(tmp_path))
    assert local.detail is not None and "App GitHub n'est pas configurée" in local.detail

    # App configurée, mais GitHub pas connecté au tenant.
    hosting = GitHosting(db, GitHubApp(app_id="123", private_key="clé"))
    hosted = await repair.fix_step(
        db, tid, incident_id, DevRouting(LocalDirectories(tmp_path), hosting)
    )
    assert hosted.detail is not None and "pas connecté à ce tenant" in hosted.detail


async def test_no_catalogue_rule_is_audited(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await diagnosed_incident(db, created)
    unrelated = FakeRepository({"README.md": "rien à corriger"})

    result = await repair.fix_step(db, created.tenant.id, incident_id, unrelated)

    assert result.outcome == "no_catalogue_fix"
    events = await audit.list_events(db, created.tenant.id, created.owner.id)
    assert events[-1].action == "fix.not_found"


async def test_recall_finds_previous_fix(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await diagnosed_incident(db, created)
    stored = await diagnosis.latest_diagnosis(db, created.tenant.id, created.owner.id, incident_id)
    assert stored is not None
    async with db.tenant(created.tenant.id) as conn:
        await memory.remember(
            conn,
            incident_id=None,
            signature=stored.signature,
            category="schema",
            subcategory="column_renamed",
            summary="renommage déjà corrigé",
            fix=None,
            outcome="fixed",
        )

    result = await repair.recall_step(db, created.tenant.id, incident_id)
    assert [(r.match, r.memory.summary) for r in result.recollections] == [
        ("signature", "renommage déjà corrigé")
    ]


async def test_stalled_incidents_are_found_until_handled(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "p"},
            "run": {"external_id": secrets.token_hex(4)},
            "logs": LOGS,
        }
    )
    result = await detection.ingest_run(db, created.tenant.id, Actor(type="system"), event)
    with psycopg.connect(admin_url) as conn:
        conn.execute(
            "update app.incidents set updated_at = now() - interval '10 minutes' where id = %s",
            (result.incident_id,),
        )

    stalled = await repair.stalled_incidents(db, 120, limit=10_000)
    assert (created.tenant.id, result.incident_id) in stalled

    await pipelines.set_tenant_agent_paused(
        db, created.tenant.id, Actor(type="user", id=created.owner.id), True
    )
    assert (created.tenant.id, result.incident_id) not in await repair.stalled_incidents(
        db, 120, 10_000
    )


async def test_local_directories_stay_inside_root(tmp_path: Path) -> None:
    repo = tmp_path / "shop"
    (repo / "models").mkdir(parents=True)
    (repo / "models" / "a.sql").write_text("select 1")
    (repo / ".git").mkdir()
    (repo / ".git" / "config.toml").write_text("secret")
    provider = LocalDirectories(tmp_path)

    def pipeline(repository: str) -> Pipeline:
        return Pipeline.model_validate(
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "name": "x",
                "orchestrator": "dbt",
                "external_id": "x",
                "repository": repository,
                "autonomy_level": 1,
                "agent_paused": False,
                "created_at": "2026-10-23T00:00:00Z",
                "updated_at": "2026-10-23T00:00:00Z",
            }
        )

    workspace = await provider.load(UUID(int=1), pipeline("shop"))
    assert workspace is not None and list(workspace.paths()) == ["models/a.sql"]
    assert await provider.load(UUID(int=1), pipeline("../../etc")) is None
