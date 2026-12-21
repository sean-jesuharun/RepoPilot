"""Tests for repopilot.sandbox.docker_env.

Unit tests cover the pure helpers. Tests marked ``integration`` drive a real Docker
daemon with the ``repopilot-sandbox:latest`` image and are skipped when either is
unavailable.
"""

from __future__ import annotations

import io
import tarfile
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from repopilot.exceptions import SandboxError, SandboxFileNotFoundError, SandboxPermissionError
from repopilot.models import SandboxConfig
from repopilot.sandbox.docker_env import (
    TIMEOUT_EXIT_CODE,
    SandboxManager,
    build_repo_archive,
    single_file_tar,
    wrap_command,
)
from tests._support import git, init_repo, requires_docker

V1 = "def divide(a, b):\n    return a / b\n"
V2 = "def divide(a, b):\n    if b == 0:\n        raise ValueError\n    return a / b\n"


@pytest.fixture
def git_repo(tmp_path: Path) -> tuple[Path, str, str]:
    """A host git repo with two commits, a CRLF working tree and an untracked .env.

    Returns (path, first_sha, second_sha).
    """
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    init_repo(repo)
    (repo / "src" / "math_ops.py").write_bytes(V1.encode())
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c1")
    first = git(repo, "rev-parse", "HEAD")
    (repo / "src" / "math_ops.py").write_bytes(V2.encode())
    git(repo, "commit", "-q", "-am", "c2")
    second = git(repo, "rev-parse", "HEAD")
    # What a Windows checkout with core.autocrlf=true leaves on disk.
    (repo / "src" / "math_ops.py").write_bytes(V2.replace("\n", "\r\n").encode())
    (repo / ".env").write_text("SECRET=do-not-copy\n")
    return repo, first, second


# --- Unit tests (no Docker) ---


def test_build_repo_archive_git_repo_packs_only_dot_git(git_repo: tuple[Path, str, str]) -> None:
    repo, _, _ = git_repo
    archive, is_git = build_repo_archive(repo)
    with archive, tarfile.open(fileobj=archive) as tar:
        names = tar.getnames()
        members = tar.getmembers()
    assert is_git is True
    assert names
    assert all(n == ".git" or n.startswith(".git/") for n in names)
    assert "src/math_ops.py" not in names
    assert ".env" not in names
    assert all("\\" not in n for n in names)
    assert all(m.uid == 0 and m.mode in (0o644, 0o755) for m in members)


def test_build_repo_archive_plain_folder_skips_excluded(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "core.py").write_bytes(b"x = 1\n")
    for junk in (".venv", "__pycache__", ".repopilot_tmp"):
        (tmp_path / junk).mkdir()
        (tmp_path / junk / "f").write_text("junk")
    (tmp_path / ".env").write_text("SECRET=1")
    archive, is_git = build_repo_archive(tmp_path)
    with archive, tarfile.open(fileobj=archive) as tar:
        names = set(tar.getnames())
        core = tar.extractfile("pkg/core.py")
        assert core is not None and core.read() == b"x = 1\n"
    assert is_git is False
    assert names == {"pkg", "pkg/core.py"}


def test_build_repo_archive_rejects_missing_dir(tmp_path: Path) -> None:
    with pytest.raises(SandboxError, match="not a directory"):
        build_repo_archive(tmp_path / "nope")


def test_wrap_command_uses_timeout_and_bash() -> None:
    assert wrap_command("echo hi", 30) == [
        "timeout",
        "--kill-after=5",
        "30",
        "bash",
        "-c",
        "echo hi",
    ]
    argv = wrap_command("pytest", 10, shell_init="conda activate testbed")
    assert argv[-1] == "conda activate testbed\npytest"


def test_single_file_tar_roundtrip() -> None:
    data = single_file_tar("f.txt", b"hello\r\n", uid=1000, mode=0o600)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        (member,) = tar.getmembers()
        handle = tar.extractfile(member)
        assert handle is not None and handle.read() == b"hello\r\n"
    assert (member.name, member.uid, member.mode) == ("f.txt", 1000, 0o600)


def test_resolve_path() -> None:
    sm = SandboxManager(SandboxConfig(workspace_dir="/testbed"), client=object())
    assert sm.resolve_path("src/a.py") == "/testbed/src/a.py"
    assert sm.resolve_path("./src/../b.py") == "/testbed/b.py"
    assert sm.resolve_path("/tmp/x") == "/tmp/x"


# --- Integration tests (real Docker) ---


@pytest.fixture
async def container(sandbox: SandboxManager, git_repo: tuple[Path, str, str]) -> AsyncIterator[str]:
    container_id = await sandbox.create(git_repo[0])
    yield container_id
    await sandbox.destroy(container_id)


@pytest.mark.integration
@requires_docker
class TestSandboxIntegration:
    """Plan §6.3 tests plus the behaviors added by findings F2, F3, F5 and F11a."""

    async def test_create_starts_running_container(
        self, sandbox: SandboxManager, container: str
    ) -> None:
        assert await sandbox.is_alive(container)

    async def test_container_has_no_network(self, sandbox: SandboxManager, container: str) -> None:
        # curl is not in the image (F1), so test with Python sockets.
        code, out, _ = await sandbox.exec_as_agent(
            container,
            'python -c "import socket; s=socket.socket(); s.settimeout(3); '
            "print(s.connect_ex(('1.1.1.1', 53)))\"; "
            "python -c \"import socket; socket.getaddrinfo('example.com', 80)\"",
        )
        assert out.strip() != "0"  # TCP connect did not succeed
        assert code != 0  # DNS lookup failed

    async def test_exec_as_root_runs_as_uid_0(
        self, sandbox: SandboxManager, container: str
    ) -> None:
        assert await sandbox.exec_as_root(container, "id -u") == (0, "0\n", "")

    async def test_exec_as_agent_runs_as_uid_1000(
        self, sandbox: SandboxManager, container: str
    ) -> None:
        assert await sandbox.exec_as_agent(container, "id -u") == (0, "1000\n", "")

    async def test_workspace_is_copied(self, sandbox: SandboxManager, container: str) -> None:
        # The committed content, with LF endings, even though the host tree has CRLF.
        assert await sandbox.get_file_content(container, "src/math_ops.py") == V2
        code, out, _ = await sandbox.exec_as_root(container, "git status --porcelain")
        assert (code, out) == (0, "")

    async def test_untracked_files_are_not_copied(
        self, sandbox: SandboxManager, container: str
    ) -> None:
        with pytest.raises(SandboxFileNotFoundError):
            await sandbox.get_file_content(container, ".env")

    async def test_container_changes_do_not_touch_host(
        self, sandbox: SandboxManager, container: str, git_repo: tuple[Path, str, str]
    ) -> None:
        host_file = git_repo[0] / "src" / "math_ops.py"
        before = host_file.read_bytes()
        await sandbox.write_file_content(container, "src/math_ops.py", "changed\n")
        await sandbox.exec_as_root(container, "chmod 444 src/math_ops.py")
        assert host_file.read_bytes() == before
        assert host_file.stat().st_mode & 0o200  # still writable on the host

    async def test_ownership_after_create(self, sandbox: SandboxManager, container: str) -> None:
        _, out, _ = await sandbox.exec_as_root(
            container, "stat -c '%U' . src src/math_ops.py .git .git/HEAD .repopilot_tmp"
        )
        assert out.split() == [
            "agent_user",
            "agent_user",
            "agent_user",
            "root",
            "root",
            "agent_user",
        ]

    async def test_scratchpad_exists_and_writable(
        self, sandbox: SandboxManager, container: str
    ) -> None:
        code, _, err = await sandbox.exec_as_agent(
            container, "touch /workspace/.repopilot_tmp/test && test -f .repopilot_tmp/test"
        )
        assert code == 0, err

    async def test_destroy_removes_container(self, sandbox: SandboxManager, container: str) -> None:
        await sandbox.destroy(container)
        assert not await sandbox.is_alive(container)
        await sandbox.destroy(container)  # Idempotent.

    async def test_exec_timeout(self, sandbox: SandboxManager, container: str) -> None:
        start = time.monotonic()
        code, _, err = await sandbox.exec_as_agent(container, "sleep 999", timeout=2)
        assert code == TIMEOUT_EXIT_CODE
        assert "timed out after 2s" in err
        assert time.monotonic() - start < 15
        # The sleep process was killed, not left running.
        _, out, _ = await sandbox.exec_as_root(
            container, "grep -l '^sleep' /proc/[0-9]*/comm 2>/dev/null | wc -l"
        )
        assert out.strip() == "1"  # Only PID 1 ("sleep infinity") remains.

    async def test_exec_returns_exit_code_stderr_and_workdir(
        self, sandbox: SandboxManager, container: str
    ) -> None:
        code, out, err = await sandbox.exec_as_agent(
            container, "pwd; echo oops >&2; exit 3", workdir="src"
        )
        assert (code, out, err) == (3, "/workspace/src\n", "oops\n")

    async def test_get_file_content_reads_file(
        self, sandbox: SandboxManager, container: str
    ) -> None:
        await sandbox.exec_as_agent(container, "printf 'a\\r\\nb' > notes.txt")
        assert await sandbox.get_file_content(container, "notes.txt") == "a\r\nb"

    async def test_get_missing_file_raises(self, sandbox: SandboxManager, container: str) -> None:
        with pytest.raises(SandboxFileNotFoundError):
            await sandbox.get_file_content(container, "src/nope.py")
        with pytest.raises(SandboxFileNotFoundError):
            await sandbox.get_file_content(container, "src")  # a directory

    async def test_get_binary_file_raises(self, sandbox: SandboxManager, container: str) -> None:
        await sandbox.exec_as_agent(container, "printf '\\xff\\xfe\\x00' > blob.bin")
        with pytest.raises(SandboxError, match="not UTF-8"):
            await sandbox.get_file_content(container, "blob.bin")
        assert await sandbox.get_file_bytes(container, "blob.bin") == b"\xff\xfe\x00"

    async def test_write_file_content_creates_file(
        self, sandbox: SandboxManager, container: str
    ) -> None:
        text = "x = 'héllo'\nprint(x)\n"
        await sandbox.write_file_content(container, "src/new/pkg/mod.py", text)
        assert await sandbox.get_file_content(container, "src/new/pkg/mod.py") == text
        _, out, _ = await sandbox.exec_as_root(container, "stat -c '%U %a' src/new/pkg/mod.py")
        assert out.strip() == "agent_user 644"
        _, out, _ = await sandbox.exec_as_root(container, "ls /tmp | grep -c repopilot_stage")
        assert out.strip() == "0"  # Staging file cleaned up.

    async def test_write_respects_os_locks(self, sandbox: SandboxManager, container: str) -> None:
        await sandbox.exec_as_root(
            container, "chown root:root src/math_ops.py && chmod 444 src/math_ops.py"
        )
        with pytest.raises(SandboxPermissionError):
            await sandbox.write_file_content(container, "src/math_ops.py", "hacked\n")
        assert await sandbox.get_file_content(container, "src/math_ops.py") == V2

    async def test_write_into_locked_directory_is_denied(
        self, sandbox: SandboxManager, container: str
    ) -> None:
        await sandbox.exec_as_root(
            container, "mkdir tests && chown root:root tests && chmod 555 tests"
        )
        with pytest.raises(SandboxPermissionError):
            await sandbox.write_file_content(container, "tests/test_new.py", "x\n")

    async def test_create_checks_out_base_sha(
        self, sandbox: SandboxManager, git_repo: tuple[Path, str, str]
    ) -> None:
        repo, first, _ = git_repo
        container_id = await sandbox.create(repo, base_sha=first)
        assert sandbox.get_base_sha(container_id) == first
        assert await sandbox.get_file_content(container_id, "src/math_ops.py") == V1
        _, head, _ = await sandbox.exec_as_root(container_id, "git rev-parse HEAD")
        assert head.strip() == first
        _, status, _ = await sandbox.exec_as_agent(container_id, "git status --porcelain")
        assert status == ""

    async def test_default_base_is_head(
        self, sandbox: SandboxManager, container: str, git_repo: tuple[Path, str, str]
    ) -> None:
        assert sandbox.get_base_sha(container) == git_repo[2]

    async def test_create_with_unknown_sha_fails_and_cleans_up(
        self, sandbox: SandboxManager, git_repo: tuple[Path, str, str]
    ) -> None:
        with pytest.raises(SandboxError, match="check out"):
            await sandbox.create(git_repo[0], base_sha="0" * 40)
        assert sandbox._containers == {}

    async def test_create_from_non_git_folder(
        self, sandbox: SandboxManager, tmp_path: Path
    ) -> None:
        (tmp_path / "app.py").write_bytes(b"print('hi')\n")
        (tmp_path / ".env").write_text("SECRET=1\n")
        container_id = await sandbox.create(tmp_path)
        assert await sandbox.get_file_content(container_id, "app.py") == "print('hi')\n"
        with pytest.raises(SandboxFileNotFoundError):
            await sandbox.get_file_content(container_id, ".env")
        _, log, _ = await sandbox.exec_as_root(container_id, "git log --format=%s")
        assert log.strip() == "repopilot: base snapshot"
        assert len(sandbox.get_base_sha(container_id)) == 40

    async def test_missing_image_raises(self, git_repo: tuple[Path, str, str]) -> None:
        manager = SandboxManager(SandboxConfig(docker_image="repopilot-no-such-image:never"))
        with pytest.raises(SandboxError, match="not found locally"):
            await manager.create(git_repo[0])
