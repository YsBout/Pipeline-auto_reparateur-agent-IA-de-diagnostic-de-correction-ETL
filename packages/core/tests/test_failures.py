"""Pannes de l'agent notées sur l'incident : visibles dans l'interface, masquées, effacées."""

from core_factories import make_tenant
from test_repair import diagnosed_incident

from autorepair_core.agent import failures
from autorepair_core.db import Database
from autorepair_core.detection import service as detection


async def test_a_step_failure_is_shown_masked_then_cleared(db: Database) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    incident_id = await diagnosed_incident(db, created)

    error = RuntimeError("connexion refusée : postgresql://etl:S3cr3t@db/prod")
    await failures.record(db, tid, incident_id, "tester-1", error)
    [listed] = await detection.list_incidents(db, tid, created.owner.id)
    assert listed.agent_error_step == "tester-1" and listed.agent_error_at is not None
    assert listed.agent_error is not None and listed.agent_error.startswith("RuntimeError")
    assert "S3cr3t" not in listed.agent_error
    assert not listed.agent_error_final  # exception : l'agent retente l'étape

    # Une autre étape qui réussit ne cache pas la panne ; la même étape, si.
    await failures.clear(db, tid, incident_id, "corriger-1")
    async with db.tenant(tid) as conn:
        assert (await detection.get_incident(conn, incident_id)).agent_error is not None  # type: ignore[union-attr]
    await failures.clear(db, tid, incident_id, "tester-1")
    async with db.tenant(tid) as conn:
        found = await detection.get_incident(conn, incident_id)
    assert found is not None and found.agent_error is None and found.agent_error_step is None


async def test_a_stop_is_marked_final(db: Database) -> None:
    """Un motif d'arrêt n'est pas retenté : l'interface demande une action puis une relance."""
    created = await make_tenant(db)
    incident_id = await diagnosed_incident(db, created)
    stop = failures.blocking({"outcome": "no_catalogue_fix", "detail": "LLM : profil hors ligne"})
    assert stop is not None and stop.endswith(": LLM : profil hors ligne")
    await failures.record(db, created.tenant.id, incident_id, "corriger-1", stop)
    [listed] = await detection.list_incidents(db, created.tenant.id, created.owner.id)
    assert listed.agent_error == stop and listed.agent_error_final
    await failures.clear(db, created.tenant.id, incident_id, "corriger-1")
    [listed] = await detection.list_incidents(db, created.tenant.id, created.owner.id)
    assert listed.agent_error is None and not listed.agent_error_final


def test_stops_without_exception_are_failures_too() -> None:
    assert failures.describe(NotImplementedError()) == "NotImplementedError"
    assert failures.blocking({"outcome": "proposed"}) is None
    assert "dépôt" in (failures.blocking({"outcome": "no_repository"}) or "")
    unsupported = failures.blocking(
        {"outcome": "unsupported", "report": {"error": "fichier Python non exécuté"}}
    )
    assert unsupported == "correctif impossible à tester en sandbox : fichier Python non exécuté"
    assert "aucun correctif connu" in (failures.blocking({"outcome": "no_catalogue_fix"}) or "")
    assert "agent en pause" in (failures.blocking({"outcome": "agent_paused"}) or "")
