"""Real Git operations for offline update and rollback fixtures."""

import subprocess
from pathlib import Path


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        shell=False,
        capture_output=True,
        text=True,
        check=True,
    )


def write_origin_bundle(repo: Path, branch: str = "stable") -> Path:
    """Publish the test branch and annotated tags for real Git clone and fetch."""
    remote = repo.parent / "origin.bundle"
    git(repo, "bundle", "create", str(remote), branch, "--tags")
    return remote
