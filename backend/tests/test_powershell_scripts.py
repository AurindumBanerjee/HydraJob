"""scripts/refresh.ps1 and scripts/backup.ps1 checked with -DryRun: no Docker, no live stack."""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SHELL = shutil.which("pwsh") or shutil.which("powershell")

pytestmark = pytest.mark.skipif(SHELL is None, reason="PowerShell is not installed")


def run(script: str, *args: str, lock_file: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "HYDRAJOB_LOCK_FILE": str(lock_file)}
    env.pop("HYDRAJOB_NOTES_DIR", None)
    return subprocess.run(
        [SHELL, "-NoProfile", "-NonInteractive", "-File", str(SCRIPTS / script), *args],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        check=False,
    )


def test_refresh_dry_run_prints_the_plan_and_changes_nothing(tmp_path: Path) -> None:
    lock = tmp_path / "heavy.lock"
    result = run("refresh.ps1", "-DryRun", "-Top", "7", lock_file=lock)

    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "DRY RUN" in out
    assert "-m app.cli refresh" in out
    assert "--format markdown" in out and "--top 7" in out
    assert f"{date.today():%Y-%m-%d}.md" in out
    assert "--since" not in out and "--all" not in out
    assert not lock.exists()  # a dry run never takes the heavy-job lock


def test_refresh_dry_run_passes_the_look_back_options_through(tmp_path: Path) -> None:
    lock = tmp_path / "heavy.lock"
    since = run("refresh.ps1", "-DryRun", "-Since", "2026-12-01", lock_file=lock)
    assert "--since 2026-12-01" in since.stdout

    everything = run("refresh.ps1", "-DryRun", "-All", lock_file=lock)
    assert "--all" in everything.stdout and "--since" not in everything.stdout

    notes = run("refresh.ps1", "-DryRun", "-NotesDir", str(tmp_path), lock_file=lock)
    assert "--notes-dir" in notes.stdout


def test_refresh_skips_quietly_while_another_job_holds_the_lock(tmp_path: Path) -> None:
    lock = tmp_path / "heavy.lock"
    lock.write_text("other-repo | now | tests | pytest", encoding="ascii")

    result = run("refresh.ps1", "-DryRun", lock_file=lock)

    assert result.returncode == 0
    assert "Skipped" in result.stdout
    assert "DRY RUN" not in result.stdout
    assert lock.read_text(encoding="ascii").startswith("other-repo")  # left alone


def test_backup_dry_run_names_the_dump_and_creates_nothing(tmp_path: Path) -> None:
    backups = SCRIPTS.parent / "backups"
    before = sorted(p.name for p in backups.glob("*")) if backups.exists() else None

    result = run("backup.ps1", "-DryRun", "-Keep", "3", lock_file=tmp_path / "unused.lock")

    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "DRY RUN" in out
    assert "hydrajob-" in out and ".dump" in out
    assert "newest 3" in out
    after = sorted(p.name for p in backups.glob("*")) if backups.exists() else None
    assert after == before
