"""Checks on the files themselves: launcher, docs, and nothing private in the repository."""

from __future__ import annotations

import os
import re
import shutil
import subprocess

import pytest

from conftest import REPO

LAUNCHER = REPO / "Start Teleprompter.command"


def test_launcher_is_executable():
    assert os.access(LAUNCHER, os.X_OK)
    text = LAUNCHER.read_text(encoding="utf-8")
    assert text.startswith("#!/bin/zsh\n")
    assert "--no-dev" in text
    assert "PORT=8766" in text


@pytest.mark.skipif(not shutil.which("zsh"), reason="zsh not installed")
def test_launcher_syntax():
    subprocess.run(["zsh", "-n", str(LAUNCHER)], check=True)


def test_default_port_everywhere():
    import server

    assert server.DEFAULT_PORT == 8766
    for doc in ("README.md", "CLAUDE.md"):
        assert "8766" in (REPO / doc).read_text(encoding="utf-8")


def test_readme_documents_every_shortcut():
    """Every key handled by the page appears in the README."""
    html = (REPO / "teleprompter.html").read_text(encoding="utf-8")
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    body = html[html.index("function handleKey") : html.index("let rpT;")]
    keys = set(re.findall(r"case '([^']+)'", body))
    names = {" ": "Space", "ArrowUp": "↑", "ArrowDown": "↓", "ArrowLeft": "←", "ArrowRight": "→", "Escape": "Esc"}
    for k in sorted(keys):
        shown = names.get(k, k)
        assert f"`{shown}`" in readme or f"`{shown.upper()}`" in readme, f"key {k!r} is not documented"


def tracked_files() -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (FileNotFoundError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [f for f in out.splitlines() if f]


def test_no_private_data_in_the_repository():
    files = tracked_files()
    for f in files:
        assert not f.startswith("rehearsals/"), f
        assert f not in ("settings.json", "rhythm.json"), f
        assert not f.endswith((".wav", ".aiff", ".m4a", ".mp3")), f"audio file in the repository: {f}"
        assert ".DS_Store" not in f


def test_no_large_files():
    for f in tracked_files():
        p = REPO / f
        if p.is_file() and f not in ("uv.lock", "package-lock.json"):
            assert p.stat().st_size < 200_000, f"{f} is large: is it meant to be in the repository?"
