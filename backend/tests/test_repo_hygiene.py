"""``git ls-files`` must not list secrets, local state or generated output."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _tracked() -> list[str]:
    if shutil.which("git") is None or not (REPO / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout
    return [name for name in out.split("\0") if name]


FORBIDDEN_DIRS = ("digests/", "backups/", "to_delete/", "supporting_codes/")
FORBIDDEN_PARTS = (".venv/", "__pycache__/", "node_modules/", ".pytest_cache/", ".ruff_cache/")
SECRET_PATTERNS = {
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "OpenAI/Anthropic key": re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{32,}\b"),
}


def test_no_env_files_other_than_the_example_are_tracked() -> None:
    bad = [
        name
        for name in _tracked()
        if Path(name).name.startswith(".env") and Path(name).name != ".env.example"
    ]
    assert bad == []


def test_no_local_state_or_generated_output_is_tracked() -> None:
    tracked = _tracked()
    bad = [n for n in tracked if n.startswith(FORBIDDEN_DIRS)]
    bad += [n for n in tracked if any(part in n for part in FORBIDDEN_PARTS)]
    bad += [n for n in tracked if n.endswith((".dump", ".sqlite", ".db", ".pem", ".key"))]
    bad += [n for n in tracked if n == "breakdown.md"]
    assert bad == []


def test_no_secret_shaped_strings_are_tracked() -> None:
    found: list[str] = []
    for name in _tracked():
        path = REPO / name
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for label, pattern in SECRET_PATTERNS.items():
            if pattern.search(text):
                found.append(f"{name}: {label}")
    assert found == []


def test_the_real_env_values_do_not_appear_in_tracked_files() -> None:
    """If a local .env exists, none of its secret values may be copied into a tracked file."""
    env = REPO / ".env"
    if not env.is_file():
        pytest.skip("no local .env")
    secrets: dict[str, str] = {}
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("\"'")
        looks_secret = any(w in key for w in ("SECRET", "PASSWORD", "KEY", "TOKEN"))
        if sep and len(value) >= 12 and looks_secret and not value.startswith("replace-with"):
            secrets[key] = value
    leaked = []
    for name in _tracked():
        path = REPO / name
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        leaked += [f"{name}: value of {key}" for key, value in secrets.items() if value in text]
    assert leaked == []


def test_the_env_example_holds_placeholders_only() -> None:
    text = (REPO / ".env.example").read_text(encoding="utf-8")
    for key in ("APP_SECRET_KEY", "APP_API_KEY", "POSTGRES_PASSWORD"):
        match = re.search(rf"^{key}=(.*)$", text, re.MULTILINE)
        assert match is not None, key
        assert match.group(1).strip().startswith("replace-with"), key
