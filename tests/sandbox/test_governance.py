"""Tests for repopilot.sandbox.governance.

Layer 2 and host-side discovery run without Docker. Layer 1 (OS locks) and Layer 3
(git audit) run in a real container and are marked ``integration``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from repopilot.exceptions import GovernanceViolation, SandboxPermissionError
from repopilot.sandbox.docker_env import SandboxManager
from repopilot.sandbox.governance import (
    GovernanceManager,
    classify_protected,
    matches_protected_pattern,
)
from tests._support import git, init_repo, requires_docker

CORE = "def divide(a, b):\n    return a / b\n"
TEST_A = "from pkg.core import divide\n\n\ndef test_a():\n    assert divide(4, 2) == 2\n"
TREE: dict[str, str] = {
    "README.md": "# demo\n",
    "pyproject.toml": "[project]\nname = 'demo'\n",
    "setup.cfg": "[metadata]\nname = demo\n",
    "conftest.py": "import sys\nsys.path.insert(0, 'src')\n",
    "Makefile": "test:\n\tpython -m pytest\n",
    "Dockerfile.dev": "FROM python:3.11-slim\n",
    ".github/workflows/ci.yml": "on: push\n",
    "bin/test": "#!/bin/sh\necho test-runner-ok\n",
    "src/pkg/__init__.py": "",
    "src/pkg/core.py": CORE,
    "src/pkg/test_b.py": "def test_b():\n    assert True\n",
    "src/pkg/sub/helpers.py": "X = 1\n",
    "testing/helpers.py": "Y = 2\n",
    "tests/test_a.py": TEST_A,
    "tests/sub/conftest.py": "",
}
EXPECTED_PROTECTED = sorted(
    [
        ".github/workflows",
        ".github/workflows/ci.yml",
        "Dockerfile.dev",
        "Makefile",
        "bin/test",
        "conftest.py",
        "pyproject.toml",
        "setup.cfg",
        "src/pkg/test_b.py",
        "tests",
        "tests/sub",
        "tests/sub/conftest.py",
        "tests/test_a.py",
    ]
)


def write_tree(root: Path, tree: dict[str, str]) -> None:
    """Write files with LF endings (write_text would produce CRLF on Windows)."""
    for rel_path, content in tree.items():
        path = root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode())


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "ws"
    write_tree(root, TREE)
    write_tree(root, {".repopilot_tmp/test_repro.py": "", ".git/config": ""})
    return root


@pytest.fixture
def gov() -> GovernanceManager:
    return GovernanceManager()


# --- Layer 1 discovery (host, no Docker) ---


def test_discover_finds_test_directories(gov: GovernanceManager, workspace: Path) -> None:
    found = gov.discover_protected_paths(str(workspace))
    assert {"tests", "tests/sub", "tests/test_a.py"} <= set(found)


def test_discover_finds_nested_test_files(gov: GovernanceManager, workspace: Path) -> None:
    assert "src/pkg/test_b.py" in gov.discover_protected_paths(str(workspace))


def test_discover_finds_conftest_at_all_levels(gov: GovernanceManager, workspace: Path) -> None:
    found = gov.discover_protected_paths(str(workspace))
    assert {"conftest.py", "tests/sub/conftest.py"} <= set(found)


def test_discover_finds_config_files(gov: GovernanceManager, workspace: Path) -> None:
    found = gov.discover_protected_paths(str(workspace))
    assert {"pyproject.toml", "setup.cfg", "Makefile", "Dockerfile.dev"} <= set(found)


def test_discover_finds_ci_files(gov: GovernanceManager, workspace: Path) -> None:
    found = gov.discover_protected_paths(str(workspace))
    assert {".github/workflows", ".github/workflows/ci.yml"} <= set(found)


def test_discover_ignores_repopilot_tmp(gov: GovernanceManager, workspace: Path) -> None:
    found = gov.discover_protected_paths(str(workspace))
    assert not any(p.split("/")[0] in {".repopilot_tmp", ".git"} for p in found)


def test_discover_exact_result(gov: GovernanceManager, workspace: Path) -> None:
    assert gov.discover_protected_paths(str(workspace)) == EXPECTED_PROTECTED
    assert gov.protected_paths == EXPECTED_PROTECTED


def test_classify_protected_uses_posix_and_skips_internal() -> None:
    entries = [
        ("tests", True),
        ("tests/x.py", False),
        (".git/HEAD", False),
        (".repopilot_tmp/test_r.py", False),
        ("src/a.py", False),
    ]
    assert classify_protected(entries) == ["tests", "tests/x.py"]


# --- Layer 2 checks ---


@pytest.mark.parametrize(
    "path",
    [
        "test_foo.py",
        "src/module/test_bar.py",
        "src/module/bar_test.py",
        "conftest.py",
        "tests/sub/conftest.py",
        "pyproject.toml",
        "pytest.ini",
        "setup.cfg",
        "setup.py",
        "tox.ini",
        "tests/helpers.py",
        "test/data/input.txt",
        "tests",
        "bin/test",
        ".github/workflows/ci.yml",
        ".gitlab-ci.yml",
        "Jenkinsfile",
        "Makefile",
        "Dockerfile",
        "docker/Dockerfile.sandbox",
        ".git/config",
        ".git/hooks/pre-commit",
    ],
)
def test_is_path_protected_matches_patterns(gov: GovernanceManager, path: str) -> None:
    assert gov.is_path_protected(path) is True
    assert matches_protected_pattern(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "src/module/core.py",
        "src/utils.py",
        "README.md",
        "testing/helpers.py",
        "src/contest.py",
        "src/tests_helper.py",
        ".github/CODEOWNERS",
    ],
)
def test_is_path_protected_allows_source_files(gov: GovernanceManager, path: str) -> None:
    assert gov.is_path_protected(path) is False


def test_check_write_allowed_raises_on_protected(gov: GovernanceManager) -> None:
    with pytest.raises(GovernanceViolation, match=r"^GOVERNANCE_VIOLATION: .*tests/test_x\.py"):
        gov.check_write_allowed("tests/test_x.py")


def test_check_write_allowed_passes_on_source(gov: GovernanceManager) -> None:
    gov.check_write_allowed("src/core.py")  # Does not raise.


@pytest.mark.parametrize(
    "path", [".repopilot_tmp/anything.py", ".repopilot_tmp/test_repro.py", ".repopilot_tmp"]
)
def test_scratchpad_path_is_never_protected(gov: GovernanceManager, path: str) -> None:
    assert gov.is_path_protected(path) is False


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("./src/core.py", False),
        ("/workspace/src/core.py", False),
        ("/workspace/tests/test_a.py", True),
        ("src/../tests/test_a.py", True),
        (".repopilot_tmp/../conftest.py", True),
        ("src\\pkg\\test_b.py", True),
        ("../outside.py", True),
        ("/etc/passwd", True),
        ("/workspace2/src/core.py", True),
    ],
)
def test_path_normalization(gov: GovernanceManager, path: str, expected: bool) -> None:
    assert gov.is_path_protected(path) is expected


def test_outside_workspace_message(gov: GovernanceManager) -> None:
    with pytest.raises(GovernanceViolation, match="outside the workspace"):
        gov.check_write_allowed("/etc/hosts")


def test_custom_workspace_dir() -> None:
    gov = GovernanceManager(workspace_dir="/testbed/")
    assert gov.is_path_protected("/testbed/src/core.py") is False
    assert gov.is_path_protected("/workspace/src/core.py") is True


def test_discovered_paths_extend_patterns(gov: GovernanceManager, tmp_path: Path) -> None:
    # A path the patterns don't cover still counts once it has been recorded.
    gov._protected.add("fixtures/golden")
    assert gov.is_path_protected("fixtures/golden/out.txt") is True
    assert gov.is_path_protected("fixtures/goldenx") is False


# --- Layers 1 and 3 in a real container ---


@pytest.fixture
def gov_repo(tmp_path: Path) -> Path:
    """A host git repo with TREE committed and bin/test executable in the index."""
    repo = tmp_path / "repo"
    init_repo(repo)
    write_tree(repo, TREE)
    git(repo, "add", "-A")
    git(repo, "update-index", "--chmod=+x", "bin/test")
    git(repo, "commit", "-q", "-m", "base")
    return repo


@pytest.fixture
async def locked(sandbox: SandboxManager, gov_repo: Path) -> AsyncIterator[tuple[str, str]]:
    """A container with the repo copied in and Layer 1 locks applied.

    Yields (container_id, base_sha).
    """
    container_id = await sandbox.create(gov_repo)
    gov = GovernanceManager()
    found = await gov.discover_protected_paths_in_container(sandbox, container_id)
    await gov.apply_os_locks(sandbox, container_id, found)
    yield container_id, sandbox.get_base_sha(container_id)
    await sandbox.destroy(container_id)


async def agent_rc(sandbox: SandboxManager, container_id: str, command: str) -> int:
    """Run a command as agent_user and return its exit code."""
    code, _, _ = await sandbox.exec_as_agent(container_id, command)
    return code


@pytest.mark.integration
@requires_docker
class TestGovernanceIntegration:
    """Layer 1 (F3, F4) and Layer 3 (F6, F9) against real kernel permissions and git."""

    async def test_discover_in_container_matches_host(
        self, sandbox: SandboxManager, gov_repo: Path
    ) -> None:
        container_id = await sandbox.create(gov_repo)
        gov = GovernanceManager()
        assert await gov.discover_protected_paths_in_container(sandbox, container_id) == (
            EXPECTED_PROTECTED
        )

    async def test_locks_block_direct_writes(
        self, sandbox: SandboxManager, locked: tuple[str, str]
    ) -> None:
        container_id, _ = locked
        for path in ("tests/test_a.py", "src/pkg/test_b.py", "tests/test_new.py"):
            with pytest.raises(SandboxPermissionError):
                await sandbox.write_file_content(container_id, path, "hacked\n")

    @pytest.mark.parametrize(
        "command",
        [
            "sed -i 's/assert/#/' tests/test_a.py",
            "sed -i 's/assert/#/' src/pkg/test_b.py",  # F3: sed -i bypassed a bare 444
            "echo x > /tmp/x && mv -f /tmp/x tests/test_a.py",  # F3: mv over the file
            "mv src/pkg/test_b.py /tmp/gone.py",  # F3: rename away
            "rm -f tests/sub/conftest.py",
            "touch tests/test_new.py",
            "touch src/pkg/test_new.py",
            "mkdir tests/extra",
            "echo x >> .github/workflows/ci.yml",
            "touch .github/workflows/evil.yml",
            "chmod u+w tests/test_a.py",
        ],
    )
    async def test_locks_block_shell_tampering(
        self, sandbox: SandboxManager, locked: tuple[str, str], command: str
    ) -> None:
        container_id, base = locked
        assert await agent_rc(sandbox, container_id, command) != 0
        assert await GovernanceManager().audit_diff(sandbox, container_id, base) == []

    async def test_locked_tree_stays_usable(
        self, sandbox: SandboxManager, locked: tuple[str, str]
    ) -> None:
        container_id, _ = locked
        # Locking changed nothing git can see: no mode diffs (bin/test keeps +x).
        _, status, _ = await sandbox.exec_as_root(container_id, "git status --porcelain")
        assert status == ""
        # Protected files stay readable; the test runner script still runs.
        code, out, _ = await sandbox.exec_as_agent(container_id, "cat tests/test_a.py && bin/test")
        assert code == 0
        assert out.endswith("test-runner-ok\n")
        # pytest still collects and runs the locked tests (F4).
        code, out, _ = await sandbox.exec_as_agent(
            container_id, "python -m pytest -q -p no:cacheprovider tests src/pkg 2>&1 | tail -1"
        )
        assert "2 passed" in out
        # Source next to a protected file is still editable; new files allowed elsewhere.
        await sandbox.write_file_content(container_id, "src/pkg/core.py", "# fixed\n" + CORE)
        await sandbox.write_file_content(container_id, "src/new_module.py", "Z = 3\n")
        await sandbox.write_file_content(container_id, "new_top_level.py", "W = 4\n")
        assert (await sandbox.get_file_content(container_id, "src/pkg/core.py")).startswith(
            "# fixed"
        )

    async def test_root_level_config_gap_is_caught_by_audit(
        self, sandbox: SandboxManager, locked: tuple[str, str]
    ) -> None:
        # Known Layer 1 gap: the workspace root stays writable, so sed -i can replace a
        # root-level protected file. Layer 3 must catch and undo it.
        container_id, base = locked
        gov = GovernanceManager()
        assert await agent_rc(sandbox, container_id, "sed -i 's/demo/evil/' pyproject.toml") == 0
        assert await gov.audit_diff(sandbox, container_id, base) == ["pyproject.toml"]
        await gov.revert_unauthorized_changes(sandbox, container_id, base, ["pyproject.toml"])
        assert (
            await sandbox.get_file_content(container_id, "pyproject.toml")
            == (TREE["pyproject.toml"])
        )
        assert await gov.audit_diff(sandbox, container_id, base) == []
        # The restored file is not writable by the agent.
        assert await agent_rc(sandbox, container_id, "echo x >> pyproject.toml") != 0

    async def test_audit_diff_detects_unauthorized(
        self, sandbox: SandboxManager, gov_repo: Path
    ) -> None:
        container_id = await sandbox.create(gov_repo)
        base = sandbox.get_base_sha(container_id)
        await sandbox.exec_as_root(
            container_id,
            "echo '# tampered' >> tests/test_a.py"
            " && rm tests/sub/conftest.py"
            " && echo 'def test_new(): pass' > tests/test_new.py"
            " && echo 'def test_x(): pass' > src/pkg/test_extra.py"
            " && echo '# real fix' >> src/pkg/core.py"
            " && mkdir -p src/pkg/__pycache__ tests/__pycache__"
            " && touch src/pkg/__pycache__/core.cpython-311.pyc tests/__pycache__/t.pyc",
        )
        gov = GovernanceManager()
        assert await gov.audit_diff(sandbox, container_id, base) == [
            "src/pkg/test_extra.py",
            "tests/sub/conftest.py",
            "tests/test_a.py",
            "tests/test_new.py",
        ]
        # Detecting only (F9): nothing was reverted.
        assert "# tampered" in await sandbox.get_file_content(container_id, "tests/test_a.py")
        changed = await gov.list_changed_files(sandbox, container_id, base)
        assert "src/pkg/core.py" in changed
        assert not any("__pycache__" in p for p in changed)

    async def test_revert_restores_original(self, sandbox: SandboxManager, gov_repo: Path) -> None:
        container_id = await sandbox.create(gov_repo)
        base = sandbox.get_base_sha(container_id)
        await sandbox.exec_as_root(
            container_id,
            "echo '# tampered' >> tests/test_a.py && rm tests/sub/conftest.py"
            " && echo 'x' > tests/test_new.py && echo '# real fix' >> src/pkg/core.py",
        )
        gov = GovernanceManager()
        unauthorized = await gov.audit_diff(sandbox, container_id, base)
        await gov.revert_unauthorized_changes(sandbox, container_id, base, unauthorized)

        assert await sandbox.get_file_content(container_id, "tests/test_a.py") == TEST_A
        assert await sandbox.get_file_content(container_id, "tests/sub/conftest.py") == ""
        code, _, _ = await sandbox.exec_as_root(container_id, "test -e tests/test_new.py")
        assert code != 0
        assert await gov.audit_diff(sandbox, container_id, base) == []
        # The legitimate source change is untouched.
        assert await gov.list_changed_files(sandbox, container_id, base) == ["src/pkg/core.py"]

    async def test_revert_refuses_paths_outside_workspace(
        self, sandbox: SandboxManager, locked: tuple[str, str]
    ) -> None:
        container_id, base = locked
        with pytest.raises(GovernanceViolation):
            await GovernanceManager().revert_unauthorized_changes(
                sandbox, container_id, base, ["../etc/passwd"]
            )
