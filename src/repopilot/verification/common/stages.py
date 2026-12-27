"""Parse supported test chains without losing the exit status of an earlier stage."""

import re

# Quoted expressions are data. Never split arguments, pipelines or shell programs.
_TOKEN = re.compile(r"""'(?:[^']*)'|"(?:[^"\\]|\\.)*"|\\.|&&|[;&|<>\x60\n'"]|\$\(""")
_RUNNER = re.compile(
    r"^(?:pytest|python -m (?:pytest|unittest)|(?:\./)?(?:tests/runtests\.py|bin/test))(?:\s|$)"
)


def commands(scope: str) -> tuple[str, ...]:
    start = 0
    parts = []
    for token in _TOKEN.finditer(scope):
        text = token.group()
        if len(text) > 1 and text[0] in "'\"\\":
            continue
        if text != "&&":
            return ()
        parts.append(scope[start : token.start()].strip())
        start = token.end()
    if not parts:
        return (scope,)
    parts.append(scope[start:].strip())
    if len(parts) > 16 or not all(_RUNNER.match(p) for p in parts):
        return ()
    return tuple(parts)


async def execute_checks(sandbox, cid, scope):
    """Run only independent test launchers, respecting && short-circuit semantics."""
    parts = commands(scope)
    if not parts:
        return 2, "Unsupported compound verification command", ()
    results = []
    for part in parts:
        code, out, err = await sandbox.exec_as_agent(cid, part)
        results.append((part, code, (out + "\n" + err).strip()))
        if code:
            break
    return code, "\n".join(item[2] for item in results), tuple(results) if len(parts) > 1 else ()


def reconcile(parts, stages, code, scope, plan, revision, duration_ms):
    from repopilot.verification.common.checks import CheckResult, classify

    results = tuple(
        classify(rc, log, scope=command, plan=plan, revision=revision)
        for command, rc, log in stages
    )
    ids = tuple(i for item in results for i in item.executed_ids)
    skips = tuple(i for item in results for i in item.skipped_ids)
    status = "inconclusive"
    if (
        results
        and tuple(r.scope for r in results) == parts[: len(results)]
        and code == results[-1].exit_code
        and all(r.status == "passed" for r in results[:-1])
    ):
        last = results[-1].status
        if last in ("timeout", "setup") or (
            len(parts) == len(results)
            and len(set(ids + skips)) == len(ids + skips)
            and all(
                len(r.executed_ids) == r.executed and len(r.skipped_ids) == r.skipped
                for r in results
            )
        ):
            status = last
    return CheckResult(
        status=status,
        exit_code=code,
        scope=scope,
        plan=plan,
        revision=revision,
        duration_ms=duration_ms,
        stages=results,
        executed_ids=ids,
        skipped_ids=skips,
        executed=sum(r.executed for r in results),
        skipped=sum(r.skipped for r in results),
        errors=sum(r.errors for r in results),
        deselected=sum(r.deselected for r in results),
        failures=tuple(f for r in results for f in r.failures),
        xpassed_ids=tuple(i for r in results for i in r.xpassed_ids),
        excerpt=results[-1].excerpt if results else "Missing stage results",
    )
