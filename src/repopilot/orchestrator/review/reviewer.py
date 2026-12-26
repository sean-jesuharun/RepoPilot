"""Stateless, single-turn inference. No route through the solver or tools."""

import asyncio
import time
from dataclasses import dataclass

from repopilot.exceptions import BudgetExhausted, ModelError
from repopilot.llm.client import LLMClient
from repopilot.llm.codex import PROMPT_RESERVE
from repopilot.models import AgentState, Message, MessageRole
from repopilot.orchestrator.progress import projected_tokens

from .contracts import Response, fingerprint
from .packet import Rejection, clean, instruction, parse, serialize


@dataclass(frozen=True)
class Result:
    status: str
    answer: Response | None = None
    dispatched: bool = False


def reserve(loop):
    check = loop.base_check.duration_ms / 1000
    future = max(loop.progress.costs, default=1024)
    return 2 * future, max(5.0, check * 2 + 2 * max(loop.progress.durations, default=1.0))


async def ask(loop, packet, emit, *, detached=False):
    cfg = loop.config.review
    model = loop.config.model
    budget = loop.budget
    limits = budget.config
    client = loop.llm
    if not isinstance(client, LLMClient) or client.config != model:
        emit("review_admission", reason="unavailable_transport")
        return Result("unavailable_transport")
    messages = [
        Message(role=MessageRole.SYSTEM, content=instruction(packet)),
        Message(role=MessageRole.USER, content=serialize(packet)),
    ]
    payload = client.build_payload(messages, [])
    cap = min(cfg.output_tokens, model.max_completion_tokens)
    payload["max_tokens" if "max_tokens" in payload else "max_completion_tokens"] = cap
    secrets = loop.tracer.secrets
    if not clean(payload, secrets):
        emit("review_admission", reason="privacy")
        return Result("privacy")
    overhead = PROMPT_RESERVE if client.codex else 0
    projected = projected_tokens(payload, loop.progress.scale, overhead) + cap
    tokens, seconds = (0, 0) if detached else reserve(loop)
    clock = asyncio.get_running_loop()
    deadline = getattr(loop, "deadline", None)
    timeout = (
        min(cfg.timeout_seconds, deadline - clock.time() - seconds)
        if deadline
        else cfg.timeout_seconds
    )
    stop = getattr(client, "campaign_stop", None)
    reason = "admitted"
    if stop and stop.is_set():
        reason = "paused"
    elif (
        timeout < 1
        or budget.steps_remaining < (1 if detached else 3)
        or projected
        > min(
            cfg.max_tokens,
            limits.context_window,
            limits.max_step_tokens,
            budget.tokens_remaining - tokens,
        )
    ):
        reason = "budget"
    emit(
        "review_admission",
        reason=reason,
        estimate=projected,
        overhead=overhead,
        reserve_seconds=seconds,
        reserve_tokens=tokens,
        timeout=max(timeout, 0),
    )
    if reason != "admitted":
        return Result(reason)
    start = time.monotonic()
    receipt = {}
    status = "invalid"
    answer = None
    digest = None
    sent = False
    interrupted = False
    cancelled = False
    rejection = None
    try:
        async with asyncio.timeout(timeout):
            await client._pace()
            if stop and stop.is_set():
                return Result("paused")
            budget.consume_step()
            sent = True
            emit(
                "review_request",
                packet_id=packet["packet_id"],
                instruction=fingerprint(instruction(packet)),
                schema=1,
                refs=list(packet["facts"]),
                redactions=0,
                omissions=0,
                provider=model.provider,
                model=model.model_name,
                payload_digest=fingerprint(payload),
            )
            text = await client.review_once(payload, receipt)
            if isinstance(text, str):
                digest = fingerprint(text)
            answer = parse(text, packet, secrets)
            status = "valid"
    except asyncio.CancelledError:
        cancelled = True
        status = "cancelled"
        raise
    except (TimeoutError, ModelError) as exc:
        interrupted = True
        status = (
            "timeout"
            if isinstance(exc, TimeoutError)
            else ("credit" if "HTTP 402" in str(exc) else "provider_error")
        )
    except Rejection as exc:
        rejection = exc.details
        status = "invalid"
    except (ValueError, TypeError, RecursionError, OverflowError):
        rejection = {"code": "invalid_envelope", "field": "response"}
        status = "invalid"
    finally:
        if sent:
            elapsed = (time.monotonic() - start) * 1000
            p, c = receipt.get("input_tokens"), receipt.get("output_tokens")
            known = type(p) is int and type(c) is int and p > 0 and c >= 0
            if not known:
                p = max(projected - cap, p if type(p) is int else 0)
                c = max(cap, c if type(c) is int else 0)
                interrupted = True
                if status in ("valid", "invalid"):
                    status = "usage_unknown"
            if c > cap or p + c > min(
                cfg.max_tokens, limits.context_window, limits.max_step_tokens
            ):
                status = "overrun"
                interrupted = True
            if interrupted or cancelled:
                answer = None
                if stop:
                    stop.set()
            loop.tracer.record_event(
                "llm_call",
                state=AgentState.VERIFY,
                data={"role": "reviewer", "packet_id": packet["packet_id"], "usage_known": known},
                tokens_prompt=p,
                tokens_completion=c,
                duration_ms=elapsed,
            )
            emit(
                "review_assessment",
                status=status,
                elapsed_ms=elapsed,
                parser=2,
                rejection=rejection,
                packet_id=packet["packet_id"],
                response_digest=digest,
                usage_known=known,
                answer=answer.model_dump(mode="json") if answer else None,
            )
            try:
                budget.consume_tokens(p, c)
            except BudgetExhausted:
                if not (cancelled or interrupted):
                    raise
    if interrupted:
        raise ModelError("HTTP 402" if status == "credit" else f"review interrupted ({status})")
    return Result(status, answer, sent)
