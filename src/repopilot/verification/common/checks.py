"""Conservative verdicts for a fixed test scope and runtime."""

import re
from collections import Counter

from pydantic import BaseModel, ConfigDict

from repopilot.verification.common.stages import commands, reconcile

_DETAIL = re.compile(r"(?m)^[ \t]*(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)(?:[ \t]+(.*))?$")
_UNIT_ROW = re.compile(
    r"(?m)^[ \t]*(\S[^\n]*?) \.\.\. (ok|skipped|FAIL|ERROR|unexpected success|expected failure)\b"
)


def _details_match(details, items, expected):
    """Short reports can aggregate skips by location, but cannot contradict the body."""
    for phase in ("PASSED", "SKIPPED", "XFAIL", "XPASS"):
        rows = [row for name, row in details if name == phase]
        if not rows:
            continue
        aggregated = 0
        names = []
        for row in rows:
            count = re.fullmatch(r"\[(\d{1,9})\] .+", row)
            if phase == "SKIPPED" and count:
                aggregated += int(count[1])
            else:
                names.append(row.partition(" - ")[0] if phase != "PASSED" else row)
        if (
            not all(names)
            or len(names) != len(set(names))
            or len(names) + aggregated != expected[phase]
            or (items and not set(names).issubset({n for n, status in items if status == phase}))
        ):
            return False
    return True


class CheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    status: str
    exit_code: int
    executed: int = 0
    failures: tuple[tuple[str, str], ...] = ()
    skipped: int = 0
    excerpt: str = ""
    executed_ids: tuple[str, ...] = ()
    collected: int | None = None
    skipped_ids: tuple[str, ...] = ()
    deselected: int = 0
    frames: tuple[str, ...] = ()
    frame_functions: tuple[str, ...] = ()
    scope: str = ""
    plan: str = ""
    revision: str = ""
    duration_ms: float = 0
    errors: int = 0
    xpassed_ids: tuple[str, ...] = ()
    stages: tuple["CheckResult", ...] = ()
    runner: str = ""


def classify(
    code: int, output: str, *, scope="", plan="", revision="", duration_ms=0, stages=()
) -> CheckResult:
    """Only accept a single reconciled runner summary. Errors are not test bodies."""
    parts = commands(scope)
    if len(parts) != 1 or stages:
        return reconcile(parts, stages, code, scope, plan, revision, duration_ms)
    items = re.findall(
        r"(?m)^[ \t]*(?!(?:PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS) )(\S[^\n]*?::[^\n]+?)[ \t]+"
        r"(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b",
        output,
    )
    ids = tuple(sorted(name for name, status in items if status in {"PASSED", "FAILED", "XPASS"}))
    skipped_ids = tuple(sorted(name for name, status in items if status in {"SKIPPED", "XFAIL"}))
    collection = re.findall(r"collected (\d{1,9}) items?", output)
    collected = int(collection[0]) if collection else None
    frames = tuple(
        re.findall(r"(?m)^([^\s]+\.py:\d+): (?:in |[\w.]+(?:Error|Exception)\b)", output)
    )
    skips = deselected = errors = 0
    runner = ""

    def result(status, count=0, failures=()):
        return CheckResult(
            status=status,
            runner=runner,
            exit_code=code,
            executed=count,
            failures=tuple(failures),
            skipped=skips,
            executed_ids=ids,
            skipped_ids=skipped_ids,
            xpassed_ids=tuple(name for name, status in items if status == "XPASS"),
            collected=collected,
            deselected=deselected,
            errors=errors,
            frames=frames,
            frame_functions=tuple(re.findall(r"(?m)^\S+\.py:\d+: in ([\w.<>]+)", output)),
            scope=scope,
            plan=plan,
            revision=revision,
            duration_ms=duration_ms,
            excerpt=output[-800:] if status not in ("passed", "failures") else "",
        )

    if code == 124:
        return result("timeout")
    if code in (126, 127) or "No module named pytest" in output:
        return result("setup")
    if code not in (0, 1) or re.search(r"INTERNALERROR>|ERROR collecting|no tests ran", output):
        return result("inconclusive")
    if re.search(
        r"\d{10,} (?:items?|tests?|passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b",
        output,
    ):
        return result("inconclusive")
    if re.search(
        r"(?im)^\s*(?:(?:stage|step|phase|command)\b[^\n]*\b(?:fail(?:ed|ure)?|"
        r"(?:exit(?:ed)?|return(?:ed)?)\D{0,24}[1-9]\d*)\b|FAILED\s*\(|FAIL:|ERROR:)",
        output,
    ):
        return result("inconclusive")
    units = re.findall(r"(?m)^Ran (\d+) tests? in ", output)
    details = _DETAIL.findall(output)
    unit_rows = _UNIT_ROW.findall(output)
    verbose = re.search(r"(?:^|\s)(?:-v+|--verbose)(?:\s|$)", scope)
    if (unit_rows and not units) or (details and (units or "tests finished:" in output)):
        return result("inconclusive")
    summaries = [
        line
        for line in output.splitlines()
        if re.search(
            r"\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed)\b.*\bin [0-9.]+s\b", line
        )
    ]
    if "tests finished:" in output:
        from repopilot.verification.common.native import sympy

        if (
            units
            or summaries
            or collection
            or items
            or (scope and not re.search(r"(?:^|\s)(?:\./)?bin/test(?:\s|$)", scope))
        ):
            return result("inconclusive")
        runner = "sympy"
        parsed = sympy(output, code)
        if not parsed or not parsed.executed:
            return result("inconclusive")
        ids, skipped_ids, errors = parsed.executed, parsed.skipped, parsed.errors
        skips = len(skipped_ids)
        collected = len(ids) + skips + errors
        return result("failures" if parsed.failures else "passed", len(ids), parsed.failures)
    if not (units or summaries or collection or items) and code == 0:
        return result("unsupported_runner")
    if len(units) + len(summaries) != 1 or len(collection) > 1:
        return result("inconclusive")
    if units:
        runner = "unittest"
        tail = output[output.rfind("\nRan ") + 1 :]
        finals = re.findall(r"(?m)^OK(?: \(skipped=(\d+)\))?\s*$", tail)
        if (
            len(finals) != 1
            or len(re.findall(r"(?m)^OK\b", output)) != 1
            or items
            or collection
            or re.search(
                r"(?m)^FAILED\b| \.\.\. (?:FAIL|ERROR|unexpected success|expected failure)", output
            )
        ):
            return result("inconclusive")
        skips = int(finals[0] or 0)
        collected = int(units[0])
        count = collected - skips
        outcomes = unit_rows
        if verbose and not outcomes:
            return result("inconclusive")
        if outcomes:
            ids = tuple(sorted(k for k, v in outcomes if v == "ok"))
            skipped_ids = tuple(sorted(k for k, v in outcomes if v == "skipped"))
            if (
                len(set(ids + skipped_ids)) != collected
                or len(ids) != count
                or len(skipped_ids) != skips
            ):
                return result("inconclusive")
        return result(
            "passed"
            if count > 0
            and code == 0
            and re.search(r"(?m)^OK\b", output)
            and not re.search(r"(?m)^FAILED\b", output)
            else "inconclusive",
            max(0, count),
        )

    runner = "pytest"
    entries = re.findall(
        r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b", summaries[0]
    )
    totals = {key.removesuffix("s") if key == "errors" else key: int(n) for n, key in entries}
    if len(entries) != len(totals) or totals.get("xpassed"):
        return result("inconclusive")
    skips = totals.get("skipped", 0) + totals.get("xfailed", 0)
    deselected = totals.get("deselected", 0)
    errors = totals.get("error", 0)
    count = totals.get("passed", 0) + totals.get("failed", 0) + totals.get("xpassed", 0)
    phases = {
        "PASSED": "passed",
        "FAILED": "failed",
        "SKIPPED": "skipped",
        "XFAIL": "xfailed",
        "XPASS": "xpassed",
        "ERROR": "error",
    }
    expected = Counter({k: totals.get(v, 0) for k, v in phases.items()})
    if (
        (collected is not None and collected != count + skips + errors + deselected)
        or (verbose and not items)
        or (items and Counter(v for _, v in items) != expected)
        or len({n for n, _ in items}) != len(items)
        or not _details_match(details, items, expected)
    ):
        return result("inconclusive", count)
    if not count and not errors:
        return result("inconclusive")
    if code == 0:
        return result(
            "passed"
            if totals.get("passed") == count
            and not errors
            and not any(phase in ("FAILED", "ERROR") for phase, _ in details)
            else "inconclusive",
            count,
        )
    failures = []
    for phase, row in details:
        if phase not in ("FAILED", "ERROR"):
            continue
        test, _, reason = row.partition(" - ")
        if not test or not reason.strip():
            return result("inconclusive", count)
        reason = re.sub(r"0x[0-9a-fA-F]+", "<address>", reason.strip())
        if reason.endswith("..."):
            return result("inconclusive", count)
        failures.append((test, phase + " " + reason))
    detail = {name: reason.split(" ", 1)[0] for name, reason in failures}
    if (
        not failures
        or len(detail) != len(failures)
        or Counter(detail.values()) != Counter({k: expected[k] for k in ("FAILED", "ERROR")})
        or (items and detail != {n: v for n, v in items if v in ("FAILED", "ERROR")})
    ):
        return result("inconclusive", count)
    return result("failures", count, sorted(failures))


def stage_problem(base: CheckResult, current: CheckResult, compare) -> str | None:
    if current.status not in ("passed", "failures"):
        return current.status
    if base.runner != current.runner or len(base.stages) != len(current.stages):
        return "inconclusive"
    for before, after in zip(base.stages, current.stages, strict=True):
        verdict = compare(before, after)
        if verdict not in ("known", "passed"):
            return verdict
    return None


def coverage_changed(base: CheckResult, current: CheckResult) -> bool:
    return (
        base.status not in ("passed", "failures")
        or (base.scope, base.plan) != (current.scope, current.plan)
        or current.deselected != base.deselected
        or current.skipped_ids != base.skipped_ids
        or current.executed < base.executed
        or current.skipped > base.skipped
        or not set(base.executed_ids).issubset(current.executed_ids)
        or (base.collected is not None and (current.collected or 0) < base.collected)
    )
