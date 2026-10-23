"""Fonctions Inngest : les étapes durables de l'agent (chapitre 4)."""

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import inngest

from autorepair_core.agent import diagnosis, repair, submit, verify
from autorepair_core.events import FIX_ROLLBACK, INCIDENT_OPENED
from autorepair_worker import state
from autorepair_worker.client import inngest_client

# Un incident encore ouvert après ce délai n'a pas été pris en charge : on le relance.
STALLED_AFTER_SECONDS = 120


@inngest_client.create_function(
    fn_id="ping",
    trigger=inngest.TriggerEvent(event="autorepair/ping"),
)
async def ping(ctx: inngest.Context) -> dict[str, Any]:
    """Vérifie de bout en bout la chaîne serveur Inngest → worker."""
    return {"pong": True, "received": ctx.event.data}


@inngest_client.create_function(
    fn_id="handle-incident",
    trigger=inngest.TriggerEvent(event=INCIDENT_OPENED),
    retries=3,
    # Un seul déroulé à la fois par incident : la reprise périodique peut renvoyer l'événement.
    concurrency=[inngest.Concurrency(limit=1, key="event.data.incident_id")],
)
async def handle_incident(ctx: inngest.Context) -> dict[str, Any]:
    """Graphe de l'agent pour un incident : étapes 2 (qualifier), 3 (mémoire), 4 (corriger),
    5 (tester en sandbox), 6 et 7 (évaluer le risque, soumettre la Pull Request)."""
    try:
        tenant_id = UUID(str(ctx.event.data["tenant_id"]))
        incident_id = UUID(str(ctx.event.data["incident_id"]))
    except (KeyError, ValueError) as exc:
        raise inngest.NonRetriableError("événement d'incident mal formé") from exc

    async def qualify() -> dict[str, Any]:
        resources = state.get()
        result = await diagnosis.qualify_incident(
            resources.db, tenant_id, incident_id, gateway=resources.gateway
        )
        return result.model_dump(mode="json")

    async def recall() -> dict[str, Any]:
        result = await repair.recall_step(state.get().db, tenant_id, incident_id)
        return result.model_dump(mode="json")

    def fix(attempt: int) -> Callable[[], Awaitable[dict[str, Any]]]:
        async def run() -> dict[str, Any]:
            resources = state.get()
            result = await repair.fix_step(
                resources.db, tenant_id, incident_id, resources.workspaces,
                gateway=resources.gateway, attempt=attempt,
            )  # fmt: skip
            return result.model_dump(mode="json", exclude={"fix": {"diff"}})

        return run

    async def test() -> dict[str, Any]:
        resources = state.get()
        result = await verify.test_step(resources.db, tenant_id, incident_id, resources.sandbox)
        return result.model_dump(mode="json", exclude={"report": {"outputs"}})

    async def send() -> dict[str, Any]:
        resources = state.get()
        if resources.submitter is None:
            return {"outcome": "no_git_connection"}
        result = await submit.submit_step(resources.db, tenant_id, incident_id, resources.submitter)
        return result.model_dump(mode="json")

    async def escalate(attempts: int) -> dict[str, Any]:
        await repair.escalate(state.get().db, tenant_id, incident_id, attempts)
        return {"escalated": True, "attempts": attempts}

    qualified = await ctx.step.run("qualifier", qualify)
    if qualified["outcome"] not in {"diagnosed", "already_handled"}:
        return {"qualification": qualified}
    steps: dict[str, Any] = {
        "qualification": qualified,
        "memoire": await ctx.step.run("chercher-en-memoire", recall),
    }
    # Boucle bornée : corriger puis tester, trois tentatives au plus (chapitre 4).
    for attempt in range(1, repair.MAX_ATTEMPTS + 1):
        fixed = await ctx.step.run(f"corriger-{attempt}", fix(attempt))
        steps[f"correctif-{attempt}"] = fixed
        if fixed["outcome"] not in {"proposed", "already_handled"}:
            break
        tested = await ctx.step.run(f"tester-{attempt}", test)
        steps[f"test-{attempt}"] = tested
        if tested["outcome"] in {"passed", "already_handled"}:
            steps["soumission"] = await ctx.step.run("soumettre", send)
            return steps
        if tested["outcome"] != "failed":
            return steps
    if any(str(k).startswith("test-") for k in steps):
        steps["escalade"] = await ctx.step.run("escalader", lambda: escalate(attempt))
    return steps


@inngest_client.create_function(
    fn_id="rollback-fix",
    trigger=inngest.TriggerEvent(event=FIX_ROLLBACK),
    retries=3,
    concurrency=[inngest.Concurrency(limit=1, key="event.data.fix_id")],
)
async def rollback_fix(ctx: inngest.Context) -> dict[str, Any]:
    """Retour arrière automatique d'un correctif fusionné qui n'a pas réparé (F-25)."""
    try:
        tenant_id = UUID(str(ctx.event.data["tenant_id"]))
        fix_id = UUID(str(ctx.event.data["fix_id"]))
    except (KeyError, ValueError) as exc:
        raise inngest.NonRetriableError("événement de retour arrière mal formé") from exc

    async def revert() -> dict[str, Any]:
        resources = state.get()
        if resources.submitter is None:
            return {"outcome": "no_git_connection"}
        result = await submit.rollback_step(resources.db, tenant_id, fix_id, resources.submitter)
        return result.model_dump(mode="json")

    return await ctx.step.run("proposer-le-retour-arriere", revert)


@inngest_client.create_function(
    fn_id="resume-stalled-incidents",
    trigger=inngest.TriggerCron(cron="*/5 * * * *"),
)
async def resume_stalled_incidents(ctx: inngest.Context) -> dict[str, Any]:
    """Relance les incidents restés ouverts : publication perdue, arrêt d'urgence levé."""

    async def find() -> list[list[str]]:
        found = await repair.stalled_incidents(state.get().db, STALLED_AFTER_SECONDS)
        return [[str(tenant), str(incident)] for tenant, incident in found]

    stalled = await ctx.step.run("trouver", find)
    if stalled:
        await ctx.step.send_event(
            "relancer",
            [
                inngest.Event(
                    name=INCIDENT_OPENED, data={"tenant_id": tenant, "incident_id": incident}
                )
                for tenant, incident in stalled
            ],
        )
    return {"relances": len(stalled)}


functions = [ping, handle_incident, rollback_fix, resume_stalled_incidents]
