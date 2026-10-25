"""Orchestrateurs scrutés (F-03, F-04) : Airflow, Prefect, Dagster et dbt Cloud.

Chacun expose les mêmes trois opérations à l'agent : sonde de santé, runs terminés d'un
pipeline depuis une date (avec les logs de l'échec), relance après correctif (F-25). Le compte
fourni n'a besoin que de la lecture et du déclenchement : jamais de modification de code, de
variable ou de configuration. dbt Core, sans API, passe par le webhook générique.

Identifiant externe du pipeline : DAG (Airflow), identifiant de déploiement (Prefect), nom du
job (Dagster), identifiant numérique du job (dbt Cloud).
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Protocol

import httpx
from pydantic import BaseModel, StringConstraints

from autorepair_core.connectors.airflow import MAX_LOG_CHARACTERS, AirflowClient, AirflowError

RunState = Literal["success", "failed"]
_URL = Annotated[str, StringConstraints(max_length=500, pattern=r"^https?://")]


class OrchestratorError(Exception):
    pass


@dataclass(frozen=True)
class FinishedRun:
    run_id: str
    state: RunState
    start_date: datetime | None
    end_date: datetime | None
    task_id: str | None = None
    logs: str | None = None


class Orchestrator(Protocol):
    async def check(self) -> None: ...
    async def finished_runs(self, pipeline: str, since: datetime | None) -> list[FinishedRun]: ...
    async def trigger(self, pipeline: str, conf: dict[str, Any]) -> str: ...
    async def close(self) -> None: ...


def _date(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, UTC)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


class _Http:
    """Client HTTP commun : erreurs traduites, jamais de redirection suivie (le secret ne
    part pas vers un autre hôte)."""

    def __init__(
        self,
        name: str,
        base_url: str,
        headers: dict[str, str],
        transport: httpx.AsyncBaseTransport | None,
    ) -> None:
        self._name = name
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers=headers, transport=transport, timeout=30
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise OrchestratorError(f"{self._name} injoignable : {type(exc).__name__}") from exc
        if response.status_code in (401, 403):
            raise OrchestratorError(f"authentification {self._name} refusée")
        if response.is_error:
            raise OrchestratorError(
                f"{self._name} a répondu {response.status_code} sur {path.split('?')[0]}"
            )
        return response


# Airflow -------------------------------------------------------------------------------


class AirflowOrchestrator:
    """Adaptateur du client Airflow (F-03) à l'interface commune."""

    def __init__(self, client: AirflowClient) -> None:
        self._client = client

    async def close(self) -> None:
        await self._client.close()

    async def check(self) -> None:
        try:
            await self._client.check()
        except AirflowError as exc:
            raise OrchestratorError(str(exc)) from exc

    async def finished_runs(self, pipeline: str, since: datetime | None) -> list[FinishedRun]:
        try:
            runs: list[FinishedRun] = []
            for run in await self._client.finished_runs(pipeline, since):
                task_id = logs = None
                if run.state == "failed":
                    tasks = await self._client.failed_tasks(run)
                    if tasks:
                        task_id = tasks[0].task_id
                        logs = await self._client.task_log(run, tasks[0])
                runs.append(
                    FinishedRun(
                        run_id=run.run_id,
                        state="success" if run.state == "success" else "failed",
                        start_date=run.start_date,
                        end_date=run.end_date,
                        task_id=task_id,
                        logs=logs,
                    )
                )
            return runs
        except AirflowError as exc:
            raise OrchestratorError(str(exc)) from exc

    async def trigger(self, pipeline: str, conf: dict[str, Any]) -> str:
        try:
            return await self._client.trigger(pipeline, conf)
        except AirflowError as exc:
            raise OrchestratorError(str(exc)) from exc


# Prefect -------------------------------------------------------------------------------


class PrefectConfig(BaseModel):
    # Prefect Cloud : https://api.prefect.cloud/api/accounts/<compte>/workspaces/<espace> ;
    # serveur Prefect : http(s)://hôte:4200/api.
    api_url: _URL


_PREFECT_FINAL = {"COMPLETED": "success", "FAILED": "failed", "CRASHED": "failed"}


class PrefectClient:
    """API REST de Prefect 2 et 3 ; clé d'API en Bearer (facultative pour un serveur privé)."""

    def __init__(
        self,
        config: PrefectConfig,
        api_key: str | None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = _Http("Prefect", config.api_url, headers, transport)

    async def close(self) -> None:
        await self._http.close()

    async def check(self) -> None:
        await self._http.request("POST", "/deployments/filter", json={"limit": 1})

    async def finished_runs(self, pipeline: str, since: datetime | None) -> list[FinishedRun]:
        flow_filter: dict[str, Any] = {
            "deployment_id": {"any_": [pipeline]},
            "state": {"type": {"any_": list(_PREFECT_FINAL)}},
        }
        if since is not None:
            flow_filter["end_time"] = {"after_": since.isoformat()}
        body = {"flow_runs": flow_filter, "sort": "END_TIME_DESC", "limit": 50}
        runs = (await self._http.request("POST", "/flow_runs/filter", json=body)).json()
        result: list[FinishedRun] = []
        for run in runs:
            state = _PREFECT_FINAL.get(str((run.get("state") or {}).get("type")), "failed")
            logs = None
            if state == "failed":
                logs = await self._logs(str(run["id"]))
            result.append(
                FinishedRun(
                    run_id=str(run["id"]),
                    state=state,  # type: ignore[arg-type]
                    start_date=_date(run.get("start_time")),
                    end_date=_date(run.get("end_time")),
                    logs=logs,
                )
            )
        return result

    async def _logs(self, flow_run_id: str) -> str:
        body = {
            "logs": {"flow_run_id": {"any_": [flow_run_id]}},
            "sort": "TIMESTAMP_ASC",
            "limit": 200,
        }
        entries = (await self._http.request("POST", "/logs/filter", json=body)).json()
        text = "\n".join(str(entry.get("message", "")) for entry in entries)
        return text[-MAX_LOG_CHARACTERS:]

    async def trigger(self, pipeline: str, conf: dict[str, Any]) -> str:
        response = await self._http.request(
            "POST",
            f"/deployments/{pipeline}/create_flow_run",
            json={"tags": ["autorepair"], "idempotency_key": conf.get("autorepair_fix_id")},
        )
        return str(response.json()["id"])


# Dagster -------------------------------------------------------------------------------


class DagsterConfig(BaseModel):
    # Dagster+ : https://<organisation>.dagster.cloud/<déploiement>/graphql ;
    # Dagster OSS : http(s)://hôte:3000/graphql.
    graphql_url: _URL
    repository_location: Annotated[str, StringConstraints(max_length=200)] | None = None
    repository_name: Annotated[str, StringConstraints(max_length=200)] = "__repository__"


_RUNS = """
query Runs($job: String!, $after: Float) {
  runsOrError(filter: {pipelineName: $job, statuses: [SUCCESS, FAILURE], updatedAfter: $after},
              limit: 50) {
    __typename
    ... on Runs { results { runId status startTime endTime } }
    ... on PythonError { message }
  }
}"""
_LOGS = """
query Logs($runId: ID!) {
  logsForRun(runId: $runId) {
    __typename
    ... on EventConnection {
      events {
        __typename
        ... on MessageEvent { message stepKey }
        ... on ExecutionStepFailureEvent { stepKey error { message stack } }
      }
    }
  }
}"""
_LAUNCH = """
mutation Launch($params: ExecutionParams!) {
  launchRun(executionParams: $params) {
    __typename
    ... on LaunchRunSuccess { run { runId } }
    ... on PythonError { message }
  }
}"""


class DagsterClient:
    """API GraphQL de Dagster (OSS ou Dagster+) ; jeton Dagster+ facultatif."""

    def __init__(
        self,
        config: DagsterConfig,
        token: str | None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"Dagster-Cloud-Api-Token": token} if token else {}
        self._config = config
        self._http = _Http("Dagster", config.graphql_url, headers, transport)

    async def close(self) -> None:
        await self._http.close()

    async def _query(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        response = await self._http.request(
            "POST", "", json={"query": query, "variables": variables}
        )
        body = response.json()
        if body.get("errors"):
            raise OrchestratorError(f"Dagster : {body['errors'][0].get('message', 'erreur')}")
        data: dict[str, Any] = body.get("data") or {}
        return data

    async def check(self) -> None:
        await self._query("query { version }", {})

    async def finished_runs(self, pipeline: str, since: datetime | None) -> list[FinishedRun]:
        data = await self._query(
            _RUNS, {"job": pipeline, "after": since.timestamp() if since else None}
        )
        runs = data.get("runsOrError") or {}
        if runs.get("__typename") != "Runs":
            raise OrchestratorError(f"Dagster : {runs.get('message', 'runs illisibles')}")
        result: list[FinishedRun] = []
        for run in runs.get("results", []):
            failed = run.get("status") == "FAILURE"
            task_id = logs = None
            if failed:
                task_id, logs = await self._failure(str(run["runId"]))
            result.append(
                FinishedRun(
                    run_id=str(run["runId"]),
                    state="failed" if failed else "success",
                    start_date=_date(run.get("startTime")),
                    end_date=_date(run.get("endTime")),
                    task_id=task_id,
                    logs=logs,
                )
            )
        return result

    async def _failure(self, run_id: str) -> tuple[str | None, str]:
        data = await self._query(_LOGS, {"runId": run_id})
        events = (data.get("logsForRun") or {}).get("events") or []
        lines: list[str] = []
        step: str | None = None
        for event in events:
            if event.get("__typename") == "ExecutionStepFailureEvent":
                step = step or event.get("stepKey")
                error = event.get("error") or {}
                lines.append(str(error.get("message", "")))
                lines.extend(str(frame) for frame in error.get("stack") or [])
            elif event.get("message"):
                lines.append(str(event["message"]))
        return step, "\n".join(lines)[-MAX_LOG_CHARACTERS:]

    async def trigger(self, pipeline: str, conf: dict[str, Any]) -> str:
        if not self._config.repository_location:
            raise OrchestratorError("Dagster : emplacement du dépôt de code non renseigné")
        selector = {
            "repositoryLocationName": self._config.repository_location,
            "repositoryName": self._config.repository_name,
            "jobName": pipeline,
        }
        params = {
            "selector": selector,
            "executionMetadata": {
                "tags": [{"key": "autorepair_fix_id", "value": str(conf.get("autorepair_fix_id"))}]
            },
        }
        launched = (await self._query(_LAUNCH, {"params": params})).get("launchRun") or {}
        if launched.get("__typename") != "LaunchRunSuccess":
            raise OrchestratorError(f"relance refusée par Dagster : {launched.get('__typename')}")
        return str(launched["run"]["runId"])


# dbt Cloud -----------------------------------------------------------------------------


class DbtCloudConfig(BaseModel):
    # Adresse d'accès du compte : https://cloud.getdbt.com, https://emea.dbt.com…
    base_url: _URL = "https://cloud.getdbt.com"
    account_id: int


# Statuts d'un run dbt Cloud : 10 réussi, 20 en erreur, 30 annulé.
_DBT_FINAL = {10: "success", 20: "failed"}


class DbtCloudClient:
    """API v2 de dbt Cloud ; jeton de service (droits « Job Admin » ou « Job Runner »)."""

    def __init__(
        self,
        config: DbtCloudConfig,
        token: str | None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not token:
            raise OrchestratorError("dbt Cloud : jeton de service requis")
        self._http = _Http(
            "dbt Cloud",
            f"{config.base_url.rstrip('/')}/api/v2/accounts/{config.account_id}",
            {"Authorization": f"Token {token}", "Accept": "application/json"},
            transport,
        )

    async def close(self) -> None:
        await self._http.close()

    async def check(self) -> None:
        await self._http.request("GET", "/jobs/", params={"limit": 1})

    async def finished_runs(self, pipeline: str, since: datetime | None) -> list[FinishedRun]:
        if not pipeline.isdigit():
            raise OrchestratorError(f"dbt Cloud : identifiant de job invalide : {pipeline}")
        params: list[tuple[str, str | int]] = [
            ("job_definition_id", pipeline),
            ("order_by", "-finished_at"),
            ("limit", 50),
        ]
        body = (await self._http.request("GET", "/runs/", params=params)).json()
        result: list[FinishedRun] = []
        for run in body.get("data") or []:
            state = _DBT_FINAL.get(int(run.get("status") or 0))
            finished = _date(run.get("finished_at"))
            if state is None or (since is not None and finished is not None and finished < since):
                continue
            task_id = logs = None
            if state == "failed":
                task_id, logs = await self._failure(int(run["id"]))
            result.append(
                FinishedRun(
                    run_id=str(run["id"]),
                    state=state,  # type: ignore[arg-type]
                    start_date=_date(run.get("started_at")),
                    end_date=finished,
                    task_id=task_id,
                    logs=logs,
                )
            )
        return result

    async def _failure(self, run_id: int) -> tuple[str | None, str]:
        body = (
            await self._http.request(
                "GET", f"/runs/{run_id}/", params={"include_related": '["run_steps"]'}
            )
        ).json()
        steps = (body.get("data") or {}).get("run_steps") or []
        failed = [s for s in steps if int(s.get("status") or 0) == 20] or steps[-1:]
        if not failed:
            return None, ""
        step = failed[0]
        return str(step.get("name") or "") or None, str(step.get("logs") or "")[
            -MAX_LOG_CHARACTERS:
        ]

    async def trigger(self, pipeline: str, conf: dict[str, Any]) -> str:
        response = await self._http.request(
            "POST",
            f"/jobs/{pipeline}/run/",
            json={
                "cause": "Pipeline auto-réparateur : vérification du correctif "
                f"{conf.get('autorepair_fix_id')}"
            },
        )
        return str(response.json()["data"]["id"])
