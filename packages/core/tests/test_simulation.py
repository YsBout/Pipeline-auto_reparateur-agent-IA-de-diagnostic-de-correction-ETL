"""La simulation locale (scripts/simulate.py) mène bien à un correctif testé en sandbox."""

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

from core_factories import make_tenant

from autorepair_core.agent import diagnosis, repair, verify
from autorepair_core.connectors import service as connectors
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.fixes.repository import LocalDirectories
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy.models import Actor

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "simulate.py"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("simulate", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["simulate"] = module
    spec.loader.exec_module(module)
    return module


async def test_simulation_repairs_the_renamed_column(
    db: Database, admin_url: str, tmp_path: Path
) -> None:
    simulate = load_script()
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))

    password = simulate.prepare_source(admin_url)
    simulate.prepare_workspace(tmp_path)
    assert simulate.find_member(admin_url, created.owner.email, None) == (tid, owner)
    sim = await simulate.prepare_tenant(db, store, tid, owner, admin_url, password)
    # Relancer la simulation ne crée pas de doublon : un seul pipeline, un seul connecteur.
    password = simulate.prepare_source(admin_url)
    sim = await simulate.prepare_tenant(db, store, tid, owner, admin_url, password)
    assert sim.api_key.startswith("ark_")
    names = [c.name for c in await connectors.list_connectors(db, tid, owner)]
    assert names.count(simulate.CONNECTOR) == 1

    # La source rattachée est bien la base locale, lue par le rôle en lecture seule.
    sample = await connectors.fetch_sample(db, store, tid, sim.pipeline_id, ["stg_orders"])
    assert sample["stg_orders"].columns[:2] == ["order_id", "amount"]

    ingested = await detection.ingest_run(
        db, tid, Actor(type="system"), RunEvent.model_validate(simulate.failure_event())
    )
    assert ingested.pipeline_id == sim.pipeline_id and ingested.incident_id is not None
    incident = ingested.incident_id
    assert (await diagnosis.qualify_incident(db, tid, incident)).outcome == "diagnosed"

    async def sampler(pipeline_id, tables):  # type: ignore[no-untyped-def]
        return await connectors.fetch_sample(db, store, tid, pipeline_id, tables)

    fixed = await repair.fix_step(db, tid, incident, LocalDirectories(tmp_path), sampler=sampler)
    assert fixed.outcome == "proposed", fixed
    assert fixed.fix is not None and "amount" in fixed.fix.diff
    tested = await verify.test_step(db, tid, incident, LocalRunner(timeout=60))
    assert tested.outcome == "passed", tested
