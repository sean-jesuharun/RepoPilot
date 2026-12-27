"""Contextual evidence requirements and additional failure checks."""

import re

from repopilot.verification.common.checks import CheckResult, coverage_changed, stage_problem


def compare(base: CheckResult, current: CheckResult) -> str:
    if (problem := stage_problem(base, current, compare)) is not None:
        return problem
    if (base.scope, base.plan) == (current.scope, current.plan) and base.status == "failures":
        previous = dict(base.failures)
        if any(name in previous and previous[name] != reason for name, reason in current.failures):
            return "regression"
    if coverage_changed(base, current):
        return "inconclusive"
    # A legitimate edit may move the same failing operation down a few lines.
    # Keep original coordinates for diagnostics and compare project files.
    previous_frames = tuple(f.rsplit(":", 1)[0] for f in base.frames)
    new_frames = tuple(f.rsplit(":", 1)[0] for f in current.frames)
    if current.failures and set(current.frame_functions) - set(base.frame_functions):
        return "regression"
    if (
        current.failures
        and current.failures == base.failures
        and current.frame_functions != base.frame_functions
    ):
        return "inconclusive"
    if current.failures and previous_frames != new_frames:
        if set(new_frames) - set(previous_frames):
            return "regression"
        if current.failures == base.failures:
            return "inconclusive"
    if set(current.failures) - set(base.failures):
        return "regression"
    if current.errors or not current.executed:
        return "inconclusive"
    return "known" if current.failures else "passed"


def acceptance(base, current, config, revision, issue):
    """Require positive, scoped evidence. Only the operator can waive unrelated failures."""
    verdict = compare(base, current)
    required = set(config.required_tests)
    required.update(config.case_tests.values())
    required.update(name for name in base.executed_ids if name in issue)
    # A fully qualified pytest node named in the issue is an obligation even when
    # the configured scope accidentally omitted it from both executions.
    required.update(re.findall(r"(?<![\w./])([\w./-]+\.py(?:::\w+)+(?:\[[^\]\n]+\])?)", issue))
    failed = dict(current.failures)
    missing = required.difference(set(current.executed_ids) - set(current.xpassed_ids))
    affected = required.intersection(failed)
    waived = {}
    for name, reason in current.failures:
        exception = config.unrelated_failures.get(name)
        if (
            exception
            and exception.base == revision
            and exception.signature == reason
            and name not in required
            and name not in issue
            and (name, reason) in base.failures
            and name in current.executed_ids
        ):
            waived[name] = exception.justification
    unresolved = sorted(set(failed) - waived.keys())
    if verdict in {"known", "passed"}:
        if affected:
            verdict = "regression"
        elif missing or unresolved:
            verdict = "inconclusive"
    return verdict, dict(
        required=sorted(required),
        missing=sorted(missing),
        unresolved=unresolved,
        waived=waived,
        status=verdict,
    )
