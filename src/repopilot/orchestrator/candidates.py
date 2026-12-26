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


async def verify_clean(loop, context):
    candidate = loop.candidate
    if not candidate or not loop.example:
        loop.check_status = "empty"
        return False, "No intentional patch or confirmed example.", "empty"
    fresh = loop._replica()
    fresh.pending = candidate
    try:
        await fresh._run_init_stage()

        async def audit():
            if await freeze(fresh, candidate.paths, fresh.preexisting) != candidate:
                raise IntegrityError("Clean patch differs from checkpoint")

        await audit()
        simple = loop.config.simple_verification
        symptom, example_exit, output = await loop.example.run(fresh, base=False)
        from repopilot.tools.hooks import PostEditHookRunner

        hooks = PostEditHookRunner(
            fresh.sandbox,
            fresh.container_id,
            loop.tracer,
            fresh.outcome.lint_command,
            fresh.outcome.test_command,
        )
        pending = []
        lint_missing = False
        lint_results = {}
        syntax_errors = []
        for path in candidate.paths:
            if path.endswith(".py") and await fresh.sandbox.path_exists(fresh.container_id, path):
                result = await hooks.run_syntax_check(path)
                if not result.passed:
                    pending.append(result.output)
                    syntax_errors.append(path)
                elif loop.config.require_lint:
                    lint = await hooks.run_lint_check(path)
                    if not lint.skipped:
                        lint_results[path] = lint.passed
                    if lint.skipped or not lint.passed:
                        pending.append(lint.output)
                        lint_missing |= lint.skipped
        run = await fresh._run_suite()
        tests, _ = loop._suite_ok(run)
        suite_verdict = loop.check_status
        if not simple:
            from repopilot.orchestrator.obligations import assess

            evidence = await assess(loop, fresh, symptom, loop.last_check)
            loop.tracer.record_event(
                "case_evidence",
                state=loop.fsm.current_state,
                data={**evidence, "case": loop.example.key, "candidate": candidate.key},
            )
            if tests and symptom and not evidence["complete"]:
                tests = False
                loop.check_status = "inconclusive"
                output += f"\nMissing independent evidence: {evidence}"
        await audit()
        passed = tests and symptom and not pending
        if pending:
            loop.check_status = "regression"
            output += "\n" + "\n".join(pending)
        if simple and not symptom and example_exit in (124, 126, 127):
            loop.check_status = "timeout" if example_exit == 124 else "inconclusive"
        elif lint_missing:
            loop.check_status = "inconclusive"
        elif not symptom and tests:
            loop.check_status = "symptom_failed"
        review = getattr(loop, "review", None)
        if review:
            from .review.proofs import assertions

            snippets = {}
            if (
                context == "patch_complete"
                and review.mode in ("assist", "shadow")
                and not passed
                and not pending
                and symptom
                and loop.last_check.failures
            ):
                snippets = await assertions(fresh, loop.last_check.failures, run.output)
                await audit()
            snap = review.capture(
                loop,
                passed=passed,
                symptom=symptom,
                evidence=evidence,
                syntax=syntax_errors,
                lint={**lint_results, **({"missing": False} if lint_missing else {})},
                suite=suite_verdict,
                snippets=snippets,
            )
        loop.checkpoints.assess(
            candidate,
            loop.check_status,
            symptom,
            passed,
            loop.last_check.executed if tests else 0,
        )
        loop.tracer.record_event(
            "verification",
            state=loop.fsm.current_state,
            data={
                "context": context,
                "candidate": candidate.key,
                "passed": passed,
                "reproduction": "passed" if symptom else "failed",
                "tests": suite_verdict,
                "verdict": loop.check_status,
                "syntax_errors": syntax_errors,
                "case": loop.example.key,
                "plan": candidate.plan,
                "base": loop.outcome.base_sha,
                "lint": lint_results,
                "lint_missing": lint_missing,
                "test_exit_code": run.exit_code,
                **(
                    {"comparison": loop.test_comparison, "example_exit": example_exit}
                    if simple
                    else {}
                ),
            },
        )
        feedback = (
            f"Frozen example: {symptom}. Suite: {loop.check_status}.\n"
            + output
            + "\n"
            + loop.compactor.compact(run.output, 1800)
        )
    finally:
        released = await fresh._cleanup()
    if released is False:
        raise SandboxError("Unable to release verification replica")
    if review:
        decision = await review.resolve(loop, snap, context)
        if review.mode != "shadow" and context == "patch_complete":
            loop.check_status = decision.verdict
            if decision.action == "complete" and not passed:
                passed = True
                loop.checkpoints.assess(
                    candidate, decision.verdict, symptom, True, loop.last_check.executed
                )
                feedback = "Verified with an independent clean confirmation."
            elif decision.action != "complete":
                passed = False
                if decision.action == "review_required":
                    feedback = "Maintainer review required. All original failures remain open."
    return passed, feedback, feedback


async def recover_verification(loop, reason):
    """Recheck the unedited base once, without mutating the working sandbox."""
    from dataclasses import replace

    from repopilot.orchestrator.verification import classify, compare

    if loop.recoveries:
        loop.check_status = "setup"
        return False, "Environment recovery exhausted", "setup"
    loop.recoveries += 1
    loop.tracer.record_event(
        "recovery",
        state=loop.fsm.current_state,
        data={
            "reason": reason,
            "candidate": loop.candidate.key,
            "previous_plan": loop.plan.fingerprint,
        },
    )
    base = loop._replica()
    try:
        await base._run_init_stage()
        if base.outcome.base_sha != loop.outcome.base_sha:
            raise RuntimeDrift("Recovery checkout changed")
        run = await base._run_suite()
        check = classify(
            run.exit_code,
            run.output,
            stages=getattr(run, "stages", ()),
            scope=base.plan.command,
            plan=base.plan.fingerprint,
            revision=base.outcome.base_sha,
            duration_ms=run.duration_ms,
        )
        changed = loop.plan.fingerprint != base.plan.fingerprint
        loop.tracer.record_event(
            "recovery_base", data={"changed": changed, "check": check.model_dump()}
        )
        if check.status not in ("passed", "failures") or check.errors or not check.executed:
            loop.check_status = "setup"
            return False, "Unable to restore base checks", "setup"
        if not changed:
            if (
                compare(loop.base_check, check, simple=loop.config.simple_verification)
                not in ("passed", "known")
                or check.failures != loop.base_check.failures
            ):
                loop.check_status = "inconclusive"
                return False, "Baseline is unstable", "inconclusive"
            if reason == "setup":
                loop.check_status = "regression"
                return False, "Runner failed only on the candidate", "candidate setup regression"
        case = replace(loop.example, plan=base.plan.fingerprint)
        if not (await case.run(base, base=True))[0]:
            loop.check_status = "inconclusive"
            return False, "Base no longer reproduces", "inconclusive"
        if changed:
            # Never resume editing with observations from an obsolete working runtime.
            loop.checkpoints = Checkpoints()
            loop.runtime_replaced = True
            loop.candidate = replace(loop.candidate, plan=base.plan.fingerprint)
            loop.plan = base.plan
            loop.example = case
            loop.tracer.record_event("execution_plan", data=base.plan.model_dump())
            loop.tracer.record_event(
                "example",
                data={
                    "id": case.key,
                    "confirmed": True,
                    "plan": case.plan,
                    "revision": base.outcome.base_sha,
                },
            )
        loop.base_check = check
        loop.tracer.record_event("base_check", data=check.model_dump())
    finally:
        released = await base._cleanup()
    if released is False:
        raise SandboxError("Unable to release recovery replica")
    return await verify_clean(loop, "retry_clean")
