"""Shared pytest fixtures for the RepoPilot test suite."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from repopilot.models import SandboxConfig
from repopilot.sandbox.docker_env import SandboxManager
from tests._support import IMAGE, SAMPLE_TREE, make_committed_repo

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def repo_root() -> Path:
    """Return the RepoPilot repository root."""
    return REPO_ROOT


@pytest.fixture
def configs_dir() -> Path:
    """Return the directory holding the shipped YAML configs."""
    return REPO_ROOT / "configs"


@pytest.fixture
async def sandbox() -> AsyncIterator[SandboxManager]:
    """A real SandboxManager whose containers are all removed after the test."""
    manager = SandboxManager(SandboxConfig(docker_image=IMAGE, timeout_seconds=60))
    yield manager
    for container_id in list(manager._containers):
        await manager.destroy(container_id)


@pytest.fixture
async def real_container(sandbox: SandboxManager, tmp_path: Path) -> AsyncIterator[str]:
    """A real container holding SAMPLE_TREE as its base commit."""
    repo = make_committed_repo(tmp_path / "repo", SAMPLE_TREE)
    container_id = await sandbox.create(repo)
    yield container_id
    await sandbox.destroy(container_id)
