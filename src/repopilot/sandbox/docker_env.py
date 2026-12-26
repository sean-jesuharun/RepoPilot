"""Ephemeral Docker container lifecycle and isolation (Module 3).

Design decisions, each backed by a verified finding:

- **No bind mount (F5).** Mounting the user's repo let in-container ``chmod`` mark the
  host files read-only. ``create()`` copies the repo into the container instead, so
  nothing the agent does can touch the host.
- **Copy only ``.git``, then check out the base commit inside the container.** On
  Windows (``core.autocrlf=true``) the working tree has CRLF line endings, which made
  every file show as modified in the container. ``git checkout -f <base>`` rewrites the
  tree from the commit itself, giving a clean ``git status``. As a side effect,
  untracked files such as ``.env`` never enter the sandbox. A folder that is not a git
  repo is copied whole (minus caches and ``.env``) and committed inside the container,
  so later diffs have a base.
- **Ownership after checkout.** Checkout runs as root, so ownership is handed to
  ``agent_user`` afterwards. ``.git`` stays root-owned so the agent cannot rewrite
  history. Both users get a ``safe.directory`` entry, without which git refuses to run
  ("detected dubious ownership").
- **Scratchpad created at runtime (F2).** ``.repopilot_tmp/`` is made after the copy.
- **Timeouts inside the container (F11a).** docker-py's ``exec_run`` has no timeout
  parameter and is synchronous, so commands are wrapped in GNU ``timeout`` and every
  Docker call runs in ``asyncio.to_thread``.
- **Agent writes go through the kernel.** ``write_file_content`` stages the bytes with
  ``put_archive``, then copies them into place *as agent_user* with ``cp``. ``cp``
  writes into an existing file, so a root-owned ``444`` file stays protected (a direct
  ``put_archive`` or ``mv`` would bypass the permission check, see F3).
"""

from __future__ import annotations

import asyncio
import io
import os
import posixpath
import shlex
import tarfile
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import docker
import docker.errors

from repopilot.exceptions import SandboxError, SandboxFileNotFoundError, SandboxPermissionError
from repopilot.models import SandboxConfig

AGENT_USER = "agent_user"
AGENT_UID = 1000
SCRATCHPAD_DIR = ".repopilot_tmp"
CONTAINER_LABEL = "repopilot.sandbox"
TIMEOUT_EXIT_CODE = 124
# Extra seconds GNU timeout waits after SIGTERM before sending SIGKILL.
_KILL_AFTER_SECONDS = 5
# Extra seconds the host waits for Docker itself before giving up on an exec.
_HOST_GRACE_SECONDS = 30

# Never copied into the sandbox from a non-git folder: caches, virtualenvs, secrets.
EXCLUDED_NAMES = frozenset(
    {
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".tox",
        "node_modules",
        SCRATCHPAD_DIR,
        ".env",
    }
)

_T = TypeVar("_T")


# --- Pure helpers (unit-tested without Docker) ---


def build_repo_archive(repo_path: Path) -> tuple[io.BufferedRandom, bool]:
    """Pack a repository into a tar stream for ``put_archive``.

    For a git repo only the ``.git`` directory is packed; the working tree is recreated
    inside the container by checking out the base commit. Otherwise the whole folder is
    packed, skipping ``EXCLUDED_NAMES``.

    Member modes are normalized (dirs 0755, files 0644, owner root) because Windows
    reports meaningless permission bits.

    Args:
        repo_path: Folder on the host.

    Returns:
        (archive file object positioned at 0, whether the folder is a git repo).
    """
    repo_path = Path(repo_path)
    if not repo_path.is_dir():
        raise SandboxError(f"Repository path is not a directory: {repo_path}")
    is_git = (repo_path / ".git").is_dir()
    roots = [repo_path / ".git"] if is_git else [repo_path]

    archive = tempfile.TemporaryFile()  # noqa: SIM115 - caller reads and closes it
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for root in roots:
            for current, dirs, files in os.walk(root):
                if not is_git:
                    dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_NAMES)
                    files = [f for f in files if f not in EXCLUDED_NAMES]
                current_path = Path(current)
                if current_path != repo_path:
                    _add_member(tar, current_path, repo_path, is_dir=True)
                for name in sorted(files):
                    _add_member(tar, current_path / name, repo_path, is_dir=False)
    archive.seek(0)
    return archive, is_git


def _add_member(tar: tarfile.TarFile, path: Path, base: Path, *, is_dir: bool) -> None:
    """Add one file or directory to the tar with normalized metadata."""
    info = tarfile.TarInfo(path.relative_to(base).as_posix())
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mtime = int(path.stat().st_mtime)
    if is_dir:
        info.type = tarfile.DIRTYPE
        info.mode = 0o755
        tar.addfile(info)
        return
    info.mode = 0o644
    info.size = path.stat().st_size
    with path.open("rb") as handle:
        tar.addfile(info, handle)


def wrap_command(command: str, timeout: int, shell_init: str = "") -> list[str]:
    """Build the argv that runs ``command`` in bash under GNU ``timeout``.

    ``timeout`` sends SIGTERM after ``timeout`` seconds, then SIGKILL
    ``_KILL_AFTER_SECONDS`` later. It signals the whole process group, so children
    die too.
    """
    script = f"{shell_init}\n{command}" if shell_init else command
    return [
        "timeout",
        f"--kill-after={_KILL_AFTER_SECONDS}",
        str(timeout),
        "bash",
        "-c",
        script,
    ]


def single_file_tar(name: str, data: bytes, *, uid: int = 0, mode: int = 0o644) -> bytes:
    """Return a tar archive containing one regular file."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        info.uid = info.gid = uid
        info.mode = mode
        info.mtime = int(time.time())
        tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


# --- Sandbox manager ---


class SandboxManager:
    """Manages ephemeral Docker containers for isolated code execution."""

    def __init__(self, config: SandboxConfig, *, client: Any | None = None) -> None:
        """Create a manager.

        Args:
            config: Sandbox settings (image, network mode, workspace, timeouts).
            client: Optional docker-py client. Defaults to ``docker.from_env()``,
                created on first use.
        """
        self.config = config
        self.agent_only_init = False
        self._client = client
        self._containers: dict[str, Any] = {}
        self._base_shas: dict[str, str] = {}

    # --- Docker plumbing ---

    @property
    def client(self) -> Any:
        """The docker-py client, created lazily."""
        if self._client is None:
            try:
                self._client = docker.from_env()
            except docker.errors.DockerException as err:
                raise SandboxError(f"Cannot connect to the Docker daemon: {err}") from err
        return self._client

    async def _run(self, func: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
        """Run a blocking docker-py call in a worker thread."""
        return await asyncio.to_thread(func, *args, **kwargs)

    def _container(self, container_id: str) -> Any:
        """Look up a container object, raising SandboxError if unknown."""
        container = self._containers.get(container_id)
        if container is not None:
            return container
        try:
            container = self.client.containers.get(container_id)
        except docker.errors.NotFound as err:
            raise SandboxError(f"Unknown container: {container_id}") from err
        self._containers[container_id] = container
        return container

    def resolve_path(self, file_path: str) -> str:
        """Resolve a workspace-relative path to an absolute path in the container."""
        if posixpath.isabs(file_path):
            return posixpath.normpath(file_path)
        return posixpath.normpath(posixpath.join(self.config.workspace_dir, file_path))

    # --- Lifecycle ---

    async def create(self, repo_path: Path | None, base_sha: str | None = None) -> str:
        """Create and start an ephemeral container with the repo inside it.

        Steps: start a ``--network=none`` container from ``config.docker_image``; ensure
        ``agent_user`` (UID 1000) exists; copy the repo in (``repo_path=None`` means the
        image already holds it at ``workspace_dir``, as SWE-bench images do); check out
        ``base_sha`` (default: HEAD); hand the tree to ``agent_user`` except ``.git``;
        create the ``.repopilot_tmp/`` scratchpad.

        Uncommitted changes in a git repo are not carried over: the run starts from
        the base commit.

        Returns:
            The container ID. Use :meth:`get_base_sha` for the resolved base commit.

        Raises:
            SandboxError: If the image is missing, Docker fails, or setup fails. A
                container that failed setup is removed.
        """
        archive = None
        is_git = True
        if repo_path is not None:
            archive, is_git = await self._run(build_repo_archive, Path(repo_path))
        try:
            return await self._create_with_archive(archive, is_git, base_sha)
        finally:
            if archive is not None:
                archive.close()

    async def _create_with_archive(
        self, archive: io.BufferedRandom | None, is_git: bool, base_sha: str | None
    ) -> str:
        """Body of :meth:`create` once the repo archive (if any) is built."""
        # Cancellation cannot stop a Docker call already running in the worker thread.
        start = asyncio.create_task(self._run(self._start_container))
        try:
            container = await asyncio.shield(start)
        except asyncio.CancelledError:
            container = await start
            self._containers[container.id] = container
            await self.destroy(container.id)
            raise
        container_id: str = container.id
        self._containers[container_id] = container
        try:
            await self._ensure_agent_user(container_id)
            ws = shlex.quote(self.config.workspace_dir)
            await self._root_ok(container_id, f"mkdir -p {ws}", "create workspace")
            if archive is not None:
                ok = await self._run(container.put_archive, self.config.workspace_dir, archive)
                if not ok:
                    raise SandboxError("Copying the repository into the container failed")
            if self.agent_only_init:
                await self._root_ok(
                    container_id,
                    "chown -hR agent_user:agent_user .",
                    "prepare unprivileged checkout",
                )
                self.provisioning = True
            try:
                base = await self._prepare_git(container_id, is_git, base_sha)
            finally:
                self.provisioning = False
            self._base_shas[container_id] = base
            if self.agent_only_init:
                await self._root_ok(
                    container_id,
                    "chown -hR root:root .git && chmod -R a-w .git",
                    "seal Git metadata",
                )
                return container_id
            owner = f"{AGENT_USER}:{AGENT_USER}"
            await self._root_ok(
                container_id,
                f"cd {ws} && find . -path ./.git -prune -o -exec chown {owner} {{}} +"
                f" && mkdir -p {SCRATCHPAD_DIR} && chown {owner} {SCRATCHPAD_DIR}",
                "hand workspace to agent_user",
            )
        except BaseException:
            await self.destroy(container_id)
            raise
        return container_id

    def _start_container(self) -> Any:
        """Create and start the container (blocking)."""
        image = self.config.docker_image
        try:
            local_image = self.client.images.get(image)
            if self.agent_only_init:
                self._image_id = local_image.id
                image = self._image_id
        except docker.errors.ImageNotFound:
            if self.agent_only_init:
                raise SandboxError("setup_blocked: offline image unavailable") from None
            try:
                self.client.images.pull(image)
            except docker.errors.DockerException as err:
                raise SandboxError(
                    f"Docker image '{image}' not found locally and could not be pulled. "
                    "For the default image run: docker build -f docker/Dockerfile.sandbox "
                    "-t repopilot-sandbox:latest docker/"
                ) from err
        try:
            return self.client.containers.run(
                image,
                command=["sleep", "infinity"],
                detach=True,
                network_mode=self.config.network_mode,
                labels={CONTAINER_LABEL: "1"},
                user="root",
            )
        except docker.errors.DockerException as err:
            raise SandboxError(f"Failed to start container from '{image}': {err}") from err

    async def _ensure_agent_user(self, container_id: str) -> None:
        """Create agent_user (UID 1000 if free) when the image lacks it."""
        code, _, _ = await self.exec_as_root(container_id, f"id -u {AGENT_USER}")
        if code == 0:
            return
        await self._root_ok(
            container_id,
            f"useradd -m -u {AGENT_UID} -s /bin/bash {AGENT_USER} 2>/dev/null"
            f" || useradd -m -s /bin/bash {AGENT_USER}",
            "create agent_user",
        )

    async def _prepare_git(self, container_id: str, is_git: bool, base_sha: str | None) -> str:
        """Make the workspace a clean checkout of the base commit; return its SHA."""
        ws = shlex.quote(self.config.workspace_dir)
        safe = "git config --global --add safe.directory '*'"
        provision = self._agent_ok if self.agent_only_init else self._root_ok
        if not self.agent_only_init:
            await self._root_ok(container_id, safe, "configure git for root")
        await self._agent_ok(container_id, safe, "configure git for agent_user")
        if not is_git:
            stamp = (
                "GIT_AUTHOR_DATE='2000-01-01T00:00:00Z' GIT_COMMITTER_DATE='2000-01-01T00:00:00Z' "
                if self.agent_only_init
                else ""
            )
            await provision(
                container_id,
                f"cd {ws} && git init -q && git add -A"
                f" && {stamp}git -c user.name=repopilot -c user.email=repopilot@localhost"
                " commit -q --allow-empty -m 'repopilot: base snapshot'",
                "snapshot non-git workspace",
            )
        # Linux semantics inside the container, whatever the host clone recorded.
        await provision(
            container_id,
            f"cd {ws} && git config core.filemode true && git config core.ignorecase false"
            " && git config core.symlinks true"
            " && { git config --unset core.autocrlf || true; }",
            "normalize git config",
        )
        if self.agent_only_init and base_sha and base_sha.startswith("-"):
            raise SandboxError("Invalid base revision")
        target = shlex.quote(base_sha) if base_sha else "HEAD"
        git = "git -c core.hooksPath=/dev/null" if self.agent_only_init else "git"
        await provision(
            container_id,
            f"cd {ws} && {git} checkout -f -q {target}",
            f"check out {target}",
        )
        _, out, _ = await provision(
            container_id, f"cd {ws} && git rev-parse HEAD", "resolve base commit"
        )
        return out.strip()

    async def _root_ok(self, container_id: str, command: str, what: str) -> tuple[int, str, str]:
        """Run as root and raise SandboxError on a non-zero exit."""
        result = await self.exec_as_root(container_id, command)
        if result[0] != 0:
            raise SandboxError(f"Failed to {what} (exit {result[0]}): {result[2].strip()}")
        return result

    async def _agent_ok(self, container_id: str, command: str, what: str) -> tuple[int, str, str]:
        """Run as agent_user and raise SandboxError on a non-zero exit."""
        result = await self.exec_as_agent(container_id, command)
        if result[0] != 0:
            raise SandboxError(f"Failed to {what} (exit {result[0]}): {result[2].strip()}")
        return result

    def get_base_sha(self, container_id: str) -> str:
        """Return the commit the container's workspace was checked out at."""
        try:
            return self._base_shas[container_id]
        except KeyError as err:
            raise SandboxError(f"No base commit recorded for container {container_id}") from err

    async def destroy(self, container_id: str) -> None:
        """Stop and remove the container. Unknown or already-removed IDs are ignored."""
        container = self._containers.pop(container_id, None)
        self._base_shas.pop(container_id, None)
        try:
            if container is None:
                container = await self._run(self.client.containers.get, container_id)
            await self._run(container.remove, force=True)
        except docker.errors.NotFound:
            return

    async def is_alive(self, container_id: str) -> bool:
        """Check if the container is still running."""
        try:
            container = await self._run(self.client.containers.get, container_id)
        except docker.errors.NotFound:
            return False
        return bool(container.status == "running")

    # --- Execution ---

    async def exec_as_root(
        self, container_id: str, command: str, timeout: int | None = None
    ) -> tuple[int, str, str]:
        """Execute a command as root inside the container.

        Returns:
            (exit_code, stdout, stderr). A timed-out command returns exit code 124 and
            a note in stderr.
        """
        return await self._exec(container_id, command, "root", timeout, None)

    async def exec_as_agent(
        self,
        container_id: str,
        command: str,
        timeout: int | None = None,
        workdir: str | None = None,
    ) -> tuple[int, str, str]:
        """Execute a command as agent_user (UID 1000).

        Args:
            container_id: Target container.
            command: Bash command line.
            timeout: Seconds before the command is killed (default:
                ``config.timeout_seconds``).
            workdir: Working directory, absolute or relative to the workspace
                (default: the workspace).

        Returns:
            (exit_code, stdout, stderr). A timed-out command returns exit code 124 and
            a note in stderr.
        """
        return await self._exec(container_id, command, AGENT_USER, timeout, workdir)

    async def _exec(
        self,
        container_id: str,
        command: str,
        user: str,
        timeout: int | None,
        workdir: str | None,
    ) -> tuple[int, str, str]:
        """Shared implementation of the exec_as_* methods."""
        container = self._container(container_id)
        limit = timeout or self.config.timeout_seconds
        init = self.config.shell_init
        if self.agent_only_init:
            if user == "root" or getattr(self, "provisioning", False):
                init = ""
            elif init:
                init = "set -e\n" + init + "\nset +e"
        argv = wrap_command(command, limit, init)
        cwd = self.resolve_path(workdir) if workdir else self.config.workspace_dir
        start = time.monotonic()
        try:
            result = await asyncio.wait_for(
                self._run(container.exec_run, argv, user=user, workdir=cwd, demux=True),
                timeout=limit + _KILL_AFTER_SECONDS + _HOST_GRACE_SECONDS,
            )
        except TimeoutError as err:
            raise SandboxError(f"Docker did not return from exec within {limit}s") from err
        except docker.errors.DockerException as err:
            raise SandboxError(f"exec failed in container {container_id}: {err}") from err
        elapsed = time.monotonic() - start

        out_bytes, err_bytes = result.output or (None, None)
        stdout = (out_bytes or b"").decode("utf-8", errors="replace")
        stderr = (err_bytes or b"").decode("utf-8", errors="replace")
        code = int(result.exit_code if result.exit_code is not None else -1)
        timed_out = code == TIMEOUT_EXIT_CODE or (code == 137 and elapsed >= limit)
        if timed_out:
            code = TIMEOUT_EXIT_CODE
            stderr = (stderr + f"\n[repopilot] Command timed out after {limit}s").lstrip("\n")
        return code, stdout, stderr

    # --- Files ---

    async def path_exists(self, container_id: str, file_path: str) -> bool:
        """Return True if the path exists in the container (file, folder or link)."""
        code, _, _ = await self.exec_as_root(
            container_id, f"test -e {shlex.quote(self.resolve_path(file_path))}"
        )
        return code == 0

    async def get_file_bytes(self, container_id: str, file_path: str) -> bytes:
        """Read a file's raw bytes from the container.

        Raises:
            SandboxFileNotFoundError: The path does not exist or is not a regular file.
        """
        container = self._container(container_id)
        path = self.resolve_path(file_path)
        try:
            stream, _ = await self._run(container.get_archive, path)
            raw = await self._run(lambda: b"".join(stream))
        except docker.errors.NotFound as err:
            raise SandboxFileNotFoundError(f"No such file: {file_path}") from err
        with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
            member = tar.next()
            if member is None or not member.isfile():
                raise SandboxFileNotFoundError(f"Not a regular file: {file_path}")
            handle = tar.extractfile(member)
            if handle is None:  # pragma: no cover - isfile() guarantees a handle
                raise SandboxFileNotFoundError(f"Not a regular file: {file_path}")
            return handle.read()

    async def get_file_content(self, container_id: str, file_path: str) -> str:
        """Read a UTF-8 text file from inside the container.

        Raises:
            SandboxFileNotFoundError: The file does not exist.
            SandboxError: The file is not valid UTF-8 (binary files are not editable).
        """
        data = await self.get_file_bytes(container_id, file_path)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as err:
            raise SandboxError(f"File is not UTF-8 text: {file_path}") from err

    def image_id(self, cid):
        return self._image_id

    async def seal(self, cid: str) -> None:
        """Only the harness can replace regular files after this operation."""
        await self._root_ok(
            cid,
            "set -e\nchown -hR root:root .\n"
            "find . -type d -exec chmod a+rx,a-w {} +\n"
            "find . -type f -exec chmod a+r,a-w {} +",
            "seal checkout",
        )
        self.sealed = True

    async def move_source(
        self, cid: str, path: str, sha256: str, destination: str | None = None
    ) -> list[str]:
        """Only inside a sealed disposable checkout. Never overwrite an existing path."""
        from repopilot.sandbox.governance import matches_protected_pattern
        from repopilot.telemetry.storage import digest

        paths = [path] if destination is None else [path, destination]
        if not getattr(self, "sealed", False):
            raise SandboxPermissionError("Checkout not sealed")
        for value in paths:
            if (
                not value
                or value.startswith("/")
                or posixpath.normpath(value) != value
                or any(part.startswith(".") for part in value.split("/"))
                or matches_protected_pattern(value)
                or "\\" in value
                or "\x00" in value
            ):
                raise SandboxPermissionError("Unsafe source path")
            arg = shlex.quote(self.resolve_path(value))
            code, _, _ = await self.exec_as_root(cid, f'test "$(realpath -m -- {arg})" = {arg}')
            if code:
                raise SandboxPermissionError("Refusing symlink")
        if digest(await self.get_file_content(cid, path)) != sha256:
            raise SandboxPermissionError("Re-read source before changing it")
        source = shlex.quote(self.resolve_path(path))
        op = f"unlink -- {source}"
        if destination is not None:
            target = shlex.quote(self.resolve_path(destination))
            op = f"test ! -e {target} && mv -T -- {source} {target}"
        await self._root_ok(cid, f"test -f {source} && {op}", "update sealed source")
        return paths

    async def _replace_source(self, cid: str, path: str, content: str) -> None:
        from repopilot.sandbox.governance import matches_protected_pattern

        if (
            not path
            or path.startswith("/")
            or posixpath.normpath(path) != path
            or any(p.startswith(".") for p in path.split("/"))
            or matches_protected_pattern(path)
            or len(content.encode()) > 2_000_000
        ):
            raise SandboxPermissionError("Unsafe source path or size")
        target = self.resolve_path(path)
        quoted = shlex.quote(target)
        # No writable parent in the sealed tree. Reject links, including dangling ones.
        code, out, _ = await self.exec_as_root(
            cid,
            f'test "$(realpath -m -- {quoted})" = {quoted} && '
            f'if test -e {quoted}; then test -f {quoted} && test "$(stat -c %h -- {quoted})" = 1 '
            f"&& stat -c %a -- {quoted}; else echo 444; fi",
        )
        if code:
            raise SandboxPermissionError("Invalid target, symlink or hard link")
        data = single_file_tar(path, content.encode(), mode=int(out.strip(), 8) & 0o555)
        if not await self._run(self._container(cid).put_archive, self.config.workspace_dir, data):
            raise SandboxError("Writing approved source failed")
        if await self.get_file_bytes(cid, path) != content.encode():
            raise SandboxError("Source write integrity failure")

    async def write_file_content(self, container_id: str, file_path: str, content: str) -> None:
        """Write a UTF-8 file inside the container as agent_user.

        Parent folders are created as needed (as agent_user). The final write is a
        ``cp`` run by agent_user, so OS permissions apply: a root-owned read-only file
        or folder cannot be written.

        Raises:
            SandboxPermissionError: The OS denied the write.
            SandboxError: Any other failure.
        """
        container = self._container(container_id)
        if getattr(self, "sealed", False):
            await self._replace_source(container_id, file_path, content)
            return
        target = self.resolve_path(file_path)
        stage_name = f".repopilot_stage_{uuid.uuid4().hex}"
        stage = posixpath.join("/tmp", stage_name)
        # cp gives a *new* file the source's mode, so stage with the normal 0644.
        data = single_file_tar(stage_name, content.encode("utf-8"), uid=AGENT_UID, mode=0o644)
        ok = await self._run(container.put_archive, "/tmp", data)
        if not ok:
            raise SandboxError(f"Staging write for {file_path} failed")
        parent = shlex.quote(posixpath.dirname(target) or "/")
        script = (
            f"mkdir -p -- {parent} && cp -- {shlex.quote(stage)} {shlex.quote(target)}; "
            f"rc=$?; rm -f -- {shlex.quote(stage)}; exit $rc"
        )
        code, _, stderr = await self.exec_as_agent(container_id, script)
        if code == 0:
            return
        if "Permission denied" in stderr or "Read-only file system" in stderr:
            raise SandboxPermissionError(f"Permission denied writing {file_path}")
        raise SandboxError(f"Writing {file_path} failed (exit {code}): {stderr.strip()}")
