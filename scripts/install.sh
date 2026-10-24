#!/usr/bin/env bash
# Installation locale du pipeline auto-réparateur (développement).
#
#   scripts/install.sh            vérifie les prérequis, installe, démarre Supabase, écrit .env
#   scripts/install.sh --check    vérifie seulement les prérequis
#   scripts/install.sh --no-db    installe sans démarrer Supabase (PostgreSQL fourni à part)
#
# Le script peut être relancé sans risque : il ne remplace jamais une valeur déjà renseignée
# dans .env, et ne touche à aucune clé réelle (tout reste local).

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CHECK_ONLY=false
WITH_DB=true
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=true ;;
    --no-db) WITH_DB=false ;;
    -h | --help)
      sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Option inconnue : $arg (voir --help)" >&2
      exit 2
      ;;
  esac
done

if [ -t 1 ]; then
  BOLD=$'\033[1m' GREEN=$'\033[32m' RED=$'\033[31m' YELLOW=$'\033[33m' RESET=$'\033[0m'
else
  BOLD="" GREEN="" RED="" YELLOW="" RESET=""
fi
step() { printf '\n%s==> %s%s\n' "$BOLD" "$1" "$RESET"; }
ok() { printf '  %s✓%s %s\n' "$GREEN" "$RESET" "$1"; }
warn() { printf '  %s!%s %s\n' "$YELLOW" "$RESET" "$1"; }
fail() { printf '  %s✗%s %s\n' "$RED" "$RESET" "$1"; }

# Prérequis ------------------------------------------------------------------------------

version_at_least() { # version_at_least <installée> <minimale>
  [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n1)" = "$2" ]
}

step "Prérequis"
missing=0

if command -v uv >/dev/null 2>&1; then
  uv_version="$(uv --version | awk '{print $2}')"
  if version_at_least "$uv_version" "0.9.0"; then ok "uv $uv_version"; else
    fail "uv $uv_version : 0.9 ou plus requis (uv self update)"; missing=1
  fi
else
  fail "uv absent : curl -LsSf https://astral.sh/uv/install.sh | sh"; missing=1
fi

if command -v node >/dev/null 2>&1; then
  node_version="$(node --version | sed 's/^v//')"
  if version_at_least "$node_version" "22.0.0"; then ok "Node.js $node_version"; else
    fail "Node.js $node_version : 22 ou plus requis"; missing=1
  fi
else
  fail "Node.js absent : https://nodejs.org (version 22 ou plus)"; missing=1
fi

if command -v pnpm >/dev/null 2>&1; then
  ok "pnpm $(pnpm --version)"
elif command -v corepack >/dev/null 2>&1; then
  warn "pnpm absent : activation par corepack"
  if ! $CHECK_ONLY; then corepack enable && ok "pnpm $(pnpm --version)"; fi
else
  fail "pnpm absent : npm install -g corepack && corepack enable"; missing=1
fi

for tool in make git; do
  if command -v "$tool" >/dev/null 2>&1; then ok "$tool"; else
    fail "$tool absent"; missing=1
  fi
done

if $WITH_DB; then
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    ok "Docker (pour Supabase local)"
  else
    fail "Docker absent ou arrêté : requis pour Supabase local (sinon --no-db)"; missing=1
  fi
fi

if [ "$missing" -ne 0 ]; then
  printf '\n%sInstallez les éléments manquants, puis relancez le script.%s\n' "$RED" "$RESET"
  exit 1
fi
if $CHECK_ONLY; then
  printf '\n%sTous les prérequis sont présents.%s\n' "$GREEN" "$RESET"
  exit 0
fi

# Dépendances et .env ---------------------------------------------------------------------

step "Dépendances Python et JavaScript, fichier .env"
make setup

# Supabase local --------------------------------------------------------------------------

if $WITH_DB; then
  step "Supabase local (PostgreSQL, Auth, boîte mail de test)"
  pnpm supabase start
  # Le premier démarrage applique migrations et données de développement ; ensuite, seules
  # les migrations nouvelles sont appliquées (jamais de remise à zéro : `make db-reset`).
  step "Migrations en attente"
  pnpm supabase migration up
  step "Clés de Supabase local et variables de l'interface web"
  uv run python scripts/configure.py --from-supabase
else
  warn "Supabase non démarré : renseignez DATABASE_URL et les clés Supabase dans .env"
fi

# Vérification ----------------------------------------------------------------------------

step "Vérification"
uv run python - <<'PY'
from autorepair_core import get_settings

settings = get_settings()
assert settings.secrets_master_key is not None, "SECRETS_MASTER_KEY manquante"
print(f"  configuration lue : environnement {settings.app_env}, base {settings.database_url.split('@')[-1]}")
PY

cat <<EOF

${GREEN}${BOLD}Installation terminée.${RESET}

Lancer tous les services :   make dev
  API        http://127.0.0.1:8000/docs
  Interface  http://localhost:3000
  Inngest    http://127.0.0.1:8288
  E-mails    http://127.0.0.1:54324  (liens de connexion envoyés en local)

Contrôles avant un commit :  make check
Guide complet :              docs/INSTALLATION.md
EOF
