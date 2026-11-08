"""Erreurs applicatives vers Sentry (chapitre 11) : regroupement, version, tenant touché.

Rien ne part sans `SENTRY_DSN`. Aucune donnée client en clair : ni corps de requête, ni
cookies, ni en-têtes d'authentification, ni variables locales ; les messages d'erreur, qui
peuvent citer une valeur (une contrainte violée, un log), passent par le masqueur.
"""

from typing import Any
from uuid import UUID

import inngest
import sentry_sdk

from autorepair_core.config import Settings
from autorepair_core.privacy.masking import Masker

_DROPPED_HEADERS = {"authorization", "cookie", "x-api-key", "x-hub-signature-256"}


def _mask(value: Any) -> Any:
    return Masker().text(value) if isinstance(value, str) else value


def scrub(event: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Filtre appliqué à chaque événement avant l'envoi."""
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("data", None)
        request.pop("cookies", None)
        request.pop("query_string", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {
                k: v for k, v in headers.items() if k.lower() not in _DROPPED_HEADERS
            }
    for exception in (event.get("exception") or {}).get("values") or []:
        exception["value"] = _mask(exception.get("value"))
        for frame in (exception.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    if isinstance(event.get("message"), str):
        event["message"] = _mask(event["message"])
    logentry = event.get("logentry")
    if isinstance(logentry, dict):
        logentry["message"] = _mask(logentry.get("message"))
        logentry.pop("params", None)
    for crumb in (event.get("breadcrumbs") or {}).get("values") or []:
        crumb["message"] = _mask(crumb.get("message"))
        crumb.pop("data", None)
    return event


def init_sentry(settings: Settings, service: str) -> bool:
    """Active Sentry pour ce service (api, worker) ; renvoie False sans DSN."""
    if settings.sentry_dsn is None:
        return False
    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value(),
        environment=settings.app_env.value,
        release=settings.app_release,
        server_name=service,
        include_local_variables=False,
        max_request_body_size="never",
        traces_sample_rate=settings.sentry_traces_sample_rate,
        before_send=scrub,  # type: ignore[arg-type]
        before_send_transaction=scrub,  # type: ignore[arg-type]
    )
    sentry_sdk.set_tag("service", service)
    return True


def tag(*, tenant_id: UUID | None = None, incident_id: UUID | None = None) -> None:
    """Étiquette les erreurs de la requête ou de l'étape en cours ; sans effet sans Sentry."""
    if tenant_id is not None:
        sentry_sdk.set_tag("tenant_id", str(tenant_id))
    if incident_id is not None:
        sentry_sdk.set_tag("incident_id", str(incident_id))


def report(exc: BaseException, *, tenant_id: UUID | None = None, job: str | None = None) -> None:
    """Signale une erreur traitée sans relance (un tenant en échec dans une tâche qui en sert
    plusieurs) ; sans effet sans Sentry."""
    with sentry_sdk.new_scope() as scope:
        if tenant_id is not None:
            scope.set_tag("tenant_id", str(tenant_id))
        if job is not None:
            scope.set_tag("job", job)
        sentry_sdk.capture_exception(exc)


class SentryMiddleware(inngest.Middleware):
    """Erreurs des étapes Inngest vers Sentry. Le SDK Inngest les intercepte pour retenter
    l'étape : sans ce relais, elles n'atteindraient jamais Sentry."""

    async def transform_output(self, result: inngest.TransformOutputResult) -> None:
        if result.error is None:
            return
        with sentry_sdk.new_scope() as scope:
            if result.step is not None:
                scope.set_tag("inngest_step", result.step.id)
            sentry_sdk.capture_exception(result.error)
