<#
.SYNOPSIS
  Scans every active career source, scores what is new, and writes a markdown digest.

.DESCRIPTION
  Runs `python -m app.cli refresh` against the local API (http://127.0.0.1:8000) and saves
  digests\YYYY-MM-DD.md. If the stack is not running it is started for the run and stopped
  again afterwards. Safe to schedule (see docs\scheduling_windows.md): it skips the run when
  another heavy job holds D:\MyStuff\GitHub\.heavy-job.lock.

.PARAMETER Since
  Report jobs first seen after this date (YYYY-MM-DD). A look-back: does not move "last refresh".
.PARAMETER All
  Report every active job. A look-back as well.
.PARAMETER Top
  Rows per digest section (default 25).
.PARAMETER NotesDir
  Folder of per-company notes to link from the digest (default: $env:HYDRAJOB_NOTES_DIR).
.PARAMETER Python
  Python that has httpx (default: backend\.venv, else $env:HYDRAJOB_PYTHON, else `python`).
.PARAMETER DryRun
  Print what would run (lock check, Python, command, digest path) and exit. Starts nothing,
  scans nothing and writes nothing, so it works without Docker or a running stack.
.NOTES
  $env:HYDRAJOB_LOCK_FILE overrides the lock file path (used by the tests).
#>
[CmdletBinding()]
param(
    [string]$Since,
    [switch]$All,
    [int]$Top = 25,
    [string]$NotesDir = $env:HYDRAJOB_NOTES_DIR,
    [string]$Python,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$lockFile = if ($env:HYDRAJOB_LOCK_FILE) { $env:HYDRAJOB_LOCK_FILE } else { 'D:\MyStuff\GitHub\.heavy-job.lock' }
$api = 'http://127.0.0.1:8000'

# Another agent or job is busy: skip quietly rather than pile on.
if (Test-Path $lockFile) {
    $age = (Get-Date) - (Get-Item $lockFile).LastWriteTime
    if ($age.TotalMinutes -lt 60) {
        Write-Host "Skipped: $lockFile is held ($([int]$age.TotalMinutes) min old)."
        exit 0
    }
    Write-Warning "Stale lock $lockFile ($([int]$age.TotalMinutes) min old) is ignored; remove it by hand."
}

if (-not $Python) {
    $venvPython = Join-Path $repo 'backend\.venv\Scripts\python.exe'
    if (Test-Path $venvPython) { $Python = $venvPython }
    elseif ($env:HYDRAJOB_PYTHON) { $Python = $env:HYDRAJOB_PYTHON }
    else { $Python = 'python' }
}

# The API key lives in .env; the CLI reads it from the environment.
$envFile = Join-Path $repo '.env'
if (-not $env:APP_API_KEY -and (Test-Path $envFile)) {
    $line = Select-String -Path $envFile -Pattern '^\s*APP_API_KEY\s*=\s*(.+?)\s*$' | Select-Object -First 1
    if ($line) { $env:APP_API_KEY = $line.Matches[0].Groups[1].Value.Trim('"', "'") }
}

function Test-Api {
    try { (Invoke-WebRequest -Uri "$api/health" -UseBasicParsing -TimeoutSec 10).StatusCode -eq 200 }
    catch { $false }
}

$digests = Join-Path $repo 'digests'
$out = Join-Path $digests ("{0:yyyy-MM-dd}.md" -f (Get-Date))
$cliArgs = @('-m', 'app.cli', 'refresh', '--api', $api, '--format', 'markdown', '--out', $out, '--top', $Top)
if ($All) { $cliArgs += '--all' }
elseif ($Since) { $cliArgs += @('--since', $Since) }
if ($NotesDir) { $cliArgs += @('--notes-dir', $NotesDir) }

if ($DryRun) {
    Write-Host 'DRY RUN: nothing is started, scanned or written.'
    Write-Host "Lock file : $lockFile (free)"
    Write-Host "Python    : $Python"
    Write-Host "Command   : $Python $($cliArgs -join ' ')"
    Write-Host "Digest    : $out"
    Write-Host "Exports   : $(Join-Path $repo 'companies.txt') and $(Join-Path $repo 'roles.csv')"
    Write-Host "Stack     : starts postgres and backend if $api/health does not answer, and stops them afterwards"
    exit 0
}

Push-Location $repo
$startedStack = $false
try {
    if (-not (Test-Api)) {
        Write-Host 'Starting the stack (postgres, backend)...'
        docker compose up -d postgres backend | Out-Host
        $startedStack = $true
        $deadline = (Get-Date).AddMinutes(3)
        while (-not (Test-Api)) {
            if ((Get-Date) -gt $deadline) { throw 'The backend did not become healthy within 3 minutes.' }
            Start-Sleep -Seconds 5
        }
    }

    $started = Get-Date -Format 'yyyy-MM-dd HH:mm'
    "HydraJob | $started | scheduled refresh | scripts\refresh.ps1" | Set-Content -Path $lockFile -Encoding ascii

    New-Item -ItemType Directory -Force -Path $digests | Out-Null

    $env:OMP_NUM_THREADS = '2'
    Push-Location (Join-Path $repo 'backend')
    try { & $Python @cliArgs; $code = $LASTEXITCODE } finally { Pop-Location }
    if ($code -ne 0) { throw "Refresh failed with exit code $code." }
    Write-Host "Digest: $out"

    # companies.txt and roles.csv (git-ignored) in the repo root: every company and every active role.
    Push-Location (Join-Path $repo 'backend')
    try {
        & $Python -m app.cli export --api $api --companies (Join-Path $repo 'companies.txt') --roles (Join-Path $repo 'roles.csv')
        if ($LASTEXITCODE -ne 0) { Write-Warning 'Export of companies.txt and roles.csv failed; the digest is fine.' }
    } finally { Pop-Location }
}
finally {
    Remove-Item -Path $lockFile -ErrorAction SilentlyContinue
    if ($startedStack) {
        Write-Host 'Stopping the stack that this run started...'
        docker compose stop | Out-Host
    }
    Pop-Location
}
