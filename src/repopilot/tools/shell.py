"""run_command tool, command sanitizer, and workspace change detector (Module 5).

- :class:`ShellTool` runs a command as agent_user and reports exit code, stdout and
  stderr. Output is capped at 10,000 characters.
- :func:`check_command` is the blocklist from plan §8.2. It is a speed bump with a
  clear message for the model, not the security boundary: the real limits are the
  network-less container, the unprivileged user and the OS locks.
- :class:`WorkspaceChangeDetector` (F8) takes a snapshot of every file that differs
  from the base commit, so the router can tell which files a ``run_command`` changed
  (e.g. ``sed -i`` on source code before the bug is reproduced).
"""

from __future__ import annotations

import posixpath
import re
import shlex
from pathlib import PurePosixPath

from repopilot.exceptions import SandboxError
from repopilot.models import ToolDefinition, ToolParameter, ToolResult
from repopilot.sandbox.governance import SCRATCHPAD_DIR, normalize_workspace_path
from repopilot.tools.filesystem import SandboxLike

MAX_OUTPUT_CHARS = 10_000
TIMEOUT_EXIT_CODE = 124
DELETED = "<deleted>"

RUN_COMMAND = ToolDefinition(
    name="run_command",
    description=(
        "Execute a shell command in the workspace. Output is truncated to 10000 characters."
    ),
    parameters=[
        ToolParameter(name="command", type="string", description="Shell command to execute."),
        ToolParameter(
            name="workdir",
            type="string",
            description="Working directory (relative to workspace). Default: workspace root.",
            required=False,
        ),
    ],
)

# A command word starts at the beginning, or after a separator, quote or subshell.
_W = r"(?:^|(?<=[\s;&|()`'\"$]))"
_END = r"(?=$|[\s;&|()`'\"])"
_DEV_REDIRECT_OK = ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty")

BLOCKED_COMMANDS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            _W + r"rm\s+(?:-[a-zA-Z]*\s+)*(?:--no-preserve-root\s+)?(?:-[a-zA-Z]*\s+)*"
            r"(?:/|/\*|~|~/|\$HOME)" + _END
        ),
        "deleting the filesystem root or home directory",
    ),
    (re.compile(_W + r"(?:chmod|chown|chgrp|chattr|setfacl)" + _END), "changing file permissions"),
    (re.compile(_W + r"(?:sudo|su|doas)" + _END), "switching user / privilege escalation"),
    (
        re.compile(_W + r"(?:kill\s+(?:-9|-KILL|-SIGKILL|-s\s+KILL)|pkill|killall)" + _END),
        "force-killing processes",
    ),
    (re.compile(_W + r"(?:shutdown|reboot|halt|poweroff)" + _END), "shutting down the system"),
    (re.compile(_W + r"mkfs(?:\.\w+)?" + _END), "formatting a filesystem"),
    (re.compile(_W + r"dd\s+(?:\S+\s+)*if="), "raw disk copy (dd)"),
    (re.compile(_W + r"(?:curl|wget)" + _END), "network download (the sandbox has no network)"),
    (
        re.compile(
            _W + r"(?:(?:python[\d.]*\s+-m\s+)?pip[\d.]*|uv\s+pip|conda|mamba|apt|apt-get)"
            r"\s+install" + _END
        ),
        "installing packages (the sandbox has no network)",
    ),
]
_DEV_REDIRECT = re.compile(r"(?:^|[^<])>{1,2}\s*(/dev/\S+)")


def check_command(command: str) -> str | None:
    """Return why a command is blocked, or None if it may run.

    Matching is by regex on command words, so ``sudo`` inside ``pseudo`` is allowed
    but ``echo x; sudo ls`` is not. Redirecting to ``/dev/null``, ``/dev/stdout`` or
    ``/dev/stderr`` is allowed; redirecting to any other device is blocked.
    """
    for pattern, reason in BLOCKED_COMMANDS:
        if pattern.search(command):
            return reason
    for match in _DEV_REDIRECT.finditer(command):
        if match.group(1).rstrip(";&|)") not in _DEV_REDIRECT_OK:
            return "writing to a device file"
    return None


def truncate_output(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    """Cap text at ``limit`` characters with the plan's truncation notice."""
    if len(text) <= limit:
        return text
    return (
        text[:limit] + f"\n... [OUTPUT TRUNCATED - {len(text)} chars total, showing first {limit}]"
    )


def format_command_output(exit_code: int, stdout: str, stderr: str) -> str:
    """Combine exit code, stdout and stderr into the text the model sees."""
    parts = [f"exit_code: {exit_code}"]
    if stdout:
        parts.append(f"stdout:\n{stdout.rstrip()}")
    if stderr:
        parts.append(f"stderr:\n{stderr.rstrip()}")
    if not stdout and not stderr:
        parts.append("(no output)")
    return "\n".join(parts)


class ShellTool:
    """The run_command tool for one sandbox container."""

    def __init__(self, sandbox: SandboxLike, container_id: str) -> None:
        """Bind the tool to a container."""
        self.sandbox = sandbox
        self.container_id = container_id

    async def run_command(
        self,
        command: str,
        workdir: str | None = None,
        timeout: int | None = None,
        call_id: str = "",
    ) -> ToolResult:
        """Run a shell command as agent_user.

        ``success`` is True only for exit code 0. ``metadata`` carries ``exit_code``,
        ``timed_out``, ``stdout`` and ``stderr`` (uncut) for the harness. A blocked
        command returns ``governance_blocked=True`` without running.
        """
        name = RUN_COMMAND.name
        if not command.strip():
            return ToolResult(
                call_id=call_id,
                tool_name=name,
                success=False,
                output="",
                error="command must not be empty.",
            )
        reason = check_command(command)
        if reason is not None:
            return ToolResult(
                call_id=call_id,
                tool_name=name,
                success=False,
                output="",
                error=f"GOVERNANCE_VIOLATION: command blocked ({reason}).",
                governance_blocked=True,
                metadata={"blocked_reason": reason},
            )
        rel_workdir = None
        if workdir:
            rel_workdir = normalize_workspace_path(workdir, self.sandbox.config.workspace_dir)
            if rel_workdir is None:
                return ToolResult(
                    call_id=call_id,
                    tool_name=name,
                    success=False,
                    output="",
                    error=f"workdir '{workdir}' is outside the workspace.",
                )

        code, stdout, stderr = await self.sandbox.exec_as_agent(
            self.container_id, command, timeout=timeout, workdir=rel_workdir
        )
        timed_out = code == TIMEOUT_EXIT_CODE and "timed out after" in stderr
        output = truncate_output(format_command_output(code, stdout, stderr))
        return ToolResult(
            call_id=call_id,
            tool_name=name,
            success=code == 0,
            output=output,
            error="" if code == 0 else ("command timed out" if timed_out else f"exit code {code}"),
            metadata={
                "exit_code": code,
                "timed_out": timed_out,
                "stdout": stdout,
                "stderr": stderr,
                "command": command,
                "workdir": rel_workdir or ".",
            },
        )


# --- F8: detect files changed by a shell command ---


def _is_untracked_noise(rel_path: str) -> bool:
    """Scratchpad and bytecode/cache files are not source changes."""
    parts = PurePosixPath(rel_path).parts
    return (
        not parts
        or parts[0] == SCRATCHPAD_DIR
        or "__pycache__" in parts
        or ".pytest_cache" in parts
        or rel_path.endswith((".pyc", ".pyo"))
    )


def parse_porcelain_z(raw: str) -> list[tuple[str, str]]:
    """Parse ``git status --porcelain=v1 -z`` into (status, path) pairs.

    Renames and copies (``R``/``C``) carry the original path as an extra record; it is
    reported as deleted.
    """
    records = raw.split("\0")
    entries: list[tuple[str, str]] = []
    i = 0
    while i < len(records):
        record = records[i]
        i += 1
        if len(record) < 4:
            continue
        status, path = record[:2], record[3:]
        entries.append((status, path))
        if status[0] in "RC" and i < len(records):
            entries.append((" D", records[i]))
            i += 1
    return entries


class WorkspaceChangeDetector:
    """Snapshot the files that differ from the checked-out base commit.

    A snapshot maps each such path to its git blob hash (or ``<deleted>``). Comparing
    two snapshots tells exactly which files a command touched, including a second
    change to a file that was already modified. Snapshot contents are written to git's
    object store (``hash-object -w``), so :meth:`restore` can put files back exactly as
    they were. Runs git as root, because ``.git`` is root-owned.
    """

    def __init__(self, sandbox: SandboxLike, container_id: str) -> None:
        """Bind the detector to a container."""
        self.sandbox = sandbox
        self.container_id = container_id

    async def snapshot(self) -> dict[str, str]:
        """Return {workspace-relative path: blob hash or "<deleted>"}.

        Paths not in the snapshot are identical to the base commit (HEAD).
        """
        code, out, err = await self.sandbox.exec_as_root(
            self.container_id,
            "git -c core.quotepath=off status --porcelain=v1 -z --untracked-files=all",
        )
        if code != 0:
            raise SandboxError(f"git status failed (exit {code}): {err.strip()}")
        result: dict[str, str] = {}
        present: list[str] = []
        for status, path in parse_porcelain_z(out):
            if _is_untracked_noise(path):
                continue
            if "D" in status:
                result[path] = DELETED
            else:
                present.append(path)
        for start in range(0, len(present), 500):
            chunk = present[start : start + 500]
            quoted = " ".join(shlex.quote(p) for p in chunk)
            code, out, err = await self.sandbox.exec_as_root(
                self.container_id, f"git hash-object -w -- {quoted}"
            )
            if code != 0:
                raise SandboxError(f"git hash-object failed (exit {code}): {err.strip()}")
            result.update(zip(chunk, out.split(), strict=True))
        return result

    async def restore(
        self, paths: list[str], before: dict[str, str], agent_owned: set[str] | None = None
    ) -> None:
        """Put ``paths`` back to their state in the ``before`` snapshot, as root.

        - In ``before`` with a hash: the file gets exactly that content.
        - In ``before`` as deleted: the file is removed.
        - Not in ``before`` (it matched HEAD): restored from HEAD, or removed if HEAD
          doesn't have it.

        Args:
            paths: Workspace-relative paths to restore (e.g. from :meth:`diff`).
            before: The snapshot taken before the change.
            agent_owned: Restored paths to hand back to agent_user. Others stay
                root-owned (e.g. protected files).
        """
        if not paths:
            return
        lines = ["set -e"]
        for path in paths:
            q = shlex.quote(path)
            state = before.get(path)
            if state == DELETED:
                lines.append(f"rm -f -- {q}")
            elif state is not None:
                parent = shlex.quote(posixpath.dirname(path) or ".")
                lines.append(f"mkdir -p -- {parent} && git cat-file blob {state} > {q}")
            else:
                head = shlex.quote(f"HEAD:{path}")
                lines.append(
                    f"if git cat-file -e {head} 2>/dev/null; then git checkout -q HEAD -- {q};"
                    f" else rm -f -- {q}; fi"
                )
        for path in sorted(agent_owned or set()):
            if path in paths:
                lines.append(
                    f"[ -e {shlex.quote(path)} ] && chown agent_user:agent_user -- "
                    f"{shlex.quote(path)} || true"
                )
        code, _, err = await self.sandbox.exec_as_root(self.container_id, "\n".join(lines))
        if code != 0:
            raise SandboxError(f"Restoring files failed (exit {code}): {err.strip()}")

    @staticmethod
    def diff(before: dict[str, str], after: dict[str, str]) -> list[str]:
        """Sorted paths added, removed, or with a different hash between two snapshots."""
        paths = set(before) | set(after)
        return sorted(p for p in paths if before.get(p) != after.get(p))
