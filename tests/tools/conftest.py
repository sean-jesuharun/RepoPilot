"""Fixtures for tool tests: a host-backed fake sandbox and a real container."""

from __future__ import annotations

from pathlib import Path

import pytest

from repopilot.exceptions import SandboxError, SandboxFileNotFoundError, SandboxPermissionError
from repopilot.models import SandboxConfig
from repopilot.sandbox.governance import normalize_workspace_path

CONTAINER = "fake-container"


class FakeSandbox:
    """Stands in for SandboxManager, backed by a folder on the host.

    File reads and writes hit ``root``. Paths in ``locked`` (or inside a locked folder)
    raise SandboxPermissionError on write, like the OS locks do. exec calls are recorded
    and answered with ``exec_result``.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.config = SandboxConfig()
        self.locked: set[str] = set()
        self.exec_calls: list[tuple[str, str]] = []
        self.exec_result: tuple[int, str, str] = (0, "", "")

    def _host(self, path: str) -> tuple[str, Path]:
        rel = normalize_workspace_path(path, self.config.workspace_dir)
        assert rel is not None, f"tool passed an outside path to the sandbox: {path}"
        return rel, self.root / rel

    async def get_file_content(self, container_id: str, file_path: str) -> str:
        _, host = self._host(file_path)
        if not host.is_file():
            raise SandboxFileNotFoundError(file_path)
        try:
            return host.read_bytes().decode("utf-8")
        except UnicodeDecodeError as err:
            raise SandboxError(f"File is not UTF-8 text: {file_path}") from err

    async def get_file_bytes(self, container_id: str, file_path: str) -> bytes:
        _, host = self._host(file_path)
        if not host.is_file():
            raise SandboxFileNotFoundError(file_path)
        return host.read_bytes()

    async def write_file_content(self, container_id: str, file_path: str, content: str) -> None:
        rel, host = self._host(file_path)
        if any(rel == p or rel.startswith(p + "/") for p in self.locked):
            raise SandboxPermissionError(f"Permission denied writing {file_path}")
        host.parent.mkdir(parents=True, exist_ok=True)
        host.write_bytes(content.encode("utf-8"))

    async def path_exists(self, container_id: str, file_path: str) -> bool:
        return self._host(file_path)[1].exists()

    async def exec_as_agent(
        self,
        container_id: str,
        command: str,
        timeout: int | None = None,
        workdir: str | None = None,
    ) -> tuple[int, str, str]:
        self.exec_calls.append(("agent", command))
        return self.exec_result

    async def exec_as_root(
        self, container_id: str, command: str, timeout: int | None = None
    ) -> tuple[int, str, str]:
        self.exec_calls.append(("root", command))
        return self.exec_result


@pytest.fixture
def fake(tmp_path: Path) -> FakeSandbox:
    return FakeSandbox(tmp_path)
