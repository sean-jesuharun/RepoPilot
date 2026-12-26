"""Per-attempt orchestration. All decisions are bound to a clean execution."""

import asyncio

from repopilot.exceptions import BudgetExhausted, ModelError
from repopilot.models import AgentState
from repopilot.orchestrator.candidates import IntegrityError
from repopilot.orchestrator.verification import acceptance

from . import facts, followup, packet, proofs, reviewer
from .policy import decide
from .replay import record


class Controller:
    def __init__(self, mode):
        self.mode = mode
        self.files = {}
        self.attempted = False
        self.extra = False
        self.repair = None
        self.decisions = {}
        self.selected = None
        self.review_reason = None

    async def initialize(self, loop):
        _, details = acceptance(
            loop.base_check, loop.base_check, loop.config, loop.outcome.base_sha, loop.issue_text
        )
        names = details["missing"]
        self.files = await proofs.inventory(loop, names, separate_collection=True)
        loop.tracer.record_event(
            "review_inventory",
            state=AgentState.INIT,
            data={
                "base": loop.outcome.base_sha,
                "plan": loop.plan.fingerprint,
                "requested": len(names),
                "inventory": self.files,
                "scope_ids_complete": loop.base_check.executed == len(loop.base_check.executed_ids),
            },
        )

    def duplicate(self, loop):
        if self.mode == "shadow" or not loop.candidate or not loop.example:
            return False
        key = facts.identity(loop)
        previous = self.decisions.get(key)
        if previous and previous[1].action != "complete":
            loop.check_status = previous[1].verdict
            loop.tracer.record_event(
                "review_duplicate",
                state=AgentState.VERIFY,
                data={
                    "candidate": key.candidate,
                    "execution": previous[0],
                    "reason": previous[1].reason,
                },
            )
            return True
        return False

    def capture(self, loop, **params):
        return facts.collect(loop, inventory=self.files, **params)

    async def resolve(self, loop, snap, context):
        key = snap.identity

        def emit(kind, **data):
            loop.tracer.record_event(
                kind,
                state=AgentState.VERIFY,
                data={
                    "execution": snap.execution,
                    "attempt": key.attempt,
                    "mode": self.mode,
                    "steps_remaining": loop.budget.steps_remaining,
                    **data,
                },
            )

        def guard():
            if facts.identity(loop) != key or loop.config.review.mode != self.mode:
                raise IntegrityError("Stale verification identity")

        guard()
        emit(
            "verification_findings",
            identity=key.model_dump(),
            outcomes=snap.outcomes,
            original=snap.original,
            suite=snap.suite,
            findings=[i.model_dump(mode="json") for i in snap.findings],
            facts=[
                dict(id=f.id, kind=f.kind, digest=f.digest, source=f.source, complete=f.complete)
                for f in snap.facts
            ],
        )
        active = context == "patch_complete" and self.mode != "shadow"
        eligible = (
            active
            and not snap.passed
            and 0 < len(snap.findings) <= 4
            and all(i.severity == "ambiguous" for i in snap.findings)
        )
        answer = None
        proven = ()
        confirmation = None
        repair = False
        error = None
        validation = None
        status = "clean" if snap.passed else "blocked"
        requested = False
        secrets = loop.tracer.secrets
        if not active:
            status = "shadow" if self.mode == "shadow" else "diagnostic"
        elif eligible and any(
            not item.complete or not packet.clean(item.text, secrets) for item in snap.facts
        ):
            status = "incomplete_or_sensitive"
        elif eligible:
            proposed = proofs.links(loop, snap)
            supported = len(proposed) == len(snap.findings)
            check_time = reviewer.reserve(loop)[1]
            deadline = getattr(loop, "deadline", None)
            remaining = deadline - asyncio.get_running_loop().time() if deadline else float("inf")
            if supported and not self.extra:
                status = "confirmation_budget"
                if remaining > check_time:
                    self.extra = True
                    status = "confirmation_failed"
                    if await proofs.confirm(loop, snap):
                        proven = proposed
                        confirmation = snap.key
                        status = "confirmed"
            elif self.mode == "assist" and not self.attempted and not self.extra:
                body = packet.build(snap, secrets)
                status = "incomplete_or_sensitive"
                if body:
                    self.attempted = True
                    requested = True
                    try:
                        result = await reviewer.ask(loop, body, emit)
                        status = result.status
                        answer = result.answer
                    except (ModelError, BudgetExhausted) as exc:
                        status = "interrupted"
                        error = exc
                    guard()
                    if answer:
                        tokens, seconds = reviewer.reserve(loop)
                        if any(a.suggestion == "validate_link" for a in answer.assessments):
                            self.extra = True
                            validation = await followup.validate(loop, snap, answer, seconds)
                            if validation["outcome"] == "confirmed":
                                proven = tuple(f.id for f in snap.findings)
                                confirmation = snap.key
                            guard()
                            emit(
                                "review_validation",
                                packet_id=answer.packet_id,
                                finding_ids=[
                                    a.finding_id
                                    for a in answer.assessments
                                    if a.suggestion == "validate_link"
                                ],
                                validation=validation,
                            )
                        repair = (
                            not self.extra
                            and loop.replacements < 2
                            and loop.budget.retries_remaining > 0
                            and loop.budget.steps_remaining >= 2
                            and loop.budget.tokens_remaining > tokens
                            and (
                                not deadline
                                or deadline - asyncio.get_running_loop().time() > seconds
                            )
                            and packet.clean(loop.example.script, secrets)
                        )
            else:
                status = "proof_only" if self.mode == "proof" else "already_used"
        if not requested:
            emit("review_admission", reason=status)
        guard()
        decision = decide(
            snap,
            proven,
            answer.assessments if answer else (),
            repair=repair,
            context=context,
            shadow=self.mode == "shadow",
        )
        if decision.action == "strengthen_example":
            self.extra = True
            self.repair = loop.example
            self.missing = tuple(f.subject for f in snap.findings)
        emit(
            "review_resolution",
            status=status,
            validation=validation,
            action=decision.action,
            reason=decision.reason,
            review_items=followup.review_items(snap, decision, answer),
            blockers=list(decision.blockers),
            confirmation=confirmation,
            dispositions=[
                {
                    "id": f.id,
                    "rule": f.reason,
                    "resolved": f.id in decision.proven,
                    "refs": list(f.refs),
                }
                for f in snap.findings
            ],
        )
        emit(
            "review_evidence",
            record=record(
                snap,
                answer,
                proven,
                confirmation,
                repair,
                secrets,
                context=context,
                shadow=self.mode == "shadow",
                validation=validation,
            ),
        )
        emit(
            "verification_decision",
            policy=key.policy,
            candidate=key.candidate,
            example=key.example,
            plan=key.plan,
            context=context,
            original=snap.original,
            decision=decision.model_dump(mode="json"),
        )
        self.decisions[key] = (snap.execution, decision)
        self.review_reason = decision.reason if decision.action == "review_required" else None
        if decision.action == "complete" and context != "post_stop":
            self.selected = key
        if error:
            raise error
        return decision

    def export(self, loop):
        key = facts.identity(loop) if loop.candidate and loop.example else None
        event = self.decisions.get(key)
        if loop.outcome.verified and (
            not key
            or key != self.selected
            or not event
            or event[1].action != "complete"
            or loop.candidate.plan != key.plan
            or loop.example.plan != key.plan
        ):
            loop.outcome.verified = False
            loop.candidate = None
            loop.tracer.checkpoint("")
            loop.check_status = "integrity_failure"
            loop._fail("verification_identity_mismatch")
            event = None
        loop.tracer.record_event(
            "review_export",
            state=loop.fsm.current_state,
            data={
                "execution": event[0] if event else None,
                "candidate": loop.candidate.key if loop.candidate else None,
                "verified": loop.outcome.verified,
                "verdict": loop.check_status,
                "example": key.example if key else None,
                "plan": key.plan if key else None,
            },
        )
