"""Freeze intentional changes and audit the same artifact after clean application."""

import shlex
from dataclasses import dataclass

from repopilot.exceptions import SandboxError
from repopilot.telemetry.storage import digest, safe


@dataclass(frozen=True)
class Candidate:
    patch: str
    paths: tuple[str, ...]
    plan: str

    @property
    def key(self):
        return digest(self.patch)


class IntegrityError(SandboxError):
    """The artifact failed an integrity check and must not be exported."""


class RuntimeDrift(SandboxError):
    """The replica no longer matches the selected plan."""


class Checkpoints:
    """Keep the latest few edits plus the best independently assessed artifact."""

    def __init__(self):
        from collections import deque

        self.recent = deque(maxlen=3)
        self.best = None
        self.best_score = None
        self.verdict = "unknown"

    def remember(self, candidate):
        if candidate:
            self.recent.append(candidate)

    def assess(self, candidate, verdict, symptom, passed, coverage):
        rank = (
            passed,
            verdict not in ("regression", "integrity_failure"),
            symptom,
            coverage,
            -len(candidate.patch),
        )
        if self.best_score is None or rank > self.best_score:
            self.best_score = rank
            self.best = candidate
            self.verdict = verdict


async def contents(box, cid, paths):
    """Hash file contents and link targets in batches without following symlinks."""
    import json

    program = """import hashlib,os,sys,json,stat
result={}
for path in sys.argv[1:]:
    mode=os.lstat(path).st_mode
    h=hashlib.sha256(str((stat.S_IFMT(mode),mode & 0o111)).encode())
    if stat.S_ISLNK(mode):
        h.update(os.fsencode(os.readlink(path)))
    elif stat.S_ISREG(mode):
        with open(path,'rb') as f:
            for chunk in iter(lambda:f.read(65536),b''):
                h.update(chunk)
    else:
        raise ValueError('unsupported preexisting path')
    result[path]=h.hexdigest()
print(json.dumps(result))"""
    names = sorted(paths)
    hashes = {}
    for i in range(0, len(names), 24):
        args = shlex.join(["python", "-I", "-S", "-c", program, *names[i : i + 24]])
        code, out, _ = await box.exec_as_agent(cid, args)
        if code:
            raise IntegrityError("Cannot verify preexisting files")
        try:
            hashes.update(json.loads(out.strip().splitlines()[-1]))
        except (ValueError, TypeError, IndexError) as exc:
            raise IntegrityError("Invalid preexisting manifest") from exc
    if set(hashes) != set(paths):
        raise IntegrityError("Incomplete preexisting manifest")
    return hashes


async def freeze(loop, allowed, preexisting):
    box, cid = loop.sandbox, loop.container_id
    changed = set(await loop.governance.list_changed_files(box, cid, loop.outcome.base_sha))
    if (
        hasattr(loop, "preexisting_hashes")
        and await contents(box, cid, preexisting) != loop.preexisting_hashes
    ):
        raise IntegrityError("Preexisting file changed")
    paths = changed - preexisting
    unexpected = paths - set(allowed)
    unexpected.update(p for p in paths if loop.governance.is_path_protected(p))
    if unexpected or not preexisting.issubset(changed):
        loop.tracer.record_event(
            "governance_audit", data={"tampered": sorted(unexpected), "enforced": True}
        )
        raise IntegrityError("Candidate integrity violation")
    if not paths:
        return None
    # An alternate index and object store keep checkout metadata read-only.
    cmd = (
        """set -e
tmp=$(mktemp -d)
export GIT_INDEX_FILE="$tmp/index"
export GIT_ALTERNATE_OBJECT_DIRECTORIES="$(git rev-parse --absolute-git-dir)/objects"
export GIT_OBJECT_DIRECTORY="$tmp/objects"
mkdir "$tmp/objects"
git read-tree HEAD
git --literal-pathspecs add -f -- """
        + shlex.join(sorted(paths))
        + """
git diff --no-ext-diff --no-textconv --cached --binary HEAD --
"""
    )
    code, patch, err = await box.exec_as_agent(cid, cmd)
    if (
        code
        or not patch.startswith("diff --git ")
        or "\ufffd" in patch
        or len(patch.encode()) > 2_000_000
    ):
        raise SandboxError("Cannot freeze candidate: " + err[-300:])
    if safe(patch, secrets=vars(loop.tracer).get("secrets", ())) != patch or "[redacted]" in patch:
        raise IntegrityError("Possible secret in patch. Export refused.")
    return Candidate(patch, tuple(sorted(paths)), loop.plan.fingerprint)


async def apply(loop, candidate):
    if loop.plan.fingerprint != candidate.plan:
        raise RuntimeDrift("Runtime drift during clean verification")
    path = "/tmp/repopilot-candidate.diff"
    await loop.sandbox.write_file_content(loop.container_id, path, candidate.patch)
    if (await loop.sandbox.get_file_bytes(loop.container_id, path)) != candidate.patch.encode():
        raise IntegrityError("Candidate transfer failed")
    code, _, err = await loop.sandbox.exec_as_agent(
        loop.container_id, "git apply --whitespace=nowarn " + path
    )
    if code:
        raise IntegrityError("Clean apply failed: " + err[-400:])
