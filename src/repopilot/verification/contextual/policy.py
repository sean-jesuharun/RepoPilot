"""Pure resolution policy. Only independently confirmed links can improve a verdict."""

from .contracts import Decision

QUESTIONS = {
    "possible_contract_conflict": "Compare the request with each failing protected expectation.",
    "baseline_exception_required": "Review each baseline failure before allowing an exception.",
    "interface_review_required": "Confirm the public interface and the diagnostic example.",
    "test_identity_unconfirmed": "Check the reported ID against repository collection rules.",
    "unproven_link": "Provide an independent check for each unresolved observation.",
}


def decide(
    snapshot, proven=(), assessments=(), *, repair=False, context="patch_complete", shadow=False
):
    items = snapshot.findings
    ids = tuple(f.id for f in items)
    if context == "post_stop":
        return Decision(
            verdict=snapshot.original, action="original", blockers=ids, reason="diagnostic"
        )
    if snapshot.passed and not items and snapshot.original in ("passed", "known"):
        return Decision(verdict=snapshot.original, action="complete", blockers=(), reason="clean")
    original = Decision(
        verdict=snapshot.original if snapshot.original != "passed" else "inconclusive",
        action="original",
        blockers=ids,
        reason="unchanged",
    )
    if (
        shadow
        or context != "patch_complete"
        or not items
        or any(f.severity != "ambiguous" for f in items)
    ):
        return original
    if len(items) > 4:
        return Decision(
            verdict="inconclusive", action="review_required", blockers=ids, reason="finding_limit"
        )
    if (
        snapshot.original == "inconclusive"
        and snapshot.suite in ("inconclusive", "passed")
        and set(proven) == set(ids)
        and all(f.origin == "issue" and f.reason in ("missing_case", "missing_test") for f in items)
    ):
        return Decision(
            verdict="passed", action="complete", blockers=(), reason="confirmed_link", proven=ids
        )
    by_id = {a.finding_id: a for a in assessments}
    if set(by_id) != set(ids):
        return original
    if snapshot.identity.policy in ("v2.4", "v2.6") and len(assessments) == len(items):
        reason = None
        if all(
            f.reason == "known_failure"
            and by_id[f.id].interpretation == "possibly_unrelated"
            and by_id[f.id].suggestion == "request_review"
            for f in items
        ):
            reason = "baseline_exception_required"
        elif all(
            f.origin == "issue"
            and f.reason in ("missing_test", "missing_case")
            and by_id[f.id].suggestion == "validate_link"
            for f in items
        ):
            if any(f.reason == "missing_test" for f in items):
                reason = "test_identity_unconfirmed"
            elif any(a.interpretation == "diagnostic_literal" for a in assessments):
                reason = "interface_review_required"
            else:
                reason = "unproven_link"
        if reason:
            return Decision(
                verdict="inconclusive", action="review_required", blockers=ids, reason=reason
            )
    if all(
        f.reason == "new_failure"
        and by_id[f.id].interpretation == "possible_contract_conflict"
        and by_id[f.id].suggestion == "request_review"
        for f in items
    ):
        return Decision(
            verdict="inconclusive",
            action="review_required",
            blockers=ids,
            reason="possible_contract_conflict",
        )
    if repair and all(
        f.reason == "missing_case"
        and f.origin == "issue"
        and by_id[f.id].suggestion == "strengthen_example"
        for f in items
    ):
        return Decision(
            verdict="inconclusive",
            action="strengthen_example",
            blockers=ids,
            reason="missing_evidence",
        )
    return original
