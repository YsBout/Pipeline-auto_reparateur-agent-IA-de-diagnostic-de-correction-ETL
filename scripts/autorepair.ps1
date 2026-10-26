<#
.SYNOPSIS
  Installation et commandes du quotidien sous Windows, sans make ni bash.

.DESCRIPTION
  scripts\autorepair.ps1                     installe (prérequis, dépendances, .env, Supabase)
  scripts\autorepair.ps1 install -NoDb       installe sans Supabase local (PostgreSQL à part)
  scripts\autorepair.ps1 install -DryRun     montre ce qui serait installé, sans rien modifier
  scripts\autorepair.ps1 install -NoInstall  n'installe aucun prérequis manquant (échoue à la place)
  scripts\autorepair.ps1 dev                 lance API, worker, Inngest et web (Ctrl+C arrête tout)
  scripts\autorepair.ps1 check               lint, types et tests, comme la CI
  scripts\autorepair.ps1 simulate -Email vous@exemple.fr [-Tenant slug]
                                             simulation locale d'une panne (docs\SIMULATION.md)
  scripts\autorepair.ps1 db-migrate         applique les migrations en attente (sans rien effacer)
  scripts\autorepair.ps1 github-app [-Org mon-organisation]
                                             crée l'App GitHub en un clic et remplit .env
  scripts\autorepair.ps1 test | lint | gen-api | bench | db-start | db-stop | db-reset

  Les prérequis absents (uv, Node.js 22, pnpm, Git, Docker Desktop) sont installés par winget ;
  sans winget, uv et Node.js le sont pour l'utilisateur seul, sans droits d'administrateur
  (archive de nodejs.org vérifiée par SHA-256). Équivalent des cibles du Makefile. Relançable sans risque : aucune valeur déjà renseignée
  dans .env n'est remplacée, et la base n'est jamais remise à zéro sauf par db-reset.
#>
[CmdletBinding()]
param(
  [Parameter(Position = 0)]
  [ValidateSet("install", "dev", "check", "test", "lint", "typecheck", "format", "gen-api",
    "bench", "simulate", "github-app", "db-start", "db-stop", "db-migrate", "db-reset", "help")]
  [string]$Command = "install",
  [switch]$InstallPrereqs,  # accepté pour compatibilité : l'installation est désormais le défaut
  [switch]$NoInstall,
  [switch]$DryRun,
  [switch]$NoDb,
  # Simulation locale : adresse de connexion à l'interface, et tenant s'il y en a plusieurs.
  [string]$Email,
  [string]$Tenant,
  [string]$Org,
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Rest = @()
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$NodeMajor = 22
$PnpmVersion = ((Get-Content (Join-Path $Root "package.json") -Raw | ConvertFrom-Json).packageManager -split "@")[1]
$ToolsDir = Join-Path $env:LOCALAPPDATA "autorepair"
$WorkDir = Join-Path ([IO.Path]::GetTempPath()) ("autorepair-install-" + [Guid]::NewGuid().ToString("N"))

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

# Après une installation, le PATH de la session ne connaît pas encore les nouveaux outils.
function Refresh-Path {
  $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
  $user = [Environment]::GetEnvironmentVariable("Path", "User")
  $env:Path = "$machine;$user;$env:USERPROFILE\.local\bin"
}

# Ajoute un dossier au PATH de l'utilisateur (registre HKCU, sans droits d'administrateur).
function Add-UserPath([string]$Directory) {
  $user = [Environment]::GetEnvironmentVariable("Path", "User")
  $entries = @()
  if ($user) { $entries = $user.Split(";") | Where-Object { $_ } }
  if ($entries -notcontains $Directory) {
    [Environment]::SetEnvironmentVariable("Path", (($entries + $Directory) -join ";"), "User")
    Ok "$Directory ajouté au PATH de l'utilisateur"
  }
  Refresh-Path
}

function Get-Download([string[]]$Urls, [string]$Destination) {
  # TLS 1.2 explicite : Windows PowerShell 5.1 ne l'active pas toujours par défaut.
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  foreach ($url in $Urls) {
    try {
      Invoke-WebRequest -Uri $url -OutFile $Destination -UseBasicParsing
      return
    } catch {
      Warn "téléchargement impossible : $url"
    }
  }
  throw "aucune source joignable pour $Destination"
}

function Install-WithWinget([string]$Id) {
  if (-not (Has "winget")) { return $false }
  # winget demande lui-même l'élévation quand le paquet en a besoin ; sa progression reste
  # affichée, l'installation de Docker Desktop prenant plusieurs minutes.
  $previous = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    & winget install --id $Id -e --silent --accept-package-agreements --accept-source-agreements | Out-Host
    return $LASTEXITCODE -eq 0
  } finally {
    $ErrorActionPreference = $previous
  }
}

function Install-Uv {
  if (Install-WithWinget "astral-sh.uv") { Refresh-Path; return }
  # Installateur officiel : uv dans %USERPROFILE%\.local\bin, ajouté au PATH de l'utilisateur.
  $script = Join-Path $WorkDir "uv-installer.ps1"
  Get-Download @("https://astral.sh/uv/install.ps1",
    "https://github.com/astral-sh/uv/releases/latest/download/uv-installer.ps1") $script
  Run "powershell" @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $script)
  Refresh-Path
}

function Install-Node {
  if (Install-WithWinget "OpenJS.NodeJS.LTS") { Refresh-Path; if (Test-Node) { return } }
  # Sans winget : archive officielle de nodejs.org, vérifiée par SHA-256, pour l'utilisateur seul.
  $arch = "x64"
  if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { $arch = "arm64" }
  $base = "https://nodejs.org/dist/latest-v$NodeMajor.x"
  $sums = Join-Path $WorkDir "SHASUMS256.txt"
  Get-Download @("$base/SHASUMS256.txt") $sums
  $line = Get-Content $sums | Where-Object { $_ -match "\s(node-v[\d.]+-win-$arch\.zip)$" } | Select-Object -First 1
  if (-not $line) { throw "archive Node.js introuvable pour win-$arch" }
  $expected, $archive = $line -split "\s+"
  $zip = Join-Path $WorkDir $archive
  Get-Download @("$base/$archive") $zip
  if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $expected.ToUpperInvariant()) {
    throw "somme SHA-256 de $archive incorrecte : installation annulée"
  }
  $name = [IO.Path]::GetFileNameWithoutExtension($archive)
  $target = Join-Path $ToolsDir $name
  if (-not (Test-Path (Join-Path $target "node.exe"))) {
    New-Item -ItemType Directory -Force $ToolsDir | Out-Null
    # Extraction à côté puis déplacement : jamais de dossier à moitié extrait.
    Expand-Archive $zip -DestinationPath $WorkDir -Force
    Move-Item (Join-Path $WorkDir $name) $target
  }
  Add-UserPath $target
}

function Install-Pnpm {
  # corepack demande les droits d'administrateur quand Node.js est dans Program Files ; npm
  # installe alors pnpm dans %APPDATA%\npm, déjà dans le PATH de l'utilisateur.
  if ((Try-Run "corepack" @("enable", "pnpm")) -and (Try-Run "pnpm" @("--version"))) { return }
  Run "npm" @("install", "--global", "pnpm@$PnpmVersion")
  Refresh-Path
}

function Test-Uv {
  if (-not (Has "uv")) { return $false }
  return [version]((uv --version).Split(" ")[1]) -ge [version]"0.9.0"
}

function Test-Node {
  if (-not (Has "node")) { return $false }
  return ([version]((node --version).TrimStart("v"))).Major -ge $NodeMajor
}

function Test-Docker { return (Has "docker") -and (Try-Run "docker" @("info")) }

# Installe un prérequis manquant, sauf en simulation ou avec -NoInstall ; vrai s'il est là.
function Provide([string]$Name, [string]$Reason, [scriptblock]$Install, [scriptblock]$Check) {
  if ($DryRun) { Warn "$Name : $Reason, serait installé"; return $true }
  if ($NoInstall) { Fail "$Name : $Reason"; return $false }
  Warn "$Name : $Reason, installation"
  # La sortie des installateurs va à l'écran, jamais dans la valeur renvoyée.
  try { & $Install | Out-Host } catch { Fail "$Name : $($_.Exception.Message)"; return $false }
  if ((& $Check | Select-Object -Last 1) -eq $true) { return $true }
  Fail "$Name : toujours introuvable (ouvrez un nouveau terminal, puis relancez)"
  return $false
}

function Start-DockerDesktop {
  $exe = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
  if (-not (Test-Path $exe)) { return }
  Warn "Docker Desktop démarré, attente du moteur (2 minutes au plus)"
  Start-Process $exe
  for ($i = 0; $i -lt 60 -and -not (Test-Docker); $i++) { Start-Sleep -Seconds 2 }
}

function Test-Prerequisites {
  Step "Prérequis"
  $missing = $false

  if (Test-Uv) { Ok "uv $((uv --version).Split(' ')[1])" }
  elseif ((Has "uv") -and -not $DryRun -and -not $NoInstall -and (Try-Run "uv" @("self", "update")) -and (Test-Uv)) {
    Ok "uv mis à jour : $((uv --version).Split(' ')[1])"
  } else {
    $reason = "absent"
    if (Has "uv") { $reason = "version trop ancienne, 0.9 ou plus requise" }
    if (Provide "uv" $reason { Install-Uv } { Test-Uv }) {
      if (-not $DryRun) { Ok "uv $((uv --version).Split(' ')[1])" }
    } else { $missing = $true }
  }

  if (Test-Node) { Ok "Node.js $((node --version).TrimStart('v'))" } else {
    $reason = "absent"
    if (Has "node") { $reason = "version $((node --version).TrimStart('v')), $NodeMajor ou plus requise" }
    if (Provide "Node.js $NodeMajor" $reason { Install-Node } { Test-Node }) {
      if (-not $DryRun) { Ok "Node.js $((node --version).TrimStart('v'))" }
    } else { $missing = $true }
  }

  if ((Has "pnpm") -and (Try-Run "pnpm" @("--version"))) { Ok "pnpm $(pnpm --version)" }
  elseif (-not $DryRun -and -not (Has "node")) { Fail "pnpm : Node.js est requis d'abord"; $missing = $true }
  elseif (Provide "pnpm $PnpmVersion" "absent" { Install-Pnpm } { Has "pnpm" }) {
    if (-not $DryRun) { Ok "pnpm $(pnpm --version)" }
  } else { $missing = $true }

  # Git sert au quotidien, pas à l'installation : son absence n'arrête rien.
  if (Has "git") { Ok "git" }
  elseif ($NoInstall) { Warn "git absent : https://git-scm.com/download/win" }
  elseif (-not (Provide "Git" "absent" { if (-not (Install-WithWinget "Git.Git")) { throw "winget absent" }; Refresh-Path } { Has "git" })) {
    Warn "Git reste à installer : https://git-scm.com/download/win"
  }

  if (-not $NoDb) {
    if (Test-Docker) { Ok "Docker (pour Supabase local)" }
    elseif (Has "docker") {
      if (-not $DryRun) { Start-DockerDesktop }
      if (Test-Docker) { Ok "Docker (pour Supabase local)" } else {
        Fail "Docker Desktop ne répond pas : ouvrez-le et attendez « Engine running » (sinon -NoDb)"
        if (-not $DryRun) { $missing = $true }
      }
    } elseif (Provide "Docker Desktop" "absent, requis pour Supabase local" {
        if (-not (Install-WithWinget "Docker.DockerDesktop")) { throw "winget absent : https://docs.docker.com/desktop/setup/install/windows-install/" }
        Refresh-Path
      } { Has "docker" }) {
      if (-not $DryRun) {
        # Docker Desktop active WSL 2 et demande souvent un redémarrage avant son premier lancement.
        Fail "Docker Desktop installé : redémarrez la session, ouvrez-le une fois, puis relancez install.cmd (ou -NoDb)"
        $missing = $true
      }
    } else { $missing = $true }
  }

  if ($Root.Length -gt 80) {
    Warn "chemin long ($($Root.Length) caractères) : clonez plutôt dans un dossier court, par exemple C:\dev\autorepair"
  }
  if ($DryRun) { Ok "simulation terminée : rien n'a été modifié"; return }
  if ($missing) { throw "Installez les éléments manquants, puis relancez le script." }
}

# Ports de Supabase local (supabase/config.toml).
$SupabasePorts = @(54320, 54321, 54322, 54323, 54324, 54327, 54329)

# Plages de ports que Windows réserve à son réseau virtuel (WinNAT, Hyper-V, WSL). Un port qui y
# tombe ne peut pas être ouvert : Docker échoue avec « access permissions ». Ces plages changent
# à chaque démarrage, d'où une panne qui apparaît puis disparaît.
function Get-ReservedSupabasePorts {
  $previous = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    $lines = & netsh interface ipv4 show excludedportrange protocol=tcp 2> $null
  } catch {
    $lines = @()
  } finally {
    $ErrorActionPreference = $previous
  }
  $blocked = @()
  foreach ($line in $lines) {
    if ($line -match '^\s*(\d+)\s+(\d+)') {
      $first = [int]$Matches[1]
      $last = [int]$Matches[2]
      $blocked += $SupabasePorts | Where-Object { $_ -ge $first -and $_ -le $last }
    }
  }
  return @($blocked | Sort-Object -Unique)
}

# Ports déjà ouverts par un autre programme (un PostgreSQL local, par exemple). Ceux de Docker
# lui-même sont ignorés : Supabase est peut-être déjà démarré.
function Get-BusySupabasePorts {
  $busy = @()
  foreach ($port in $SupabasePorts) {
    $listener = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $listener) { continue }
    $process = Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue
    $name = if ($process) { $process.ProcessName } else { "?" }
    if ($name -notmatch '^(com\.docker\.backend|wslrelay|vpnkit|docker)') { $busy += "$port ($name)" }
  }
  return $busy
}

function Test-Administrator {
  $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
  return ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Start-Supabase {
  $reserved = Get-ReservedSupabasePorts
  if ($reserved.Count -gt 0) {
    Warn "ports réservés par Windows (WinNAT) : $($reserved -join ', ')"
    if (Test-Administrator) {
      # Redémarrer WinNAT recalcule ses plages réservées ; Docker et WSL se reconnectent seuls.
      Warn "redémarrage du service WinNAT pour libérer ces ports"
      Try-Run "net" @("stop", "winnat") | Out-Null
      Run "net" @("start", "winnat")
      $reserved = Get-ReservedSupabasePorts
    }
    if ($reserved.Count -gt 0) {
      Fail "Windows réserve les ports $($reserved -join ', ') à son réseau virtuel."
      Write-Host "  Dans un PowerShell ouvert en administrateur :"
      Write-Host "    net stop winnat"
      Write-Host "    net start winnat"
      Write-Host "  puis relancez install.cmd. Si cela revient à chaque redémarrage : docs\INSTALLATION.md, Dépannage."
      throw "Ports de Supabase réservés par Windows."
    }
    Ok "ports de Supabase libérés"
  }
  $busy = @(Get-BusySupabasePorts)
  if ($busy.Count -gt 0) {
    throw "Ports de Supabase déjà utilisés par un autre programme : $($busy -join ', '). Arrêtez-le (par exemple un PostgreSQL local), puis relancez."
  }
  Run "pnpm" @("supabase", "start")
}

function Install-Project {
  New-Item -ItemType Directory -Force $WorkDir | Out-Null
  try { Test-Prerequisites } finally { Remove-Item -Recurse -Force -LiteralPath $WorkDir -ErrorAction SilentlyContinue }
  if ($DryRun) { return }
  Step "Dépendances Python et JavaScript, fichier .env"
  Run "uv" @("sync")
  Run "pnpm" @("install")
  Run "uv" @("run", "python", "scripts/configure.py")
  if ($NoDb) {
    Warn "Supabase non démarré : renseignez DATABASE_URL et les clés Supabase dans .env"
  } else {
    Step "Supabase local (PostgreSQL, Auth, boîte mail de test)"
    Start-Supabase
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
  "simulate" {
    if (-not $Email) { throw "Indiquez votre adresse de connexion : scripts\autorepair.ps1 simulate -Email vous@exemple.fr" }
    $simulation = @("run", "python", "scripts/simulate.py", "--email", $Email)
    if ($Tenant) { $simulation += @("--tenant", $Tenant) }
    Run "uv" $simulation
  }
  "github-app" {
    $creation = @("run", "python", "scripts/github_app.py")
    if ($Org) { $creation += @("--org", $Org) }
    Run "uv" $creation
  }
  "bench" { Run "uv" @("run", "autorepair-bench", "--baseline", "bench/baseline.json") }
  "db-start" { Start-Supabase }
  "db-stop" { Run "pnpm" @("supabase", "stop") }
  "db-migrate" { Run "pnpm" @("supabase", "migration", "up") }
  "db-reset" { Run "pnpm" @("supabase", "db", "reset") }
  "help" { Get-Help $PSCommandPath -Detailed }
}
