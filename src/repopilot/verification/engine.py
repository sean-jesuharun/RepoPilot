"""The v2 verification lifecycle. Only the factory chooses a policy."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal

from repopilot.exceptions import RunStopped, SandboxError
from repopilot.models import AgentState

from .common import candidates
from .common.checks import CheckResult, classify


@dataclass(frozen=True)
class Result:
    action: Literal["complete", "retry", "repair", "stop"]
    feedback: str
    raw: str
    reason: str = ""


@dataclass
class Observation:
    """Values from one clean execution, never reused for another candidate."""

    tests: bool
    suite: str
    symptom: bool
    example_exit: int
    output: str
    syntax: list[str]
    lint: dict[str, bool]
    lint_missing: bool
    pending: list[str]
    comparison: dict
    extra: dict = field(default_factory=dict)

    @property
    def passed(self):
        return self.tests and self.symptom and not self.pending


class Verifier(ABC):
    """One instance per run. Hooks run before audit and after replica release."""

    repair = None
    review_reason: str | None = None

    @staticmethod
    @abstractmethod
    def compare(base: CheckResult, current: CheckResult) -> str: ...

    @abstractmethod
    def accept(self, loop, current: CheckResult) -> tuple[str, dict]: ...

    async def initialize(self, loop):
        """Prepare optional policy state after INIT."""
        return None

    def export(self, loop):
        """Validate any additional evidence before exporting a patch."""
        return None

    def repair_instruction(self):
        return ""

    def validate_calls(self, calls):
        """Enforce any pending evidence-repair restrictions."""
        return None

    def duplicate_reason(self, loop):
        return None

    def remember_failure(self, loop):
        """Record a failed submission before sending it for correction."""
        return None

    @abstractmethod
    async def inspect(self, loop, fresh, observation, context, log):
        """Gather additional evidence while the clean replica is available."""

    async def finish(self, loop, observation, record, context, feedback):
        return observation.passed, feedback

    async def run(self, loop) -> Result:
        reason = self.duplicate_reason(loop)
        if reason:
            raise RunStopped(reason)
        passed, feedback, raw = await self.check(loop, "patch_complete")
        if passed:
            return Result("complete", feedback, raw)
        if self.repair:
            return Result("repair", feedback, raw)
        if self.review_reason:
            return Result(
                "stop", feedback, raw, "verification_review_required: " + self.review_reason
            )
        if loop.runtime_replaced or loop.check_status in (
            "setup",
            "timeout",
            "inconclusive",
            "unsupported_runner",
        ):
            return Result("stop", feedback, raw, "verification_" + loop.check_status)
        self.remember_failure(loop)
        return Result("retry", feedback, raw)

    async def check(self, loop, context):
        try:
            try:
                result = await verify_clean(loop, context)
            except candidates.RuntimeDrift:
                loop.check_status = "runtime_drift"
            if loop.check_status in ("setup", "timeout", "runtime_drift"):
                result = await recover_verification(loop, loop.check_status)
            loop.feedback = result[1]
            return result
        except candidates.IntegrityError:
            loop.check_status = "integrity_failure"
            loop.candidate = None
            loop.tracer.checkpoint("")
            raise
        except (SandboxError, RunStopped):
            loop.check_status = "infrastructure_failure"
            raise

    def suite(self, loop, run):
        current = classify(
            run.exit_code,
            run.output,
            stages=run.stages,
            scope=loop.plan.command,
            plan=loop.plan.fingerprint,
            revision=loop.revision,
            duration_ms=run.duration_ms,
        )
        loop.last_check = current
        loop.check_status, details = self.accept(loop, current)
        loop.tracer.record_event(
            "acceptance",
            state=AgentState.VERIFY,
            data={**details, "case": loop.example.key, "candidate": loop.candidate.key},
        )
        loop.tracer.record_event(
            "check",
            state=AgentState.VERIFY,
            data={
                "status": loop.check_status,
                "result": current.model_dump(mode="json"),
                "plan": loop.plan.fingerprint,
            },
        )
        return loop.check_status in ("passed", "known"), details


def build_verifier(config) -> Verifier:
    if config.verification.mode == "simple":
        from .simple import SimpleVerifier

        return SimpleVerifier()
    if config.verification.mode == "contextual":
        from .contextual.verifier import ContextualVerifier

        return ContextualVerifier()
    raise ValueError("Unknown verification mode")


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
            if await candidates.freeze(fresh, candidate.paths, fresh.preexisting) != candidate:
                raise candidates.IntegrityError("Clean patch differs from checkpoint")

        await audit()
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
        tests, comparison = loop.verifier.suite(loop, run)
        suite_verdict = loop.check_status
        if pending:
            loop.check_status = "regression"
            output += "\n" + "\n".join(pending)
        if lint_missing:
            loop.check_status = "inconclusive"
        elif not symptom and tests:
            loop.check_status = "symptom_failed"
        observation = Observation(
            tests=tests,
            suite=suite_verdict,
            symptom=symptom,
            example_exit=example_exit,
            output=output,
            syntax=syntax_errors,
            lint=lint_results,
            lint_missing=lint_missing,
            pending=pending,
            comparison=comparison,
        )
        record = await loop.verifier.inspect(loop, fresh, observation, context, run.output)
        await audit()
        passed = observation.passed
        loop.checkpoints.assess(
            candidate,
            loop.check_status,
            symptom,
            passed,
            loop.last_check.executed if observation.tests else 0,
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
                **observation.extra,
            },
        )
        feedback = (
            f"Frozen example: {symptom}. Suite: {loop.check_status}.\n"
            + observation.output
            + "\n"
            + loop.compactor.compact(run.output, 1800)
        )
    finally:
        released = await fresh._cleanup()
    if released is False:
        raise SandboxError("Unable to release verification replica")
    passed, feedback = await loop.verifier.finish(loop, observation, record, context, feedback)
    return passed, feedback, feedback


async def recover_verification(loop, reason):
    """Recheck the unedited base once, without mutating the working sandbox."""
    from dataclasses import replace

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
            raise candidates.RuntimeDrift("Recovery checkout changed")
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
                loop.verifier.compare(loop.base_check, check) not in ("passed", "known")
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
            loop.checkpoints = candidates.Checkpoints()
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
