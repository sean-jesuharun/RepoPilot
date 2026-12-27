"""Choose a container-local Python and preserve the configured test scope."""

import json
import re
import shlex
import time
import tomllib
from pathlib import PurePosixPath

from packaging.specifiers import SpecifierSet
from pydantic import BaseModel, ConfigDict, Field

from repopilot.exceptions import SandboxError
from repopilot.telemetry.storage import digest


class ExecutionPlan(BaseModel):
    model_config = ConfigDict(frozen=True)
    base: str
    image: str
    cwd: str
    python: str
    version: str
    command: str
    source: str
    activation: str = Field(exclude=True)
    fingerprint: str
    timeout: int
    provenance: tuple[str, ...] = ()
    image_id: str = ""
    identity: tuple[str | int, ...] = ()
    runner_version: str = ""


def pytest_args(command):
    if re.search(r"[;&|<>$\x60\n]", command):
        return None
    try:
        args = shlex.split(command)
    except ValueError:
        return None
    if args[:1] == ["pytest"]:
        return args[1:]
    if args[:3] == ["python", "-m", "pytest"]:
        return args[3:]
    return None


def targeted(command: str, paths: list[str]) -> str:
    if command.strip() in {"pytest", "python -m pytest"} and paths:
        return command + " " + shlex.join(sorted(set(paths)))
    args = pytest_args(command)
    if args:
        # Keep option values separate from selectors even when the strings match.
        # Unknown options and shell expansions are opaque.
        seen = set()
        unique = []
        expects_value = False
        for arg in args:
            if expects_value:
                if arg.startswith("-") or any(c in arg for c in "*?[]~#{}"):
                    return command
                expects_value = False
            elif arg in {"-k", "-m", "-p", "-o", "-r", "--ignore", "--tb", "--maxfail"}:
                expects_value = True
            elif arg.startswith("-"):
                if arg not in {
                    "-q",
                    "-v",
                    "-vv",
                    "-s",
                    "-x",
                    "--disable-warnings",
                    "--quiet",
                    "--verbose",
                }:
                    return command
            elif re.fullmatch(r"[\w./:\-]+", arg):
                if arg in seen:
                    continue
                seen.add(arg)
            else:
                return command
            unique.append(arg)
        if not expects_value and unique != args:
            return shlex.join(
                (["pytest"] if command.strip().startswith("pytest") else ["python", "-m", "pytest"])
                + unique
            )
    return command


async def resolve(sandbox, cid, base, command, emit, *, files=None, setup=()):
    cfg = sandbox.config
    pinned = any(
        not line.strip().startswith("export ")
        or bool(re.match(r"export\s+(?:PATH|CONDA_PREFIX|VIRTUAL_ENV)=", line.strip()))
        for line in cfg.shell_init.splitlines()
        if line.strip()
    )
    try:
        spec = (
            tomllib.loads((files or {}).get("pyproject.toml") or "")
            .get("project", {})
            .get("requires-python", "")
        )
        constraint = SpecifierSet(spec)
    except (ValueError, TypeError, AttributeError) as exc:
        raise SandboxError("setup_blocked: invalid Python project metadata") from exc
    args = pytest_args(command)
    command = targeted(command, [])
    if args is not None and command.strip().startswith("pytest"):
        command = "python -m " + command.strip()
    deadline = time.monotonic() + 60
    candidates = [("configured" if pinned else "default", "python")]
    if not pinned:
        _, raw, _ = await sandbox.exec_as_agent(
            cid,
            'for p in "$PWD/.venv/bin/python" "$PWD/venv/bin/python" /opt/*/envs/*/bin/python; '
            'do if test -x "$p"; then printf "%s\\n" "$p"; fi; done',
            timeout=5,
        )
        candidates = [
            ("installed", p) for p in dict.fromkeys(raw.splitlines()) if p.startswith("/")
        ][:3] + candidates
    image_id = sandbox.image_id(cid) if hasattr(sandbox, "image_id") else cfg.docker_image
    probe = """import json,sys,os,importlib.util
root=os.path.realpath(os.getcwd())
modules=[]
for d in (root,os.path.join(root,'src')):
    if not os.path.isdir(d):
        continue
    for name in sorted(os.listdir(d)):
        if not name.isidentifier() or name in ('tests','test','docs','build','src'):
            continue
        if not os.path.isdir(os.path.join(d,name)):
            continue
        try:
            spec=importlib.util.find_spec(name)
            locations=getattr(spec,'submodule_search_locations',[]) or []
            origins=[spec.origin] if spec and spec.origin else list(locations)
            if not spec or (not spec.origin and not any(
                    f.endswith('.py') for f in os.listdir(os.path.join(d,name)))):
                continue
            if any(os.path.realpath(origin).startswith(root+'/') for origin in origins):
                modules.append(name)
        except (ImportError,ValueError,AttributeError):
            pass
print(json.dumps([sys.executable,sys.version.split()[0],os.getcwd(),modules,
    os.path.realpath(sys.executable),sys.prefix,os.getuid()]))"""
    usable = []
    timed_out = False
    for source, path in candidates:
        left = int(deadline - time.monotonic())
        if left <= 0:
            raise SandboxError("setup_blocked: probe deadline")
        prefix = (
            ""
            if path == "python"
            else "export PATH=" + shlex.quote(str(PurePosixPath(path).parent)) + ':"$PATH"'
        )
        probe_cmd = (prefix + "\n" if prefix else "") + f"python -c {shlex.quote(probe)}"
        code, out, err = await sandbox.exec_as_agent(cid, probe_cmd, timeout=min(10, left))
        try:
            executable, version, cwd, *details = json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            code = 1
        if code:
            emit("runtime_probe", data={"path": path, "error": err[-400:]})
            continue
        if version not in constraint:
            emit(
                "runtime_probe",
                data={"path": path, "error": "incompatible Python", "version": version},
            )
            continue
        runner_version = ""
        if args is not None:
            code, out, err = await sandbox.exec_as_agent(
                cid,
                prefix + "\npython -m pytest --version",
                timeout=min(10, max(1, int(deadline - time.monotonic()))),
            )
            if code:
                emit("runtime_probe", data={"path": path, "error": err[-400:]})
                continue
            runner_version = out.strip().splitlines()[-1] if out.strip() else ""
        if path != "python" and executable != path:
            continue
        activation = "\n".join(
            filter(None, [cfg.shell_init, prefix, "export COLUMNS=4096 PYTHONDONTWRITEBYTECODE=1"])
        )
        if command.startswith(("pytest ", "python -m pytest ")) or command in (
            "pytest",
            "python -m pytest",
        ):
            activation += (
                '\nexport PYTEST_ADDOPTS="${PYTEST_ADDOPTS:-} -vv --color=no '
                '-o cache_dir=/tmp/repopilot-pytest-cache"'
            )
        if args is not None and len(candidates) > 1:
            remaining = int(deadline - time.monotonic())
            if remaining <= 0:
                raise SandboxError("setup_blocked: probe deadline")
            status, stdout, diagnostic = await sandbox.exec_as_agent(
                cid,
                activation.removeprefix(cfg.shell_init) + "\n" + command + " --collect-only -q",
                timeout=min(30, remaining),
            )
            if status:
                timed_out |= status == 124
                emit(
                    "runtime_probe",
                    data={
                        "path": path,
                        "error": "collection failed",
                        "exit": status,
                        "diagnostic": (stdout + diagnostic)[-800:],
                    },
                )
                continue
        identity = tuple(details[1:]) if len(details) > 1 else (executable,)
        if any(p.identity == identity for p in usable):
            continue
        plan = ExecutionPlan(
            identity=identity,
            runner_version=runner_version,
            base=base,
            image=cfg.docker_image,
            image_id=image_id,
            provenance=tuple(details[0]) if details else (),
            cwd=cwd,
            python=executable,
            version=version,
            command=command,
            source=source,
            activation=activation,
            timeout=cfg.timeout_seconds,
            fingerprint=digest(
                repr(
                    (
                        base,
                        image_id,
                        cwd,
                        executable,
                        version,
                        activation,
                        command,
                        details,
                        tuple(setup),
                        runner_version,
                        cfg.timeout_seconds,
                        str(constraint),
                    )
                )
            ),
        )
        usable.append(plan)
        emit("runtime_probe", data=plan.model_dump())
        if pinned:
            break
    if not usable and timed_out:
        raise SandboxError("setup_blocked: runner collection timed out")
    if not usable:
        raise SandboxError("setup_blocked: no interpreter with the required runner")

    def score(p):
        return bool(p.provenance), p.python.startswith(p.cwd + "/"), p.source == "installed"

    best = max(usable, key=score)
    if sum(score(p) == score(best) for p in usable) > 1:
        raise SandboxError("setup_blocked: ambiguous installed environments, set shell_init")
    return best
