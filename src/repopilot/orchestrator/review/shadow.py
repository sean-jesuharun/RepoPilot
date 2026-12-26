"""Explicit evaluation of a sealed local shadow trace. Never imported by the solver."""

import asyncio
from dataclasses import dataclass
from pathlib import Path

from repopilot.llm.client import LLMClient
from repopilot.models import AgentState, ExecutionTrace, HarnessConfig
from repopilot.orchestrator.budget import BudgetManager
from repopilot.orchestrator.progress import Progress
from repopilot.telemetry.storage import atomic, configured_secrets, digest, safe
from repopilot.telemetry.tracer import ExecutionTracer

from . import packet, reviewer
from .contracts import Snapshot, fingerprint
from .replay import report


@dataclass(frozen=True)
class Session:
    config: HarnessConfig
    budget: BudgetManager
    llm: LLMClient
    tracer: ExecutionTracer
    progress: Progress
    deadline: float


def eligible(trace, config, allowance):
    config.validate_revision(trace.harness_config)
    meta = trace.manifest
    calls = [e for e in trace.events if e.event_type == "llm_call"]
    used = sum(e.tokens_prompt + e.tokens_completion for e in calls)
    budget = config.budget
    if (
        config.review.mode != "shadow"
        or meta.get("policy_revision") not in ("v2.3", "v2.4")
        or meta.get("review") != config.review.model_dump()
        or trace.final_state != AgentState.FAILED
        or trace.stop_reason not in ("verification_inconclusive", "verification_failed")
        or not trace.patch_diff
        or trace.candidate_hash != digest(trace.patch_diff)
        or meta.get("configuration_hash")
        != digest(config.model_dump_json(exclude={"model": {"api_key"}}))
        or used != trace.total_tokens
        or not calls
        or len(calls) >= budget.max_steps
        or any(e.data.get("role") != "solver" for e in calls)
        or type(allowance) is not int
        or not 1000 <= allowance <= min(config.review.max_tokens, budget.max_total_tokens - used)
        or trace.total_duration_ms / 1000 + 1 >= budget.max_elapsed_seconds
        or any(
            e.event_type in {"review_request", "codex_interrupted", "journal_full"}
            for e in trace.events
        )
    ):
        raise ValueError("Not a sealed eligible shadow attempt or invalid allowance")
    exports = [e.data for e in trace.events if e.event_type == "review_export"]
    decisions = [e.data for e in trace.events if e.event_type == "verification_decision"]
    if (
        len(exports) != 1
        or not decisions
        or "replay_incomplete" in report(trace)
        or decisions[-1].get("context") != "patch_complete"
        or exports[0].get("execution") != decisions[-1].get("execution")
    ):
        raise ValueError("Missing final shadow decision")
    execution = exports[0]["execution"]
    data = next(
        e.data["record"]["data"]
        for e in trace.events
        if e.event_type == "review_evidence" and e.data.get("execution") == execution
    )
    snap = Snapshot.model_validate_json(packet.serialize(data["snapshot"]))
    key = snap.identity
    if (
        key.attempt != f"{trace.run_id}/{config.attempt}"
        or key.policy != meta.get("policy_revision")
        or key.base != trace.base_sha
        or key.configuration != fingerprint(config.model_dump(exclude={"model": {"api_key"}}))
        or key.issue != fingerprint(trace.issue)
        or key.candidate != trace.candidate_hash
        or key.example != exports[0].get("example")
        or key.plan != meta.get("plan_id")
        or key.image != meta.get("image_id")
        or data["answer"] is not None
        or data["shadow"] is not True
    ):
        raise ValueError("Shadow identity mismatch")
    body = packet.build(snap, configured_secrets(config))
    if not body:
        raise ValueError("No eligible public packet")
    return body


async def evaluate(
    trace: ExecutionTrace,
    config: HarnessConfig,
    *,
    client: LLMClient,
    allowance: int,
    directory: Path,
):
    """One separately authorized dispatch per sealed attempt in a shared evaluation directory.

    Use trusted local traces only. The caller supplies both the client and token allowance.
    Reservation persists on cancellation or interruption to prevent accidental reruns.
    """
    body = eligible(trace, config, allowance)
    if not isinstance(client, LLMClient) or client.config != config.model:
        raise ValueError("Shadow transport mismatch")
    attempt = fingerprint([trace.run_id, config.attempt])
    target = directory / attempt
    target.mkdir(parents=True, exist_ok=False)
    deadline = (
        asyncio.get_running_loop().time()
        + config.budget.max_elapsed_seconds
        - trace.total_duration_ms / 1000
    )
    budget = BudgetManager(
        config.budget.model_copy(update={"max_steps": 1, "max_total_tokens": allowance})
    )
    tracer = ExecutionTracer(attempt, "shadow", "", trace.base_sha, trace.model, "full")
    tracer.secrets = configured_secrets(config)
    tracer.configure_v2({"policy_revision": trace.manifest["policy_revision"]}, target / "events")
    session = Session(config, budget, client, tracer, Progress(""), deadline)

    def emit(kind, **data):
        tracer.record_event(kind, state=AgentState.VERIFY, data=data)

    status = "interrupted"
    try:
        result = await reviewer.ask(session, body, emit, detached=True)
        status = result.status
    finally:
        events = tracer.finalize(AgentState.FAILED).events
        report_data = dict(
            attempt=attempt,
            packet_id=body["packet_id"],
            status=status,
            original_tokens=trace.total_tokens,
            review_tokens=budget.tokens_consumed,
            combined_tokens=trace.total_tokens + budget.tokens_consumed,
            events=[e.model_dump(mode="json") for e in events],
        )
        atomic(
            target / "assessment.json", packet.serialize(safe(report_data, secrets=tracer.secrets))
        )
    return target / "assessment.json"
