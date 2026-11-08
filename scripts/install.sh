#!/usr/bin/env bash
# Installation locale du pipeline auto-réparateur (développement).
#
#   scripts/install.sh               installe ce qui manque, les dépendances, Supabase, .env
#   scripts/install.sh --dry-run     montre ce qui serait installé, sans rien modifier
#   scripts/install.sh --check       vérifie seulement les prérequis
#   scripts/install.sh --no-install  n'installe aucun prérequis manquant (échoue à la place)
#   scripts/install.sh --no-db       sans Supabase local (PostgreSQL fourni à part)
#
# Les prérequis absents (uv, Node.js 22, pnpm) sont installés pour l'utilisateur seul, dans
# ~/.local, sans sudo ni modification du système ; l'archive de Node.js est vérifiée par sa
# somme SHA-256. Le script peut être relancé sans risque : il ne remplace jamais une valeur
# déjà renseignée dans .env et n'efface jamais la base.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CHECK_ONLY=false
DRY_RUN=false
AUTO_INSTALL=true
WITH_DB=true
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=true; AUTO_INSTALL=false ;;
    --dry-run) DRY_RUN=true ;;
    --no-install) AUTO_INSTALL=false ;;
    --no-db) WITH_DB=false ;;
    -h | --help)
      sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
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
plan() { printf '  %s→%s %s\n' "$YELLOW" "$RESET" "$1"; }

# Outils d'installation -----------------------------------------------------------------

NODE_MAJOR=22
PNPM_VERSION="$(sed -n 's/.*"packageManager": *"pnpm@\([0-9.]*\)".*/\1/p' package.json)"
BIN_DIR="$HOME/.local/bin"
SHARE_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/autorepair"
ORIGINAL_PATH="$PATH"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) export PATH="$BIN_DIR:$PATH" ;; esac
# corepack ne doit jamais attendre une confirmation au clavier.
export COREPACK_ENABLE_DOWNLOAD_PROMPT=0
installed_any=false

# Dossier temporaire des téléchargements, supprimé à la sortie quoi qu'il arrive.
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/autorepair-install.XXXXXX")"
trap 'rm -rf -- "${WORK_DIR:?}"' EXIT

version_at_least() { # version_at_least <installée> <minimale>, sans dépendre de `sort -V`
  local i a b
  local -a have need
  IFS=. read -r -a have <<<"$1"
  IFS=. read -r -a need <<<"$2"
  for i in 0 1 2; do
    a="${have[i]:-0}" b="${need[i]:-0}"
    a="${a%%[!0-9]*}" b="${b%%[!0-9]*}"
    if ((10#${a:-0} > 10#${b:-0})); then return 0; fi
    if ((10#${a:-0} < 10#${b:-0})); then return 1; fi
  done
  return 0
}

download() { # download <url> <fichier>
  if command -v curl >/dev/null 2>&1; then
    curl --proto '=https' --tlsv1.2 -fsSL --retry 3 -o "$2" "$1"
  elif command -v wget >/dev/null 2>&1; then
    wget -q --https-only -O "$2" "$1"
  else
    fail "ni curl ni wget : impossible de télécharger $1"
    return 1
  fi
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}

platform() { # nommage de nodejs.org : linux-x64, darwin-arm64…
  local os arch
  case "$(uname -s)" in
    Linux) os=linux ;;
    Darwin) os=darwin ;;
    *) return 1 ;;
  esac
  case "$(uname -m)" in
    x86_64 | amd64) arch=x64 ;;
    aarch64 | arm64) arch=arm64 ;;
    *) return 1 ;;
  esac
  printf '%s-%s' "$os" "$arch"
}

install_uv() {
  # Installateur officiel : uv et uvx dans ~/.local/bin, profil du shell laissé intact. Le
  # même installateur est publié sur GitHub, souvent seul autorisé par un proxy d'entreprise.
  download https://astral.sh/uv/install.sh "$WORK_DIR/uv-install.sh" 2>/dev/null ||
    download https://github.com/astral-sh/uv/releases/latest/download/uv-installer.sh \
      "$WORK_DIR/uv-install.sh" || return 1
  env UV_NO_MODIFY_PATH=1 sh "$WORK_DIR/uv-install.sh" --quiet || return 1
  hash -r
}

install_node() {
  # Dernière 22.x de nodejs.org, vérifiée contre SHASUMS256.txt, extraite dans
  # ~/.local/share/autorepair ; un Node.js déjà présent sur le système n'est pas touché.
  local target base archive expected name
  target="$(platform)" || { fail "plateforme non prise en charge : $(uname -sm)"; return 1; }
  base="https://nodejs.org/dist/latest-v${NODE_MAJOR}.x"
  download "$base/SHASUMS256.txt" "$WORK_DIR/SHASUMS256.txt" || return 1
  archive="$(awk -v suffix="-$target.tar.gz" \
    'substr($2, length($2) - length(suffix) + 1) == suffix && $2 ~ /^node-v/ {print $2; exit}' \
    "$WORK_DIR/SHASUMS256.txt")"
  expected="$(awk -v file="$archive" '$2 == file {print $1}' "$WORK_DIR/SHASUMS256.txt")"
  if [ -z "$archive" ] || [ -z "$expected" ]; then
    fail "archive Node.js introuvable pour $target"
    return 1
  fi
  download "$base/$archive" "$WORK_DIR/$archive" || return 1
  if [ "$(sha256_of "$WORK_DIR/$archive")" != "$expected" ]; then
    fail "somme SHA-256 de $archive incorrecte : installation annulée"
    return 1
  fi
  name="${archive%.tar.gz}"
  mkdir -p "$SHARE_DIR" "$BIN_DIR" || return 1
  if [ ! -x "$SHARE_DIR/$name/bin/node" ]; then
    # Extraction à côté puis renommage : jamais de dossier à moitié extrait.
    tar -xzf "$WORK_DIR/$archive" -C "$WORK_DIR" || return 1
    mv "$WORK_DIR/$name" "$SHARE_DIR/$name" || return 1
  fi
  ln -sfn "$SHARE_DIR/$name" "$SHARE_DIR/node"
  for tool in node npm npx corepack; do ln -sf "$SHARE_DIR/node/bin/$tool" "$BIN_DIR/$tool"; done
  hash -r
}

install_pnpm() {
  # corepack, livré avec Node.js, fournit la version de pnpm fixée par package.json ; npm sinon.
  mkdir -p "$BIN_DIR"
  if command -v corepack >/dev/null 2>&1 &&
    corepack enable --install-directory "$BIN_DIR" pnpm &&
    "$BIN_DIR/pnpm" --version >/dev/null 2>&1; then
    hash -r
    return 0
  fi
  npm install --global --prefix "$HOME/.local" "pnpm@${PNPM_VERSION:-10}" || return 1
  hash -r
}

# Ajoute ~/.local/bin au PATH des prochains terminaux, une seule fois.
PROFILE_UPDATED=""
persist_path() {
  case ":$ORIGINAL_PATH:" in *":$BIN_DIR:"*) return 0 ;; esac
  local profile marker="# autorepair : outils installés pour l'utilisateur dans ~/.local/bin"
  case "${SHELL##*/}" in
    zsh) profile="$HOME/.zshrc" ;;
    bash)
      if [ "$(uname -s)" = Darwin ]; then profile="$HOME/.bash_profile"; else profile="$HOME/.bashrc"; fi
      ;;
    fish)
      warn "fish : ajoutez ~/.local/bin au PATH avec « fish_add_path ~/.local/bin »"
      return 0
      ;;
    *) profile="$HOME/.profile" ;;
  esac
  if [ -f "$profile" ] && grep -qF "$marker" "$profile"; then return 0; fi
  # shellcheck disable=SC2016 # $HOME et $PATH sont évalués par le shell de l'utilisateur.
  printf '\n%s\nexport PATH="$HOME/.local/bin:$PATH"\n' "$marker" >>"$profile"
  PROFILE_UPDATED="$profile"
  ok "~/.local/bin ajouté au PATH dans ${profile/#$HOME/\~}"
}

# provide <nom> <fonction d'installation> <motif> : installe si c'est permis.
provide() {
  local name="$1" installer="$2" reason="$3"
  if $DRY_RUN; then
    plan "$name : $reason, serait installé dans ~/.local"
    return 0
  fi
  if ! $AUTO_INSTALL; then
    fail "$name : $reason"
    return 1
  fi
  warn "$name : $reason, installation dans ~/.local"
  if "$installer"; then
    installed_any=true
    return 0
  fi
  fail "$name : installation impossible"
  return 1
}

uv_ready() {
  command -v uv >/dev/null 2>&1 || return 1
  uv_version="$(uv --version | awk '{print $2}')"
  version_at_least "$uv_version" "0.9.0"
}

node_ready() {
  command -v node >/dev/null 2>&1 || return 1
  node_version="$(node --version | sed 's/^v//')"
  version_at_least "$node_version" "$NODE_MAJOR.0.0"
}

pnpm_ready() { command -v pnpm >/dev/null 2>&1 && pnpm --version >/dev/null 2>&1; }

# Prérequis ------------------------------------------------------------------------------

step "Prérequis"
missing=0

if uv_ready; then
  ok "uv $uv_version"
elif command -v uv >/dev/null 2>&1 && $AUTO_INSTALL && ! $DRY_RUN &&
  uv self update --quiet >/dev/null 2>&1 && uv_ready; then
  ok "uv mis à jour : $uv_version"
else
  if command -v uv >/dev/null 2>&1; then reason="version $uv_version, 0.9 ou plus requise"; else reason="absent"; fi
  if provide uv install_uv "$reason"; then
    if $DRY_RUN; then :; elif uv_ready; then ok "uv $uv_version"; else
      fail "uv toujours introuvable"; missing=1
    fi
  else
    missing=1
  fi
fi

if node_ready; then
  ok "Node.js $node_version"
else
  if command -v node >/dev/null 2>&1; then reason="version $node_version, $NODE_MAJOR ou plus requise"; else reason="absent"; fi
  if provide "Node.js $NODE_MAJOR" install_node "$reason"; then
    if $DRY_RUN; then :; elif node_ready; then
      ok "Node.js $node_version (~/.local/share/autorepair/node)"
      if [ "$reason" != absent ]; then
        warn "l'ancien Node.js reste installé ; ~/.local/bin passe devant lui dans le PATH"
      fi
    else
      fail "Node.js toujours introuvable"; missing=1
    fi
  else
    missing=1
  fi
fi

if pnpm_ready; then
  ok "pnpm $(pnpm --version)"
elif ! $DRY_RUN && ! command -v node >/dev/null 2>&1; then
  fail "pnpm : Node.js est requis d'abord"; missing=1
elif provide "pnpm ${PNPM_VERSION}" install_pnpm absent; then
  if $DRY_RUN; then :; elif pnpm_ready; then ok "pnpm $(pnpm --version)"; else
    fail "pnpm toujours introuvable"; missing=1
  fi
else
  missing=1
fi

# git et make servent au quotidien, pas à l'installation : un simple avertissement.
for tool in git make; do
  if command -v "$tool" >/dev/null 2>&1; then ok "$tool"; else
    warn "$tool absent : utile ensuite (paquet de la distribution, ou « xcode-select --install » sur macOS)"
  fi
done

docker_help() {
  case "$(uname -s)" in
    Darwin) echo "installez Docker Desktop (brew install --cask docker, ou docker.com) et ouvrez-le une fois" ;;
    *) echo "installez Docker Engine (https://docs.docker.com/engine/install/), puis « sudo usermod -aG docker \$USER »" ;;
  esac
}

if $WITH_DB; then
  # Docker demande les droits d'administrateur : ce script ne l'installe jamais lui-même.
  if ! command -v docker >/dev/null 2>&1; then
    fail "Docker absent, requis pour Supabase local : $(docker_help) ; ou relancez avec --no-db"
    $DRY_RUN || missing=1
  elif docker info >/dev/null 2>&1; then
    ok "Docker (pour Supabase local)"
  else
    if [ "$(uname -s)" = Darwin ] && ! $DRY_RUN && ! $CHECK_ONLY && open -a Docker 2>/dev/null; then
      warn "Docker Desktop démarré, attente du moteur (2 minutes au plus)"
      for _ in $(seq 60); do
        if docker info >/dev/null 2>&1; then break; fi
        sleep 2
      done
    fi
    if docker info >/dev/null 2>&1; then ok "Docker (pour Supabase local)"; else
      fail "Docker ne répond pas : démarrez-le (sudo systemctl start docker, ou Docker Desktop) ; ou --no-db"
      $DRY_RUN || missing=1
    fi
  fi
fi

if $installed_any; then persist_path; fi

if $DRY_RUN; then
  printf "\n%sSimulation terminée : rien n'a été modifié.%s\n" "$GREEN" "$RESET"
  exit 0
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

# Équivalent de `make setup`, sans exiger make.
step "Dépendances Python et JavaScript, fichier .env"
uv sync
pnpm install
uv run python scripts/configure.py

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

if command -v make >/dev/null 2>&1; then
  DEV_COMMAND="make dev" CHECK_COMMAND="make check"
else
  DEV_COMMAND="uv run python scripts/dev.py" CHECK_COMMAND="make check (make à installer)"
fi

cat <<EOF

${GREEN}${BOLD}Installation terminée.${RESET}

Lancer tous les services :   $DEV_COMMAND
  API        http://127.0.0.1:8000/docs
  Interface  http://localhost:3000
  Inngest    http://127.0.0.1:8288
  E-mails    http://127.0.0.1:54324  (liens de connexion envoyés en local)

Contrôles avant un commit :  $CHECK_COMMAND
Guide complet :              docs/INSTALLATION.md
EOF
if [ -n "$PROFILE_UPDATED" ]; then
  printf '\nOuvrez un nouveau terminal (ou « source %s ») pour retrouver uv, node et pnpm.\n' \
    "${PROFILE_UPDATED/#$HOME/\~}"
fi
