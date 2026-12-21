"""Fixtures for the end-to-end tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests._support import close_stale_event_loop, make_committed_repo

# The sample repository is test *data*: its own tests must not run as part of ours.
collect_ignore_glob = ["fixtures/*"]

SAMPLE_REPO_DIR = Path(__file__).parent / "fixtures" / "sample_repo"


@pytest.fixture(autouse=True)
def _close_stale_event_loop() -> None:
    """The CLI calls asyncio.run(); see close_stale_event_loop for why this is needed."""
    close_stale_event_loop()


@pytest.fixture
def sample_repo(tmp_path: Path) -> Path:
    """A fresh git repo with the sample_repo fixture committed as its only commit.

    Line endings are normalized to LF, so a Windows checkout (core.autocrlf) of this
    project can't change the bytes the sandbox sees.
    """
    tree = {
        path.relative_to(SAMPLE_REPO_DIR).as_posix(): path.read_text(encoding="utf-8").replace(
            "\r\n", "\n"
        )
        for path in SAMPLE_REPO_DIR.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }
    return make_committed_repo(tmp_path / "sample_repo", tree)
