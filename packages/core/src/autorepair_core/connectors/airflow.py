"""Connecteur Airflow (F-03) : lecture des DAG runs, des tâches et des logs, relance d'un DAG.

API REST stable : v1 (Airflow 2) ou v2 (Airflow 3). Authentification par utilisateur et mot
de passe (basic) ou par jeton (bearer). Le compte n'a besoin que de la lecture et du
déclenchement de DAG : jamais de modification de code ni de variable.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from urllib.parse import quote

import httpx

ApiVersion = Literal["v1", "v2"]
MAX_LOG_CHARACTERS = 512_000


class AirflowError(Exception):
    pass


@dataclass(frozen=True)
class DagRun:
    dag_id: str
    run_id: str
    state: str
    start_date: datetime | None
    end_date: datetime | None


@dataclass(frozen=True)
class FailedTask:
    task_id: str
    try_number: int


def _date(value: Any) -> datetime | None:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None


class AirflowClient:
    def __init__(
        self,
        base_url: str,
        *,
        api_version: ApiVersion = "v1",
        username: str | None = None,
        password: str | None = None,
        token: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 30,
    ) -> None:
        auth = httpx.BasicAuth(username, password) if username and password else None
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._version = api_version
        self._http = httpx.AsyncClient(
            base_url=f"{base_url.rstrip('/')}/api/{api_version}",
            auth=auth,
            headers=headers,
            transport=transport,
            timeout=timeout,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._http.get(path, **kwargs)
        except httpx.HTTPError as exc:
            raise AirflowError(f"Airflow injoignable : {type(exc).__name__}") from exc
        if response.status_code in (401, 403):
            raise AirflowError("authentification Airflow refusée")
        if response.is_error:
            raise AirflowError(f"Airflow a répondu {response.status_code} sur {path}")
        return response

    async def check(self) -> None:
        """Sonde de santé : l'API répond et les identifiants sont acceptés."""
        await self._get("/dags", params={"limit": 1})

    async def finished_runs(
        self, dag_id: str, since: datetime | None, limit: int = 50
    ) -> list[DagRun]:
        params: list[tuple[str, str | int]] = [
            ("state", "failed"),
            ("state", "success"),
            ("limit", limit),
            ("order_by", "end_date"),
        ]
        if since is not None:
            params.append(("end_date_gte", since.isoformat()))
        body = (await self._get(f"/dags/{quote(dag_id, safe='')}/dagRuns", params=params)).json()
        return [
            DagRun(
                dag_id=dag_id,
                run_id=str(run["dag_run_id"]),
                state=str(run["state"]),
                start_date=_date(run.get("start_date")),
                end_date=_date(run.get("end_date")),
            )
            for run in body.get("dag_runs", [])
        ]

    async def failed_tasks(self, run: DagRun) -> list[FailedTask]:
        path = (
            f"/dags/{quote(run.dag_id, safe='')}/dagRuns/{quote(run.run_id, safe='')}/taskInstances"
        )
        body = (await self._get(path)).json()
        return [
            FailedTask(task_id=str(t["task_id"]), try_number=max(int(t.get("try_number") or 1), 1))
            for t in body.get("task_instances", [])
            if t.get("state") == "failed"
        ]

    async def task_log(self, run: DagRun, task: FailedTask) -> str:
        path = (
            f"/dags/{quote(run.dag_id, safe='')}/dagRuns/{quote(run.run_id, safe='')}"
            f"/taskInstances/{quote(task.task_id, safe='')}/logs/{task.try_number}"
        )
        response = await self._get(
            path, params={"full_content": "true"}, headers={"Accept": "text/plain"}
        )
        return response.text[-MAX_LOG_CHARACTERS:]

    async def trigger(self, dag_id: str, conf: dict[str, Any]) -> str:
        """Relance du DAG (F-25) après application d'un correctif."""
        body: dict[str, Any] = {"conf": conf}
        if self._version == "v2":
            body["logical_date"] = None
        try:
            response = await self._http.post(f"/dags/{quote(dag_id, safe='')}/dagRuns", json=body)
        except httpx.HTTPError as exc:
            raise AirflowError(f"Airflow injoignable : {type(exc).__name__}") from exc
        if response.is_error:
            raise AirflowError(f"relance refusée par Airflow : {response.status_code}")
        return str(response.json()["dag_run_id"])
