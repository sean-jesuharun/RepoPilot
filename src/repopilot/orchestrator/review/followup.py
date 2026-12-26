"""Turn validated citations into local checks or narrowly scoped human decisions."""

import ast
import asyncio
import re

from . import proofs, roundtrip


def public_keywords(snapshot):
    """Surface ambiguity without claiming an unobserved interface works."""
    facts = {f.kind: f.text for f in snapshot.facts}
    issue, patch = facts["issue"], facts["patch"]
    try:
        tree = ast.parse(facts["example"])
    except (SyntaxError, ValueError, RecursionError):
        return []
    observed = set()
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        operation = getattr(call.func, "attr", getattr(call.func, "id", ""))
        if not operation or not re.search(rf"\b{re.escape(operation)}\s*\(", issue):
            continue
        for keyword in call.keywords:
            key = keyword.arg
            if key and re.search(rf"(?m)^\+.*\b{re.escape(key)}\b", patch):
                observed.add(f"{operation}({key}=...)")
    return sorted(observed)[:8]


def review_items(snapshot, decision, answer):
    """Use no reviewer prose as a configuration, directive or executable exception."""
    if decision.action != "review_required":
        return []
    answers = {a.finding_id: a for a in answer.assessments} if answer else {}
    items = []
    for finding in snapshot.findings:
        item = dict(
            id=finding.id,
            requirement=finding.subject,
            reason=finding.reason,
            refs=list(finding.refs),
        )
        if finding.id in answers:
            item["interpretation"] = answers[finding.id].interpretation
        if finding.reason == "known_failure":
            base = next(
                (f.text for f in snapshot.facts if f.id in finding.refs and f.kind == "base"), None
            )
            item.update(base=snapshot.identity.base, signature=base, scope=snapshot.identity.scope)
        items.append(item)
    return items


async def validate(loop, snapshot, answer, seconds):
    """At most one joint confirmation, and only if every outstanding link is supported."""
    assessments = answer.assessments
    if any(a.interpretation == "example_reference" for a in assessments):
        return dict(
            rule="test_inventory",
            outcome="test_identity_unconfirmed",
            inventory=[e.text for e in snapshot.facts if e.kind == "inventory"],
        )
    if any(a.interpretation == "diagnostic_literal" for a in assessments):
        return dict(
            rule="diagnostic_origin",
            outcome="interface_review_required",
            keywords_in_example_and_edit=public_keywords(snapshot),
        )
    if not all(
        a.suggestion == "validate_link" and a.interpretation == "evidence_link" for a in assessments
    ):
        return dict(rule="mixed", outcome="unproven")
    chain = roundtrip.match(snapshot)
    if not chain:
        return dict(rule="unsupported", outcome="unproven")
    deadline = getattr(loop, "deadline", None)
    if deadline and deadline - asyncio.get_running_loop().time() <= seconds + 60:
        return dict(**chain.reference(), outcome="insufficient_time")
    confirmed = await proofs.confirm(loop, snapshot, chain=chain)
    return dict(**chain.reference(), outcome="confirmed" if confirmed else "confirmation_failed")
