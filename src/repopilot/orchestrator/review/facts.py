"""Derive all blocking reasons from an already completed clean execution."""

import re
import uuid

from repopilot.orchestrator.verification import acceptance, compare

from .contracts import Fact, Finding, Identity, Snapshot, fingerprint


def outcome(check):
    return {
        **check.model_dump(exclude={"duration_ms", "excerpt", "stages"}),
        "stages": [outcome(c) for c in check.stages],
    }


def identity(loop):
    return Identity(
        attempt=f"{loop.run_id}/{loop.config.attempt}",
        base=loop.outcome.base_sha,
        image=loop.plan.image_id,
        plan=loop.plan.fingerprint,
        scope=loop.plan.command,
        candidate=loop.candidate.key,
        example=loop.example.key,
        issue=fingerprint(loop.issue_text),
        baseline=fingerprint(outcome(loop.base_check)),
        configuration=fingerprint(loop.config.model_dump(exclude={"model": {"api_key"}})),
    )


def comparable(before, after):
    return (
        before.runner == after.runner
        and before.scope == after.scope
        and before.plan == after.plan
        and before.status in {"passed", "failures"}
        and after.status in {"passed", "failures"}
        and not before.errors
        and not after.errors
        and after.executed > 0
        and before.executed == after.executed == len(after.executed_ids) == len(before.executed_ids)
        and set(before.executed_ids) == set(after.executed_ids)
        and before.skipped_ids == after.skipped_ids
        and before.skipped == after.skipped
        and not before.xpassed_ids
        and not after.xpassed_ids
        and before.deselected == after.deselected
        and before.collected == after.collected
        and len(before.stages) == len(after.stages)
        and all(comparable(a, b) for a, b in zip(before.stages, after.stages, strict=True))
    )


def collect(loop, *, passed, symptom, evidence, syntax, lint, suite, inventory=None, snippets=None):
    base, current = loop.base_check, loop.last_check
    cfg = loop.config
    _, details = acceptance(base, current, cfg, loop.outcome.base_sha, loop.issue_text)
    explicit = set(cfg.required_tests) | set(cfg.case_tests.values())
    facts = []
    findings = []

    def fact(kind, text, source):
        key = f"e{len(facts)}"
        facts.append(Fact(id=key, kind=kind, text=text, source=source, digest=fingerprint(text)))
        return key

    def add(reason, subject, origin="harness", refs=(), *, ambiguous=False):
        findings.append(
            Finding(
                id=f"f{len(findings)}",
                reason=reason,
                subject=subject,
                origin=origin,
                refs=tuple(refs),
                severity="ambiguous" if ambiguous else "block",
            )
        )

    fact("issue", loop.issue_text, "public issue")
    fact("example", loop.example.script, "confirmed example")
    fact("patch", loop.candidate.patch, "frozen candidate")
    fact(
        "result",
        f"base: {loop.example.expected_error}; candidate reproduction passed: {symptom}",
        "replay",
    )
    if not symptom:
        add("reproduction", "failed")
    for path in syntax:
        add("syntax", path)
    for path, ok in lint.items():
        if not ok:
            add("lint", path)
    if not passed and (
        not comparable(base, current)
        or (base.revision and base.revision != loop.outcome.base_sha)
        or (current.revision and current.revision != loop.candidate.key)
        or current.scope != loop.plan.command
        or current.plan != loop.plan.fingerprint
    ):
        add("scope", "unconfirmed coverage", "suite")
    if current.status not in {"passed", "failures"} or current.errors:
        add("execution", current.status, "suite")
    for name in details["missing"]:
        if name in explicit:
            add("required", name, "operator")
        else:
            refs = []
            if inventory is not None:
                refs.append(fact("inventory", inventory.get(name, "unknown"), "base files"))
            add("missing_test", name, "issue", refs, ambiguous=True)
    old = dict(base.failures)
    frames_changed = (
        tuple(x.rsplit(":", 1)[0] for x in base.frames)
        != tuple(x.rsplit(":", 1)[0] for x in current.frames)
        or base.frame_functions != current.frame_functions
    )
    for name, reason in current.failures:
        if name in details["waived"]:
            continue
        refs = [fact("failure", f"{name} {reason}", "candidate")]
        if name in old:
            refs.append(fact("base", old[name], "baseline"))
        if snippets and name in snippets:
            refs.append(fact("test", snippets[name], "protected base test"))
        if name in details["required"]:
            add("required", name, "operator" if name in explicit else "issue", refs)
        kind = (
            "new_failure"
            if name not in old
            else (
                "known_failure" if reason == old[name] and not frames_changed else "changed_failure"
            )
        )
        add(
            kind,
            name,
            "suite",
            refs,
            ambiguous=kind != "changed_failure"
            and (
                kind == "known_failure"
                or (
                    (
                        reason.startswith(
                            (
                                "FAILED AssertionError",
                                "FAILED assert ",
                                "FAILED Failed: DID NOT RAISE",
                            )
                        )
                        or (
                            reason.startswith(("FAILED ValueError:", "FAILED TypeError:"))
                            and re.search(
                                r"\b(raise|raises|reject|disallow|forbid|prohibit)\b",
                                loop.issue_text,
                                re.I,
                            )
                            and any(
                                line.startswith("+")
                                and "raise " + reason.split()[1].rstrip(":") in line
                                for line in loop.candidate.patch.splitlines()
                            )
                        )
                    )
                    and bool(snippets and name in snippets)
                )
            ),
        )
    for case in evidence["missing"]:
        refs = [fact("case", case, "unproven input")]
        add(
            "missing_case",
            case,
            "operator" if case in cfg.case_tests else "issue",
            refs,
            ambiguous=case not in cfg.case_tests and not case.startswith("<"),
        )
    for line in evidence["circular_assertions"]:
        add("circular", str(line), "example")
    if not passed and (
        not findings or compare(base, current) not in ("passed", "known", "regression")
    ):
        add("unclassified", "verification incomplete")
    return Snapshot(
        identity=identity(loop),
        execution=uuid.uuid4().hex,
        original=loop.check_status,
        suite=suite,
        passed=passed,
        findings=tuple(findings),
        facts=tuple(facts),
        outcomes=fingerprint(
            [outcome(current), evidence, syntax, lint, symptom, loop.check_status]
        ),
    )
