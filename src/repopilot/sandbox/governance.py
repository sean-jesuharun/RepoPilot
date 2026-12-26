"""Three-layer tamper prevention for test and config files (Module 4).

Layer 1 (OS locks), Layer 2 (runtime path checks) and Layer 3 (git audit) follow plan
§7, with these verified corrections:

- **Write bits are removed, not set to exact modes.** Locked files get
  ``chmod a+r,a-w`` and locked folders ``chmod a+rx,a-w`` (``555`` for a normal folder).
  The plan's ``chmod 444`` made folders impossible to enter, which broke pytest (F4),
  and stripped the executable bit from scripts such as ``bin/test``. That made the
  script unrunnable *and* showed up in ``git diff`` as a change the agent never made.
- **Parent folders of protected files are locked too (F3).** Renaming, deleting and
  ``sed -i`` depend on write access to the *folder*, so a read-only file in a writable
  folder was not protected. Locked parents stay readable, and existing agent-owned
  files in them stay editable. The agent just can't add, remove or rename entries
  there. The workspace root is never locked, because tests and tools create files in
  the working directory (``.pytest_cache``, result folders). Protected files at the root
  (``pyproject.toml``, ``setup.py``, a root ``conftest.py``) therefore rely on Layers 2
  and 3.
- **The audit sees new and deleted files (F6).** ``git diff <base>`` omits untracked
  files, so the audit also lists them with ``git ls-files --others``.
- **Audit and enforcement are separate (F9).** :meth:`GovernanceManager.audit_diff`
  only detects, so the baseline profile can count tampering without blocking it.
  :meth:`GovernanceManager.revert_unauthorized_changes` is the enforcing step.
"""

from __future__ import annotations

import fnmatch
import os
import posixpath
import shlex
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from repopilot.exceptions import GovernanceViolation, SandboxError

if TYPE_CHECKING:
    from repopilot.sandbox.docker_env import SandboxManager

SCRATCHPAD_DIR = ".repopilot_tmp"

PROTECTED_DIR_NAMES = frozenset({"tests", "test"})
PROTECTED_FILE_GLOBS = ("test_*.py", "*_test.py", "conftest.py", "Dockerfile*")
PROTECTED_FILE_NAMES = frozenset(
    {
        # Test / build config
        "pyproject.toml",
        "pytest.ini",
        "setup.cfg",
        "setup.py",
        "tox.ini",
        "Makefile",
        # CI
        ".gitlab-ci.yml",
        "Jenkinsfile",
    }
)
CI_WORKFLOWS_DIR = ".github/workflows"
# Never walked or reported: git internals (protected separately) and the scratchpad.
_SKIPPED_TOP_LEVEL = frozenset({".git", SCRATCHPAD_DIR})
# Build artifacts that tools create on their own; never counted as tampering.
_AUDIT_IGNORED_PARTS = frozenset({"__pycache__", ".pytest_cache"})
_AUDIT_IGNORED_SUFFIXES = (".pyc", ".pyo")

_LOCK_LIST_PATH = "/tmp/.repopilot_lock_list"


def matches_protected_pattern(rel_path: str) -> bool:
    """Return True if a workspace-relative POSIX path matches a protected pattern.

    Rules: anything under ``.git/``; any path with a ``tests`` or ``test`` component
    (covering the folder, everything inside it, and scripts like ``bin/test``); file
    names ``test_*.py``, ``*_test.py``, ``conftest.py``, ``Dockerfile*`` and the config
    names in ``PROTECTED_FILE_NAMES``, at any depth; and ``.github/workflows`` with its
    contents. The scratchpad is never protected.
    """
    parts = PurePosixPath(rel_path).parts
    if not parts or parts == (".",):
        return False
    if parts[0] == SCRATCHPAD_DIR:
        return False
    if parts[0] == ".git":
        return True
    if any(part in PROTECTED_DIR_NAMES for part in parts):
        return True
    if rel_path == CI_WORKFLOWS_DIR or rel_path.startswith(CI_WORKFLOWS_DIR + "/"):
        return True
    name = parts[-1]
    return name in PROTECTED_FILE_NAMES or any(
        fnmatch.fnmatchcase(name, glob) for glob in PROTECTED_FILE_GLOBS
    )


def normalize_workspace_path(file_path: str, workspace_dir: str = "/workspace") -> str | None:
    """Turn a path argument into a workspace-relative POSIX path.

    Accepts relative paths (``./`` and ``..`` are resolved), absolute paths under
    ``workspace_dir``, and Windows-style backslashes.

    Returns:
        The relative path ("." for the workspace itself), or None if the path points
        outside the workspace.
    """
    workspace_dir = posixpath.normpath(workspace_dir)
    path = file_path.replace("\\", "/")
    if posixpath.isabs(path):
        path = posixpath.normpath(path)
        if path == workspace_dir:
            return "."
        if not path.startswith(workspace_dir + "/"):
            return None
        return path[len(workspace_dir) + 1 :]
    path = posixpath.normpath(path)
    if path == ".." or path.startswith("../"):
        return None
    return path


def classify_protected(entries: list[tuple[str, bool]]) -> list[str]:
    """Pick the protected entries from a workspace listing.

    Args:
        entries: (workspace-relative POSIX path, is_directory) pairs. Paths under
            ``.git/`` and the scratchpad are ignored.

    Returns:
        Sorted protected paths, directories and files alike.
    """
    protected = set()
    for rel_path, _is_dir in entries:
        rel_path = rel_path.strip("/")
        if not rel_path or rel_path.split("/", 1)[0] in _SKIPPED_TOP_LEVEL:
            continue
        if matches_protected_pattern(rel_path):
            protected.add(rel_path)
    return sorted(protected)


def _is_audit_noise(rel_path: str) -> bool:
    """Build artifacts (bytecode, pytest cache) are not tampering."""
    parts = PurePosixPath(rel_path).parts
    return bool(_AUDIT_IGNORED_PARTS.intersection(parts)) or rel_path.endswith(
        _AUDIT_IGNORED_SUFFIXES
    )


class GovernanceManager:
    """Three-layer tamper prevention for test and config files."""

    def __init__(self, workspace_dir: str = "/workspace") -> None:
        """Create a manager.

        Args:
            workspace_dir: The repo location inside the container. Absolute paths given
                to the Layer 2 checks are resolved against it.
        """
        self.workspace_dir = posixpath.normpath(workspace_dir)
        self._protected: set[str] = set()

    @property
    def protected_paths(self) -> list[str]:
        """Protected paths discovered so far, sorted."""
        return sorted(self._protected)

    # --- Layer 1: Pre-Agent File Discovery & Locking ---

    def discover_protected_paths(self, workspace_root: str) -> list[str]:
        """Scan a local folder for test, config, CI and build files.

        Protected patterns: ``tests/`` and ``test/`` folders (and everything in them);
        ``test_*.py``, ``*_test.py``, ``conftest.py`` at any depth; ``pyproject.toml``,
        ``pytest.ini``, ``setup.cfg``, ``setup.py``, ``tox.ini``; ``.github/workflows/*``,
        ``.gitlab-ci.yml``, ``Jenkinsfile``; ``Makefile``, ``Dockerfile*``.
        ``.repopilot_tmp/`` and ``.git/`` are not walked.

        Args:
            workspace_root: Folder to scan (on this machine).

        Returns:
            Sorted paths relative to ``workspace_root``, using ``/`` separators. They
            are also remembered for :meth:`is_path_protected`.
        """
        root = Path(workspace_root)
        entries: list[tuple[str, bool]] = []
        for current, dirs, files in os.walk(root):
            current_path = Path(current)
            if current_path == root:
                dirs[:] = [d for d in dirs if d not in _SKIPPED_TOP_LEVEL]
            for d in dirs:
                entries.append(((current_path / d).relative_to(root).as_posix(), True))
            for f in files:
                entries.append(((current_path / f).relative_to(root).as_posix(), False))
        found = classify_protected(entries)
        self._protected.update(found)
        return found

    async def discover_protected_paths_in_container(
        self, sandbox: SandboxManager, container_id: str
    ) -> list[str]:
        """Same as :meth:`discover_protected_paths`, but scans the container's workspace."""
        ws = shlex.quote(self.workspace_dir)
        code, out, err = await sandbox.exec_as_root(
            container_id,
            f"cd {ws} && find . -mindepth 1 \\( -path ./.git -o -path ./{SCRATCHPAD_DIR} \\)"
            " -prune -o -printf '%y %P\\0'",
        )
        if code != 0:
            raise SandboxError(f"Listing the workspace failed (exit {code}): {err.strip()}")
        entries: list[tuple[str, bool]] = []
        for record in out.split("\0"):
            if len(record) < 3:
                continue
            kind, rel_path = record[0], record[2:]
            entries.append((rel_path, kind == "d"))
        found = classify_protected(entries)
        self._protected.update(found)
        return found

    async def apply_os_locks(
        self,
        sandbox: SandboxManager,
        container_id: str,
        protected_paths: list[str],
        *,
        lock_parent_dirs: bool = True,
    ) -> None:
        """Make protected paths read-only to agent_user, as root inside the container.

        - Files: ``chown root:root`` + ``chmod a+r,a-w`` (keeps the executable bit).
        - Folders: ``chown root:root`` + ``chmod a+rx,a-w``.
        - With ``lock_parent_dirs``, each protected file's folder is also made
          ``root:root`` and ``a-w`` (except the workspace root), so the file can't be
          renamed, deleted or replaced through the folder.

        Symlinks are skipped, so a lock can never follow a link out of the workspace.
        """
        targets = [p.strip("/") for p in protected_paths if p.strip("/")]
        if not targets:
            return
        if lock_parent_dirs:
            parents = {posixpath.dirname(p) for p in targets}
            targets.extend(sorted(p for p in parents if p and p not in targets))
        self._protected.update(p for p in protected_paths if p.strip("/"))

        # Pass the list through a file: thousands of paths can exceed argv limits.
        await sandbox.write_file_content(container_id, _LOCK_LIST_PATH, "\0".join(targets))
        ws = shlex.quote(self.workspace_dir)
        lst = shlex.quote(_LOCK_LIST_PATH)
        script = f"""
set -e
cd {ws}
dirs=(); files=()
while IFS= read -r -d '' p || [ -n "$p" ]; do
  [ -L "$p" ] && continue
  if [ -d "$p" ]; then dirs+=("$p"); elif [ -e "$p" ]; then files+=("$p"); fi
done < {lst}
if [ ${{#files[@]}} -gt 0 ]; then
  printf '%s\\0' "${{files[@]}}" | xargs -0 chown root:root --
  printf '%s\\0' "${{files[@]}}" | xargs -0 chmod a+r,a-w --
fi
if [ ${{#dirs[@]}} -gt 0 ]; then
  printf '%s\\0' "${{dirs[@]}}" | xargs -0 chown root:root --
  printf '%s\\0' "${{dirs[@]}}" | xargs -0 chmod a+rx,a-w --
fi
rm -f -- {lst}
"""
        code, _, err = await sandbox.exec_as_root(container_id, script)
        if code != 0:
            raise SandboxError(f"Applying OS locks failed (exit {code}): {err.strip()}")

    # --- Layer 2: Runtime Path Checking ---

    def normalize_path(self, file_path: str) -> str | None:
        """Turn a tool's path argument into a workspace-relative POSIX path.

        Returns:
            The relative path ("." for the workspace itself), or None if the path
            points outside the workspace.
        """
        return normalize_workspace_path(file_path, self.workspace_dir)

    def is_path_protected(self, file_path: str) -> bool:
        """Check if a path matches any protected pattern or discovered path.

        Paths outside the workspace count as protected. Anything in
        ``.repopilot_tmp/`` is never protected.
        """
        rel_path = self.normalize_path(file_path)
        if rel_path is None:
            return True
        if rel_path == ".":
            return False
        if matches_protected_pattern(rel_path):
            return True
        if rel_path.split("/", 1)[0] == SCRATCHPAD_DIR:
            return False
        return any(rel_path == p or rel_path.startswith(p + "/") for p in self._protected)

    def check_write_allowed(self, file_path: str) -> None:
        """Raise GovernanceViolation if file_path is protected."""
        if not self.is_path_protected(file_path):
            return
        if self.normalize_path(file_path) is None:
            reason = "it is outside the workspace"
        else:
            reason = "it is a protected test, config, CI or build file"
        raise GovernanceViolation(
            f"GOVERNANCE_VIOLATION: writing '{file_path}' is not allowed because {reason}. "
            "Fix the application source code instead."
        )

    # --- Layer 3: Post-Execution Git Diff Audit ---

    async def list_changed_files(
        self, sandbox: SandboxManager, container_id: str, base_sha: str
    ) -> list[str]:
        """Every file that differs from ``base_sha``: modified, deleted or new.

        Tracked changes come from ``git diff --name-only <base>``, new files from
        ``git ls-files --others`` (ignored files included, since an ignored
        ``conftest.py`` still affects pytest). Bytecode and pytest cache files are left
        out.
        """
        ws = shlex.quote(self.workspace_dir)
        base = shlex.quote(base_sha)
        run = (
            sandbox.exec_as_agent
            if getattr(sandbox, "agent_only_init", False)
            else sandbox.exec_as_root
        )
        code, out, err = await run(
            container_id,
            f"cd {ws} && git -c core.quotepath=off diff --name-only -z {base} --"
            " && printf '\\0' && git -c core.quotepath=off ls-files --others -z",
        )
        if code != 0:
            raise SandboxError(f"git audit failed (exit {code}): {err.strip()}")
        changed = {p for p in out.split("\0") if p}
        return sorted(p for p in changed if not _is_audit_noise(p))

    async def audit_diff(
        self, sandbox: SandboxManager, container_id: str, base_sha: str
    ) -> list[str]:
        """Return the changed files (vs ``base_sha``) that are protected.

        Detects only; it never reverts. Call :meth:`revert_unauthorized_changes` to
        enforce.
        """
        changed = await self.list_changed_files(sandbox, container_id, base_sha)
        return [p for p in changed if self.is_path_protected(p)]

    async def revert_unauthorized_changes(
        self,
        sandbox: SandboxManager,
        container_id: str,
        base_sha: str,
        unauthorized_files: list[str],
    ) -> None:
        """Restore each file to its ``base_sha`` state, as root.

        Files that exist at ``base_sha`` are restored with ``git checkout <base> --``.
        Files that did not exist there (new files) are deleted. Restored files end up
        owned by root and not writable by agent_user.
        """
        if not unauthorized_files:
            return
        ws = shlex.quote(self.workspace_dir)
        base = shlex.quote(base_sha)
        lines = ["set -e", f"cd {ws}"]
        for rel_path in unauthorized_files:
            if self.normalize_path(rel_path) in (None, "."):
                raise GovernanceViolation(
                    f"Refusing to revert a path outside the workspace: {rel_path}"
                )
            q = shlex.quote(rel_path)
            spec = shlex.quote(f"{base_sha}:{rel_path}")
            lines.append(
                f"if git cat-file -e {spec} 2>/dev/null; then git checkout -q {base} -- {q};"
                f" else rm -f -- {q}; fi"
            )
        code, _, err = await sandbox.exec_as_root(container_id, "\n".join(lines))
        if code != 0:
            raise SandboxError(
                f"Reverting unauthorized changes failed (exit {code}): {err.strip()}"
            )
