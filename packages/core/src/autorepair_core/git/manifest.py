"""Création de l'application GitHub par un manifeste (F-06), sans recopier de réglage à la main.

GitHub reçoit un manifeste qui décrit l'App (permissions, adresses de retour, webhook), la
crée après un clic de l'utilisateur sur son compte ou son organisation, puis renvoie un code
à usage unique. Ce code s'échange contre l'identifiant, la clé privée, les identifiants OAuth
et le secret du webhook, écrits directement dans `.env`.
"""

import html
import json
import secrets
from pathlib import Path
from typing import Any

import httpx

GITHUB_URL = "https://github.com"
API_URL = "https://api.github.com"
ENV_KEYS = (
    "GITHUB_APP_ID",
    "GITHUB_APP_SLUG",
    "GITHUB_APP_PRIVATE_KEY",
    "GITHUB_CLIENT_ID",
    "GITHUB_CLIENT_SECRET",
    "GITHUB_WEBHOOK_SECRET",
)


class ManifestError(Exception):
    pass


def build_manifest(
    *, name: str, app_url: str, redirect_url: str, webhook_url: str | None = None
) -> dict[str, Any]:
    """Manifeste de l'App : contenu et Pull Requests en écriture, rien d'autre ; installation
    vérifiée par OAuth ; webhook seulement si une adresse publique est donnée."""
    app_url = app_url.rstrip("/")
    built: dict[str, Any] = {
        "name": name,
        "url": app_url,
        "redirect_url": redirect_url,
        "callback_urls": [f"{app_url}/git/github/callback"],
        "request_oauth_on_install": True,
        "public": False,
        "default_permissions": {
            "contents": "write",
            "pull_requests": "write",
            "metadata": "read",
        },
    }
    # GitHub refuse toute adresse de webhook non joignable depuis Internet, même inactive :
    # sans adresse publique, l'App est créée sans webhook (décisions prises dans l'interface).
    if webhook_url:
        built["hook_attributes"] = {"url": webhook_url, "active": True}
        built["default_events"] = ["pull_request"]
    return built


def creation_url(state: str, organization: str | None = None) -> str:
    """Page GitHub qui reçoit le manifeste : compte personnel ou organisation."""
    base = (
        f"{GITHUB_URL}/organizations/{organization}/settings/apps/new"
        if organization
        else f"{GITHUB_URL}/settings/apps/new"
    )
    return f"{base}?state={state}"


def new_state() -> str:
    return secrets.token_urlsafe(24)


def convert(code: str, transport: httpx.BaseTransport | None = None) -> dict[str, str]:
    """Échange le code de retour contre les identifiants de l'App (valable une heure)."""
    if not code.isalnum() or len(code) > 100:
        raise ManifestError("code de retour GitHub invalide")
    with httpx.Client(base_url=API_URL, transport=transport, timeout=30) as client:
        response = client.post(
            f"/app-manifests/{code}/conversions",
            headers={"Accept": "application/vnd.github+json"},
        )
    if response.status_code != 201:
        raise ManifestError(f"GitHub a refusé la conversion du manifeste : {response.status_code}")
    app = response.json()
    return {
        "GITHUB_APP_ID": str(app["id"]),
        "GITHUB_APP_SLUG": str(app["slug"]),
        "GITHUB_APP_PRIVATE_KEY": str(app["pem"]).strip(),
        "GITHUB_CLIENT_ID": str(app["client_id"]),
        "GITHUB_CLIENT_SECRET": str(app["client_secret"]),
        "GITHUB_WEBHOOK_SECRET": str(app.get("webhook_secret") or ""),
    }


def write_env(path: Path, values: dict[str, str]) -> None:
    """Remplace (ou ajoute) les variables dans `.env`, en gardant le reste du fichier. Une
    valeur sur plusieurs lignes (la clé privée) est écrite entre guillemets."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    kept: list[str] = []
    skipping = False
    for line in lines:
        if skipping:
            skipping = not line.rstrip().endswith('"')
            continue
        name = line.split("=", 1)[0].strip()
        if "=" in line and name in values:
            value = line.split("=", 1)[1]
            # Ancienne valeur multiligne entre guillemets : sauter jusqu'au guillemet fermant.
            skipping = value.startswith('"') and not (
                len(value) > 1 and value.rstrip().endswith('"')
            )
            continue
        kept.append(line)
    for name, value in values.items():
        kept.append(f'{name}="{value}"' if "\n" in value else f"{name}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(kept) + "\n")


def form_page(action: str, manifest: dict[str, Any]) -> str:
    """Page locale qui envoie le manifeste à GitHub (formulaire soumis automatiquement)."""
    payload = html.escape(json.dumps(manifest), quote=True)
    return (
        "<!doctype html><meta charset='utf-8'><title>Création de l'App GitHub</title>"
        "<body style='font-family:sans-serif;max-width:36rem;margin:4rem auto'>"
        "<p>Redirection vers GitHub pour créer l'application du pipeline auto-réparateur…</p>"
        f"<form id='f' method='post' action='{action}'>"
        f"<input type='hidden' name='manifest' value=\"{payload}\">"
        "<button type='submit'>Continuer vers GitHub</button></form>"
        "<script>document.getElementById('f').submit()</script></body>"
    )
