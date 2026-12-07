<#
.SYNOPSIS
  Dumps the HydraJob database to backups\hydrajob-YYYYMMDD-HHmm.dump (pg_dump custom format).

.DESCRIPTION
  Needs the postgres container running (`docker compose up -d postgres`). The dump is taken
  inside the container and copied out, so no Postgres client is needed on Windows.
  Restore with:
    docker compose cp backups\<file>.dump postgres:/tmp/restore.dump
    docker compose exec postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists /tmp/restore.dump'

.PARAMETER Keep
  When above 0, dumps beyond the newest N are moved to backups\old (never deleted).
.PARAMETER DryRun
  Print the target file and the commands that would run, then exit. Needs no Docker and
  creates nothing.
#>
[CmdletBinding()]
param([int]$Keep = 0, [switch]$DryRun)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Push-Location $repo
try {
    $backups = Join-Path $repo 'backups'
    $target = Join-Path $backups ("hydrajob-{0:yyyyMMdd-HHmm}.dump" -f (Get-Date))

    if ($DryRun) {
        Write-Host 'DRY RUN: nothing is dumped, copied or moved.'
        Write-Host "Target : $target"
        Write-Host 'Dump   : docker compose exec -T postgres pg_dump -Fc (inside the container)'
        Write-Host "Copy   : docker compose cp postgres:/tmp/hydrajob.dump $target"
        if ($Keep -gt 0) { Write-Host "Keep   : the newest $Keep dump(s); older ones move to $(Join-Path $backups 'old')" }
        return
    }

    New-Item -ItemType Directory -Force -Path $backups | Out-Null

    docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/hydrajob.dump'
    if ($LASTEXITCODE -ne 0) { throw 'pg_dump failed. Is the postgres container running?' }
    docker compose cp postgres:/tmp/hydrajob.dump $target
    if ($LASTEXITCODE -ne 0) { throw 'Could not copy the dump out of the container.' }
    docker compose exec -T postgres rm -f /tmp/hydrajob.dump | Out-Null

    $size = [math]::Round((Get-Item $target).Length / 1MB, 2)
    Write-Host "Backup written: $target ($size MB)"

    if ($Keep -gt 0) {
        $old = Get-ChildItem -Path $backups -Filter 'hydrajob-*.dump' |
            Sort-Object LastWriteTime -Descending | Select-Object -Skip $Keep
        if ($old) {
            $oldDir = Join-Path $backups 'old'
            New-Item -ItemType Directory -Force -Path $oldDir | Out-Null
            $old | Move-Item -Destination $oldDir
            Write-Host "Moved $(@($old).Count) older dump(s) to $oldDir"
        }
    }
}
finally { Pop-Location }
