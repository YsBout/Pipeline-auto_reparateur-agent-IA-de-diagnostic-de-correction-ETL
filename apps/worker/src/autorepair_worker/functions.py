"""Fonctions Inngest : les étapes durables de l'agent (chapitre 4)."""

import contextlib
import functools
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any, TypeVar
from uuid import UUID

import inngest

from autorepair_core import administration, contracts, metrics, observability, validation
from autorepair_core.agent import bench, diagnosis, failures, memory, repair, submit, verify
from autorepair_core.connectors import service as connectors
from autorepair_core.connectors.orchestrators import OrchestratorError
from autorepair_core.detection.models import IngestResult
from autorepair_core.events import BENCH_REQUESTED, FIX_APPLIED, FIX_ROLLBACK, INCIDENT_OPENED
from autorepair_core.notifications import service as notifications
from autorepair_core.notifications import webhooks
from autorepair_core.sandbox.job import SampleTable
from autorepair_core.tenancy import archive
from autorepair_worker import state
from autorepair_worker.client import inngest_client
from autorepair_worker.fanout import add_up, for_each, for_each_tenant

# Un incident encore ouvert après ce délai n'a pas été pris en charge : on le relance.
STALLED_AFTER_SECONDS = 120
# Rappels aux validateurs tant qu'un correctif soumis n'est pas décidé, au plus.
MAX_VALIDATION_REMINDERS = 3

T = TypeVar("T")


def _event_ids(ctx: inngest.Context, what: str, *keys: str) -> tuple[UUID, ...]:
    """Identifiants portés par l'événement ; un événement mal formé n'est pas retenté."""
    try:
        return tuple(UUID(str(ctx.event.data[key])) for key in keys)
    except (KeyError, ValueError) as exc:
        raise inngest.NonRetriableError(f"événement {what} mal formé") from exc


def _sampler(
    resources: state.Resources, tenant_id: UUID
) -> Callable[[UUID, list[str]], Awaitable[dict[str, SampleTable]]]:
    """Échantillon des tables par le connecteur de base du pipeline (vide sans coffre)."""

    async def sample(pipeline_id: UUID, tables: list[str]) -> dict[str, SampleTable]:
        if resources.secrets is None:
            return {}
        return await connectors.fetch_sample(
            resources.db, resources.secrets, tenant_id, pipeline_id, tables
        )

    return sample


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
    tenant_id, incident_id = _event_ids(ctx, "d'incident", "tenant_id", "incident_id")
    observability.tag(tenant_id=tenant_id, incident_id=incident_id)

    async def qualify() -> dict[str, Any]:
        resources = state.get()
        result = await diagnosis.qualify_incident(
            resources.db, tenant_id, incident_id, gateway=resources.gateway
        )
        return result.model_dump(mode="json")

    async def recall() -> dict[str, Any]:
        resources = state.get()
        result = await repair.recall_step(
            resources.db, tenant_id, incident_id, gateway=resources.gateway
        )
        return result.model_dump(mode="json")

    def fix(attempt: int) -> Callable[[], Awaitable[dict[str, Any]]]:
        async def run() -> dict[str, Any]:
            resources = state.get()
            secrets = resources.secrets

            async def file_reader(pipeline_id: UUID, text: str) -> dict[str, bytes]:
                if secrets is None:
                    return {}
                return await connectors.fetch_files(
                    resources.db, secrets, tenant_id, pipeline_id, text
                )

            result = await repair.fix_step(
                resources.db, tenant_id, incident_id, resources.workspaces,
                gateway=resources.gateway, attempt=attempt, sampler=_sampler(resources, tenant_id),
                file_reader=file_reader,
            )  # fmt: skip
            return result.model_dump(mode="json", exclude={"fix": {"diff"}})

        return run

    async def test() -> dict[str, Any]:
        resources = state.get()
        result = await verify.test_step(resources.db, tenant_id, incident_id, resources.sandbox)
        return result.model_dump(mode="json", exclude={"report": {"outputs"}})

    async def send() -> dict[str, Any]:
        resources = state.get()
        result = await submit.submit_step(resources.db, tenant_id, incident_id, resources.submitter)
        return result.model_dump(mode="json")

    async def escalate(attempts: int) -> dict[str, Any]:
        reason = await repair.escalate(state.get().db, tenant_id, incident_id, attempts)
        return {"escalated": True, "attempts": attempts, "reason": reason}

    async def reminder_delay() -> int | None:
        return await validation.reminder_delay_hours(state.get().db, tenant_id)

    def remind(reminder: int) -> Callable[[], Awaitable[bool]]:
        async def run() -> bool:
            return await validation.remind_pending(state.get().db, tenant_id, incident_id, reminder)

        return run

    async def await_decision() -> None:
        """Attente durable de la décision humaine : Inngest endort la fonction, sans tenir de
        ressource, et relance les validateurs à intervalle régulier (étape 7)."""
        for reminder in range(1, MAX_VALIDATION_REMINDERS + 1):
            hours = await ctx.step.run(f"delai-de-rappel-{reminder}", reminder_delay)
            if hours is None:
                return
            await ctx.step.sleep(f"attendre-la-decision-{reminder}", timedelta(hours=hours))
            if not await ctx.step.run(f"rappeler-{reminder}", remind(reminder)):
                return

    def watched(name: str, step: Callable[[], Awaitable[T]]) -> Callable[[], Awaitable[T]]:
        """Une panne de l'étape (exception ou arrêt) est notée sur l'incident, visible dans
        l'interface ; l'exception est relancée pour qu'Inngest réessaie. La note disparaît
        quand l'étape réussit."""

        async def run() -> T:
            db = state.get().db
            try:
                result = await step()
            except Exception as exc:
                # La note ne doit jamais masquer la panne d'origine.
                with contextlib.suppress(Exception):
                    await failures.record(db, tenant_id, incident_id, name, exc)
                raise
            stopped = failures.blocking(result)
            if stopped is not None:
                await failures.record(db, tenant_id, incident_id, name, stopped)
            else:
                await failures.clear(db, tenant_id, incident_id, name)
            return result

        return run

    qualified = await ctx.step.run("qualifier", watched("qualifier", qualify))
    if qualified["outcome"] not in {"diagnosed", "already_handled"}:
        return {"qualification": qualified}
    steps: dict[str, Any] = {
        "qualification": qualified,
        "memoire": await ctx.step.run(
            "chercher-en-memoire", watched("chercher-en-memoire", recall)
        ),
    }
    # Boucle bornée : corriger puis tester, trois tentatives au plus (chapitre 4).
    for attempt in range(1, repair.MAX_ATTEMPTS + 1):
        fixed = await ctx.step.run(
            f"corriger-{attempt}", watched(f"corriger-{attempt}", fix(attempt))
        )
        steps[f"correctif-{attempt}"] = fixed
        if fixed["outcome"] == "budget_exhausted":
            steps["escalade"] = await ctx.step.run(
                "escalader", watched("escalader", functools.partial(escalate, attempt - 1))
            )
            return steps
        if fixed["outcome"] not in {"proposed", "already_handled"}:
            break
        tested = await ctx.step.run(f"tester-{attempt}", watched(f"tester-{attempt}", test))
        steps[f"test-{attempt}"] = tested
        if tested["outcome"] in {"passed", "already_handled"}:
            steps["soumission"] = await ctx.step.run("soumettre", watched("soumettre", send))
            if steps["soumission"]["outcome"] == "submitted" or steps["soumission"].get("queued"):
                await await_decision()
            return steps
        if tested["outcome"] != "failed":
            return steps
    if any(str(k).startswith("test-") for k in steps):
        steps["escalade"] = await ctx.step.run(
            "escalader", watched("escalader", functools.partial(escalate, attempt))
        )
    return steps


@inngest_client.create_function(
    fn_id="rollback-fix",
    trigger=inngest.TriggerEvent(event=FIX_ROLLBACK),
    retries=3,
    concurrency=[inngest.Concurrency(limit=1, key="event.data.fix_id")],
)
async def rollback_fix(ctx: inngest.Context) -> dict[str, Any]:
    """Retour arrière automatique d'un correctif fusionné qui n'a pas réparé (F-25)."""
    tenant_id, fix_id = _event_ids(ctx, "de retour arrière", "tenant_id", "fix_id")

    async def revert() -> dict[str, Any]:
        resources = state.get()
        if resources.submitter is None:
            return {"outcome": "no_git_connection"}
        result = await submit.rollback_step(resources.db, tenant_id, fix_id, resources.submitter)
        return result.model_dump(mode="json")

    return await ctx.step.run("proposer-le-retour-arriere", revert)


@inngest_client.create_function(
    fn_id="relaunch-pipeline",
    trigger=inngest.TriggerEvent(event=FIX_APPLIED),
    retries=3,
    concurrency=[inngest.Concurrency(limit=1, key="event.data.fix_id")],
)
async def relaunch_pipeline(ctx: inngest.Context) -> dict[str, Any]:
    """Après fusion d'un correctif, relance le pipeline : son run vérifie la réparation (F-25)."""
    tenant_id, fix_id = _event_ids(ctx, "de relance", "tenant_id", "fix_id")

    async def relaunch() -> dict[str, Any]:
        resources = state.get()
        if resources.secrets is None:
            return {"outcome": "no_connector"}
        result = await connectors.relaunch_after_fix(
            resources.db, resources.secrets, tenant_id, fix_id
        )
        return result.model_dump(mode="json")

    return await ctx.step.run("relancer", relaunch)


def _follow_ups(tenant_id: UUID, results: list[IngestResult]) -> list[inngest.Event]:
    """Mêmes suites qu'après le webhook : incident ouvert, retour arrière à proposer."""
    events = [
        inngest.Event(
            name=INCIDENT_OPENED,
            data={"tenant_id": str(tenant_id), "incident_id": str(r.incident_id)},
        )
        for r in results
        if r.incident_created and r.incident_id is not None
    ]
    events += [
        inngest.Event(name=FIX_ROLLBACK, data={"tenant_id": str(tenant_id), "fix_id": str(f)})
        for r in results
        for f in r.rollback_fixes
    ]
    return events


@inngest_client.create_function(
    fn_id="poll-orchestrators",
    trigger=inngest.TriggerCron(cron="*/2 * * * *"),
)
async def poll_orchestrators(ctx: inngest.Context) -> dict[str, Any]:
    """Scrutation des orchestrateurs (F-03, F-04) : Airflow, Prefect, Dagster et dbt Cloud ;
    runs terminés, étape en échec et logs."""

    async def poll() -> dict[str, Any]:
        resources = state.get()
        secrets = resources.secrets
        if secrets is None:
            return {"connecteurs": 0, "erreurs": 0, "evenements": []}
        targets = [
            target
            for kind in connectors.ORCHESTRATOR_KINDS
            for target in await connectors.connectors_to_poll(resources.db, kind)  # type: ignore[arg-type]
        ]

        async def poll_one(target: tuple[UUID, UUID]) -> list[dict[str, Any]]:
            tenant_id, connector_id = target
            results = await connectors.poll_orchestrator(
                resources.db, secrets, tenant_id, connector_id
            )
            return [{"name": e.name, "data": e.data} for e in _follow_ups(tenant_id, results)]

        # OrchestratorError : état du connecteur déjà mis à jour, le client est prévenu.
        outcome = await for_each(
            "poll-orchestrators", targets, poll_one, lambda t: t[0], expected=(OrchestratorError,)
        )
        follow_ups = [event for events in outcome.results for event in events]
        return {"connecteurs": len(targets), "erreurs": outcome.failed, "evenements": follow_ups}

    polled = await ctx.step.run("scruter", poll)
    if polled["evenements"]:
        await ctx.step.send_event(
            "suites", [inngest.Event(name=e["name"], data=e["data"]) for e in polled["evenements"]]
        )
    return {"connecteurs": polled["connecteurs"], "erreurs": polled["erreurs"]}


@inngest_client.create_function(
    fn_id="check-data-contracts",
    trigger=inngest.TriggerCron(cron="17 * * * *"),
    concurrency=[inngest.Concurrency(limit=1)],
)
async def check_data_contracts(ctx: inngest.Context) -> dict[str, int]:
    """Contrats de données (F-10) : dérive de schéma signalée avant la panne, chaque heure."""

    async def check() -> dict[str, int]:
        resources = state.get()
        secrets = resources.secrets
        if secrets is None:
            return {"tenants": 0, "derives": 0, "echecs": 0}
        tenants = await contracts.tenants_to_check(resources.db)
        outcome = await for_each_tenant(
            "check-data-contracts",
            tenants,
            lambda tenant_id: contracts.check_contracts(resources.db, secrets, tenant_id),
        )
        return {"tenants": len(tenants), "derives": sum(outcome.results), "echecs": outcome.failed}

    return await ctx.step.run("comparer", check)


@inngest_client.create_function(
    fn_id="run-bench",
    trigger=inngest.TriggerEvent(event=BENCH_REQUESTED),
    retries=0,
    concurrency=[inngest.Concurrency(limit=1, key="event.data.tenant_id")],
)
async def run_bench(ctx: inngest.Context) -> dict[str, Any]:
    """Banc d'injection de pannes du client (F-36) sur l'un de ses pipelines de test."""
    tenant_id, run_id = _event_ids(ctx, "de banc", "tenant_id", "run_id")

    async def execute() -> dict[str, Any]:
        resources = state.get()
        record = await bench.execute_run(
            resources.db, tenant_id, run_id, resources.workspaces,
            _sampler(resources, tenant_id), resources.sandbox,
        )  # fmt: skip
        return {"status": None if record is None else record.status}

    return await ctx.step.run("executer", execute)


@inngest_client.create_function(
    fn_id="dispatch-notifications",
    trigger=inngest.TriggerCron(cron="* * * * *"),
    concurrency=[inngest.Concurrency(limit=1)],
)
async def dispatch_notifications(ctx: inngest.Context) -> dict[str, Any]:
    """Alertes e-mail et Slack (F-32), tirées du journal d'audit de chaque tenant."""

    async def send() -> dict[str, int]:
        resources = state.get()
        secrets, sender = resources.secrets, resources.sender
        if secrets is None or sender is None:
            return {"sent": 0, "failed": 0, "tenants_en_echec": 0}
        outcome = await for_each_tenant(
            "dispatch-notifications",
            await notifications.tenants_with_channels(resources.db),
            lambda tenant_id: notifications.dispatch(
                resources.db, secrets, tenant_id, sender, app_url=resources.app_url
            ),
        )
        return {**add_up(outcome.results, ("sent", "failed")), "tenants_en_echec": outcome.failed}

    return await ctx.step.run("envoyer", send)


@inngest_client.create_function(
    fn_id="dispatch-webhooks",
    trigger=inngest.TriggerCron(cron="* * * * *"),
    concurrency=[inngest.Concurrency(limit=1)],
)
async def dispatch_webhooks(ctx: inngest.Context) -> dict[str, Any]:
    """Webhooks sortants (F-35), tirés du journal d'audit de chaque tenant."""

    async def send() -> dict[str, int]:
        resources = state.get()
        secrets = resources.secrets
        if secrets is None:
            return {"delivered": 0, "failed": 0, "tenants_en_echec": 0}
        outcome = await for_each_tenant(
            "dispatch-webhooks",
            await webhooks.tenants_with_webhooks(resources.db),
            lambda tenant_id: webhooks.dispatch(resources.db, secrets, tenant_id),
        )
        return {
            **add_up(outcome.results, ("delivered", "failed")),
            "tenants_en_echec": outcome.failed,
        }

    return await ctx.step.run("livrer", send)


@inngest_client.create_function(
    fn_id="purge-expired-data",
    trigger=inngest.TriggerCron(cron="17 3 * * *"),
)
async def purge_expired_data(ctx: inngest.Context) -> dict[str, int]:
    """Durées de conservation du chapitre 7 : prompts LLM, échantillons, exécutions."""

    async def purge() -> dict[str, int]:
        return await metrics.purge_expired(state.get().db)

    return await ctx.step.run("purger", purge)


@inngest_client.create_function(
    fn_id="erase-deleted-tenants",
    trigger=inngest.TriggerCron(cron="47 3 * * *"),
)
async def erase_deleted_tenants(ctx: inngest.Context) -> dict[str, int]:
    """Efface les tenants dont la suppression programmée est arrivée à terme (F-38)."""

    async def erase() -> list[str]:
        return [str(t) for t in await administration.erase_due_tenants(state.get().db)]

    return {"effaces": len(await ctx.step.run("effacer", erase))}


@inngest_client.create_function(
    fn_id="archive-audit-log",
    trigger=inngest.TriggerCron(cron="23 * * * *"),
    concurrency=[inngest.Concurrency(limit=1)],
)
async def archive_audit_log(ctx: inngest.Context) -> dict[str, int]:
    """Copie horaire du journal d'audit vers le stockage verrouillé en écriture (F-33)."""

    async def copy() -> dict[str, int]:
        resources = state.get()
        if resources.archive is None:
            return {"lots": 0, "echecs": 0}
        return await archive.archive_all(resources.db, resources.archive)

    return await ctx.step.run("copier", copy)


@inngest_client.create_function(
    fn_id="embed-memories",
    trigger=inngest.TriggerCron(cron="*/15 * * * *"),
    concurrency=[inngest.Concurrency(limit=1)],
)
async def embed_memories(ctx: inngest.Context) -> dict[str, int]:
    """Vecteurs de la mémoire d'incidents (F-28) : souvenirs nouveaux, ou réindexés après un
    changement de modèle d'embeddings."""

    async def embed() -> dict[str, int]:
        resources = state.get()
        gateway = resources.gateway
        if gateway is None:
            return {"tenants": 0, "vectorises": 0, "echecs": 0}
        tenants = await memory.tenants_with_embeddings(resources.db)
        outcome = await for_each_tenant(
            "embed-memories",
            tenants,
            lambda tenant_id: memory.embed_memories(resources.db, gateway, tenant_id),
        )
        return {
            "tenants": len(tenants),
            **add_up(outcome.results, ("vectorises",)),
            "echecs": outcome.failed,
        }

    return await ctx.step.run("vectoriser", embed)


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


functions = [
    ping,
    handle_incident,
    rollback_fix,
    relaunch_pipeline,
    poll_orchestrators,
    check_data_contracts,
    run_bench,
    dispatch_notifications,
    dispatch_webhooks,
    purge_expired_data,
    erase_deleted_tenants,
    archive_audit_log,
    embed_memories,
    resume_stalled_incidents,
]
