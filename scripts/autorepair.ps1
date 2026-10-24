<#
.SYNOPSIS
  Installation et commandes du quotidien sous Windows, sans make ni bash.

.DESCRIPTION
  scripts\autorepair.ps1                     installe (prérequis, dépendances, .env, Supabase)
  scripts\autorepair.ps1 install -NoDb       installe sans Supabase local (PostgreSQL à part)
  scripts\autorepair.ps1 install -InstallPrereqs
                                             installe d'abord uv, Node.js, Git et Docker par winget
  scripts\autorepair.ps1 dev                 lance API, worker, Inngest et web (Ctrl+C arrête tout)
  scripts\autorepair.ps1 check               lint, types et tests, comme la CI
  scripts\autorepair.ps1 test | lint | gen-api | bench | db-start | db-stop | db-reset

  Équivalent des cibles du Makefile. Relançable sans risque : aucune valeur déjà renseignée
  dans .env n'est remplacée, et la base n'est jamais remise à zéro sauf par db-reset.
#>
[CmdletBinding()]
param(
  [Parameter(Position = 0)]
  [ValidateSet("install", "dev", "check", "test", "lint", "typecheck", "format", "gen-api",
    "bench", "db-start", "db-stop", "db-reset", "help")]
  [string]$Command = "install",
  [switch]$InstallPrereqs,
  [switch]$NoDb,
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Rest = @()
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step([string]$Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }
function Ok([string]$Text) { Write-Host "  [ok] $Text" -ForegroundColor Green }
function Warn([string]$Text) { Write-Host "  [!]  $Text" -ForegroundColor Yellow }
function Fail([string]$Text) { Write-Host "  [x]  $Text" -ForegroundColor Red }

# Exécute une commande externe et s'arrête si elle échoue.
function Run([string]$Program, [string[]]$Arguments) {
  & $Program @Arguments
  if ($LASTEXITCODE -ne 0) { throw "échec : $Program $($Arguments -join ' ')" }
}

function Has([string]$Program) { return [bool](Get-Command $Program -ErrorAction SilentlyContinue) }

# Lance une commande dont l'échec est attendu et toléré ; renvoie vrai si elle a réussi.
# Sous Windows PowerShell 5.1, rediriger la sortie d'erreur d'un programme en mode « Stop »
# lèverait sinon une erreur.
function Try-Run([string]$Program, [string[]]$Arguments) {
  $previous = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    & $Program @Arguments *> $null
    return $LASTEXITCODE -eq 0
  } catch {
    return $false
  } finally {
    $ErrorActionPreference = $previous
  }
}

# Après winget, le PATH de la session ne connaît pas encore les nouveaux outils.
function Refresh-Path {
  $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
  $user = [Environment]::GetEnvironmentVariable("Path", "User")
  $env:Path = "$machine;$user;$env:USERPROFILE\.local\bin"
}

function Install-Prerequisites {
  Step "Installation des prérequis par winget"
  if (-not (Has "winget")) {
    throw "winget absent : installez « App Installer » depuis le Microsoft Store, ou les outils à la main"
  }
  $packages = [ordered]@{
    "uv" = "astral-sh.uv"; "node" = "OpenJS.NodeJS.LTS"; "git" = "Git.Git"
  }
  if (-not $NoDb) { $packages["docker"] = "Docker.DockerDesktop" }
  foreach ($tool in $packages.Keys) {
    if (Has $tool) { Ok "$tool déjà présent"; continue }
    Run "winget" @("install", "--id", $packages[$tool], "-e", "--silent",
      "--accept-package-agreements", "--accept-source-agreements")
  }
  Refresh-Path
}

function Test-Prerequisites {
  Step "Prérequis"
  $missing = $false
  if (Has "uv") { Ok "uv $((uv --version).Split(' ')[1])" } else {
    Fail "uv absent : winget install astral-sh.uv (ou -InstallPrereqs)"; $missing = $true
  }
  if (Has "node") {
    $version = [version]((node --version).TrimStart("v"))
    if ($version.Major -ge 22) { Ok "Node.js $version" } else {
      Fail "Node.js $version : 22 ou plus requis (winget upgrade OpenJS.NodeJS.LTS)"; $missing = $true
    }
  } else { Fail "Node.js absent : winget install OpenJS.NodeJS.LTS"; $missing = $true }
  if (-not (Has "pnpm") -and (Has "node")) {
    Warn "pnpm absent : activation"
    # corepack demande parfois les droits d'administrateur ; npm suffit sinon.
    if (-not (Try-Run "corepack" @("enable"))) { Try-Run "npm" @("install", "--global", "pnpm@10") | Out-Null }
    Refresh-Path
  }
  if (Has "pnpm") { Ok "pnpm $(pnpm --version)" } elseif (Has "node") {
    Fail "pnpm introuvable : npm install --global pnpm@10"; $missing = $true
  }
  if (Has "git") { Ok "git" } else { Fail "git absent : winget install Git.Git"; $missing = $true }
  if (-not $NoDb) {
    if ((Has "docker") -and (Try-Run "docker" @("info"))) {
      Ok "Docker (pour Supabase local)"
    } else {
      Fail "Docker Desktop absent ou arrêté : requis pour Supabase local (sinon -NoDb)"
      $missing = $true
    }
  }
  if ($Root.Length -gt 80) {
    Warn "chemin long ($($Root.Length) caractères) : clonez plutôt dans un dossier court, par exemple C:\dev\autorepair"
  }
  if ($missing) { throw "Installez les éléments manquants, puis relancez le script." }
}

function Install-Project {
  if ($InstallPrereqs) { Install-Prerequisites }
  Test-Prerequisites
  Step "Dépendances Python et JavaScript, fichier .env"
  Run "uv" @("sync")
  Run "pnpm" @("install")
  Run "uv" @("run", "python", "scripts/configure.py")
  if ($NoDb) {
    Warn "Supabase non démarré : renseignez DATABASE_URL et les clés Supabase dans .env"
  } else {
    Step "Supabase local (PostgreSQL, Auth, boîte mail de test)"
    Run "pnpm" @("supabase", "start")
    Step "Migrations en attente"
    Run "pnpm" @("supabase", "migration", "up")
    Step "Clés de Supabase local et variables de l'interface web"
    Run "uv" @("run", "python", "scripts/configure.py", "--from-supabase")
  }
  Step "Vérification"
  Run "uv" @("run", "python", "-c",
    "from autorepair_core import get_settings; s = get_settings(); assert s.secrets_master_key; print('  configuration lue :', s.app_env)")
  Write-Host ""
  Write-Host "Installation terminée." -ForegroundColor Green
  Write-Host "  Lancer tous les services : scripts\autorepair.ps1 dev   (ou dev.cmd)"
  Write-Host "  API        http://127.0.0.1:8000/docs"
  Write-Host "  Interface  http://localhost:3000"
  Write-Host "  E-mails    http://127.0.0.1:54324  (liens de connexion envoyés en local)"
  Write-Host "  Guide      docs\INSTALLATION.md"
}

function Lint {
  Run "uv" @("run", "ruff", "check", ".")
  Run "uv" @("run", "ruff", "format", "--check", ".")
  Run "pnpm" @("--filter", "@autorepair/web", "lint")
}
function Typecheck {
  Run "uv" @("run", "mypy")
  Run "pnpm" @("--filter", "@autorepair/web", "typecheck")
}
function Test-All {
  Run "uv" (@("run", "pytest") + $Rest)
  Run "pnpm" @("--filter", "@autorepair/web", "test")
}

switch ($Command) {
  "install" { Install-Project }
  "dev" { Run "uv" (@("run", "python", "scripts/dev.py") + $Rest) }
  "lint" { Lint }
  "typecheck" { Typecheck }
  "test" { Test-All }
  "check" { Lint; Typecheck; Test-All; Ok "tous les contrôles passent" }
  "format" {
    Run "uv" @("run", "ruff", "check", "--fix", ".")
    Run "uv" @("run", "ruff", "format", ".")
  }
  "gen-api" {
    Run "uv" @("run", "python", "-m", "autorepair_api.openapi", "apps/api/openapi.json")
    Run "pnpm" @("--filter", "@autorepair/web", "gen:api")
  }
  "bench" { Run "uv" @("run", "autorepair-bench", "--baseline", "bench/baseline.json") }
  "db-start" { Run "pnpm" @("supabase", "start") }
  "db-stop" { Run "pnpm" @("supabase", "stop") }
  "db-reset" { Run "pnpm" @("supabase", "db", "reset") }
  "help" { Get-Help $PSCommandPath -Detailed }
}
