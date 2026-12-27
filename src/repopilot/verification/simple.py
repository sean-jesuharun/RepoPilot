"""Local verification using matching test identities and failure reasons."""

from repopilot.verification.common.checks import CheckResult, coverage_changed, stage_problem

from .engine import Verifier


def compare(base: CheckResult, current: CheckResult) -> str:
    if (problem := stage_problem(base, current, compare)) is not None:
        return problem
    if coverage_changed(base, current):
        return "inconclusive"
    # Only comparable, identified test runs can establish a local pass.
    for run in (base, current):
        if (
            not run.executed
            or run.errors
            or run.xpassed_ids
            or len(set(run.executed_ids)) != run.executed
            or len(set(run.skipped_ids)) != run.skipped
            or not set(dict(run.failures)).issubset(run.executed_ids)
        ):
            return "inconclusive"
    if set(current.failures) - set(base.failures):
        return "regression"
    return "known" if current.failures else "passed"


def acceptance(base, current, config):
    """A local pass says only that the selected checks did not get worse."""
    verdict = compare(base, current)
    required = set(config.required_tests).union(config.case_tests.values())
    missing = required.difference(current.executed_ids)
    failed = required.intersection(dict(current.failures))
    changed = set(current.failures) - set(base.failures)
    remaining = set(current.failures) & set(base.failures)
    if verdict in ("known", "passed"):
        if failed:
            verdict = "regression"
        elif missing:
            verdict = "inconclusive"
    return verdict, dict(
        status=verdict,
        required=sorted(required),
        missing=sorted(missing),
        required_failed=sorted(failed),
        new_failures=sorted(name for name, _ in changed),
        existing_failures=sorted(name for name, _ in remaining),
    )


class SimpleVerifier(Verifier):
    compare = staticmethod(compare)

    def __init__(self):
        self.failed = set()

    def accept(self, loop, current):
        return acceptance(loop.base_check, current, loop.config)

    def duplicate_reason(self, loop):
        if loop.candidate and loop.example and (loop.candidate, loop.example.key) in self.failed:
            loop.check_status = "inconclusive"
            return "verification_duplicate: unchanged patch and example"
        return None

    def remember_failure(self, loop):
        if loop.candidate and loop.example:
            self.failed.add((loop.candidate, loop.example.key))

    async def inspect(self, loop, fresh, observation, context, log):
        observation.extra.update(
            comparison=observation.comparison, example_exit=observation.example_exit
        )
        if not observation.symptom and observation.example_exit in (124, 126, 127):
            loop.check_status = "timeout" if observation.example_exit == 124 else "inconclusive"
