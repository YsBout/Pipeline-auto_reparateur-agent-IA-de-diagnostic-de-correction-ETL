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

for tool in make openssl git; do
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

# Renseigne une variable de .env seulement si elle est vide ou absente.
set_env() { # set_env <fichier> <NOM> <valeur>
  local file="$1" name="$2" value="$3"
  [ -n "$value" ] || return 0
  touch "$file"
  if grep -q "^${name}=." "$file"; then return 0; fi
  grep -v "^${name}=" "$file" >"$file.tmp" || true
  printf '%s=%s\n' "$name" "$value" >>"$file.tmp"
  mv "$file.tmp" "$file"
  ok "$name renseigné dans ${file#"$ROOT"/}"
}

# Supabase local --------------------------------------------------------------------------

if $WITH_DB; then
  step "Supabase local (PostgreSQL, Auth, boîte mail de test)"
  pnpm supabase start
  status="$(pnpm --silent supabase status -o env 2>/dev/null || true)"
  read_status() { printf '%s\n' "$status" | sed -n "s/^$1=\"\{0,1\}\([^\"]*\)\"\{0,1\}$/\1/p" | head -n1; }
  anon="$(read_status ANON_KEY)"
  service="$(read_status SERVICE_ROLE_KEY)"
  jwt="$(read_status JWT_SECRET)"
  set_env .env SUPABASE_ANON_KEY "$anon"
  set_env .env SUPABASE_SERVICE_ROLE_KEY "$service"
  set_env .env SUPABASE_JWT_SECRET "$jwt"
  set_env .env NEXT_PUBLIC_SUPABASE_ANON_KEY "$anon"
  # Le premier démarrage applique migrations et données de développement ; ensuite, seules
  # les migrations nouvelles sont appliquées (jamais de remise à zéro : `make db-reset`).
  step "Migrations en attente"
  pnpm supabase migration up
else
  warn "Supabase non démarré : renseignez DATABASE_URL et les clés Supabase dans .env"
fi

# Interface web : Next.js lit apps/web/.env.local, pas le .env de la racine.
step "Variables de l'interface web (apps/web/.env.local)"
for name in NEXT_PUBLIC_API_URL NEXT_PUBLIC_SUPABASE_URL NEXT_PUBLIC_SUPABASE_ANON_KEY; do
  value="$(sed -n "s/^${name}=//p" .env | head -n1)"
  set_env apps/web/.env.local "$name" "$value"
done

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

Lancer tous les services :   make -j4 dev
  API        http://127.0.0.1:8000/docs
  Interface  http://localhost:3000
  Inngest    http://127.0.0.1:8288
  E-mails    http://127.0.0.1:54324  (liens de connexion envoyés en local)

Contrôles avant un commit :  make check
Guide complet :              docs/INSTALLATION.md
EOF
