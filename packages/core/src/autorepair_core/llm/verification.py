"""Vérification d'un profil avant activation (chapitre 5) : connexion, sortie structurée,
latence, taille de contexte. Le client voit le résultat ; le profil n'est activé que s'il passe."""

import secrets as pysecrets
import time
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ValidationError

from autorepair_core.db import Database
from autorepair_core.llm.gateway import GUARD, LLMClient, frame_untrusted
from autorepair_core.llm.profiles import get_profile, secret_name
from autorepair_core.secrets import SecretNotFoundError, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

MIN_CONTEXT_TOKENS = 16_000


class _Echo(BaseModel):
    ok: bool
    echo: str


def context_window(provider: str, model: str) -> int | None:
    try:
        import litellm

        info = litellm.get_model_info(f"{provider}/{model}")
    except Exception:  # modèle inconnu de la table (auto-hébergé, récent)
        return None
    value = info.get("max_input_tokens") or info.get("max_tokens")
    return int(value) if value else None


async def verify_profile(
    db: Database,
    secrets: SecretStore,
    client: LLMClient,
    tenant_id: UUID,
    actor: Actor,
    profile_id: UUID,
) -> dict[str, Any]:
    async with db.tenant(tenant_id, actor.id) as conn:
        profile = await get_profile(conn, profile_id)
    try:
        api_key = (
            await secrets.get(tenant_id, secret_name(profile_id)) if profile.has_secret else None
        )
    except SecretNotFoundError:
        api_key = None

    nonce = pysecrets.token_hex(4)
    report: dict[str, Any] = {"connection": False, "structured_output": False}
    started = time.perf_counter()
    try:
        completion = await client.complete(
            profile,
            api_key,
            [
                {
                    "role": "system",
                    "content": f"{GUARD}\n\nRenvoie ok = true et recopie la valeur `nonce`.",
                },
                {"role": "user", "content": frame_untrusted({"nonce": nonce})},
            ],
            _Echo.model_json_schema(),
        )
        report["connection"] = True
        report["latency_ms"] = int((time.perf_counter() - started) * 1000)
        try:
            echo = _Echo.model_validate_json(completion.text)
            report["structured_output"] = echo.ok and echo.echo == nonce
        except ValidationError:
            report["structured_output"] = False
    except Exception as exc:
        report["error"] = type(exc).__name__

    window = context_window(profile.provider, profile.model)
    report["context_tokens"] = window
    report["context_sufficient"] = None if window is None else window >= MIN_CONTEXT_TOKENS
    passed = (
        report["connection"]
        and report["structured_output"]
        and report["context_sufficient"] is not False
    )
    report["passed"] = passed

    async with db.tenant(tenant_id, actor.id) as conn:
        await conn.execute(
            "update app.llm_profiles set verification = %s, verified_at = now(), enabled = %s, "
            "updated_at = now() where id = %s",
            (Jsonb(report), passed, profile_id),
        )
        await audit.record(
            conn, actor, "llm_profile.verified", "llm_profile", profile_id, {"passed": passed}
        )
    return report
