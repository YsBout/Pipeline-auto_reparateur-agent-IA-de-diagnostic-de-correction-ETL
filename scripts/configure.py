"""Configuration locale, identique sous Linux, macOS et Windows.

    uv run python scripts/configure.py                  .env et apps/web/.env.local
    uv run python scripts/configure.py --from-supabase  et les clés de Supabase local

Crée `.env` depuis `.env.example`, génère les secrets locaux (clé maître des secrets, secret de
signature), reporte les clés de Supabase local et écrit `apps/web/.env.local` : Next.js ne lit
pas le `.env` de la racine. Une valeur déjà renseignée n'est jamais remplacée.
"""

import argparse
import base64
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"
WEB_ENV = ROOT / "apps" / "web" / ".env.local"
WEB_KEYS = (
    "NEXT_PUBLIC_API_URL",
    "NEXT_PUBLIC_SUPABASE_URL",
    "NEXT_PUBLIC_SUPABASE_ANON_KEY",
    "NEXT_PUBLIC_SENTRY_DSN",
    "NEXT_PUBLIC_APP_RELEASE",
    "NEXT_PUBLIC_APP_ENV",
    "NEXT_PUBLIC_AUTH_PROVIDERS",
)
# Clé de `supabase status -o env` -> variables de .env qui la reçoivent.
# Développement : réglages de la démonstration (bouton « Lancer une démo »).
WORKSPACES = ROOT / ".simulation" / "workspaces"
LOCAL_ADMIN_URL = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
SUPABASE_KEYS = {
    "ANON_KEY": ("SUPABASE_ANON_KEY", "NEXT_PUBLIC_SUPABASE_ANON_KEY"),
    "SERVICE_ROLE_KEY": ("SUPABASE_SERVICE_ROLE_KEY",),
    "JWT_SECRET": ("SUPABASE_JWT_SECRET",),
}


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                values[name.strip()] = value.strip().strip('"')
    return values


def set_env(path: Path, name: str, value: str) -> bool:
    """Renseigne `name` s'il est vide ou absent ; garde l'ordre et les commentaires du fichier."""
    if not value:
        return False
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    for index, line in enumerate(lines):
        if line.startswith(f"{name}="):
            if line.split("=", 1)[1].strip():
                return False
            lines[index] = f"{name}={value}"
            break
    else:
        lines.append(f"{name}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Fins de ligne Unix, même sous Windows : les outils du projet les attendent.
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
    print(f"  ✓ {name} renseigné dans {path.relative_to(ROOT).as_posix()}")
    return True


def ensure_dev_defaults() -> bool:
    """Réglages de la démonstration en développement ; vrai si .env a changé.

    N'écrit que des valeurs vides ou absentes, et rien hors de APP_ENV=development."""
    if read_env(ENV).get("APP_ENV", "development") != "development":
        return False
    changed = set_env(ENV, "DEV_WORKSPACES_DIR", WORKSPACES.as_posix())
    return set_env(ENV, "DEMO_ADMIN_DATABASE_URL", LOCAL_ADMIN_URL) or changed


def supabase_status() -> dict[str, str]:
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        sys.exit("pnpm introuvable : activez-le avec `corepack enable`")
    result = subprocess.run(  # noqa: S603 (commande fixe, sans entrée extérieure)
        [pnpm, "--silent", "supabase", "status", "-o", "env"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        sys.exit("Supabase local ne répond pas : démarrez-le (`pnpm supabase start`)")
    status: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if "=" in line:
            name, value = line.split("=", 1)
            status[name.strip()] = value.strip().strip('"')
    return status


def main() -> None:
    # Console Windows en cp1252 : les symboles passent quand même.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--from-supabase", action="store_true", help="reporter les clés de Supabase local"
    )
    args = parser.parse_args()

    if not ENV.exists():
        shutil.copyfile(ROOT / ".env.example", ENV)
        print("  ✓ .env créé depuis .env.example")
    set_env(ENV, "SECRETS_MASTER_KEY", base64.b64encode(secrets.token_bytes(32)).decode())
    set_env(ENV, "APP_SIGNING_SECRET", base64.b64encode(secrets.token_bytes(32)).decode())
    ensure_dev_defaults()

    if args.from_supabase:
        status = supabase_status()
        for key, names in SUPABASE_KEYS.items():
            for name in names:
                set_env(ENV, name, status.get(key, ""))

    values = read_env(ENV)
    for name in WEB_KEYS:
        set_env(WEB_ENV, name, values.get(name, ""))
    print("  ✓ configuration à jour")


if __name__ == "__main__":
    main()
