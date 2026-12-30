"""Per-attempt progress, request admission and bounded investigation."""

import asyncio
import json
import math
import re
from collections import deque

from repopilot.exceptions import BudgetExhausted
from repopilot.models import ToolDefinition, ToolParameter
from repopilot.telemetry.storage import digest

RETURN = ToolDefinition(
    name="investigate",
    description="Return to inspection for up to three turns to answer one blocking question.",
    parameters=[
        ToolParameter(
            name="question",
            type="string",
            description="Which missing fact determines the next change?",
        )
    ],
)
RESUME = ToolDefinition(
    name="resume", description="Resume the suspended state using the new evidence.", parameters=[]
)


def estimate(obj):
    body = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return math.ceil(len(body.encode()) / 3 * 1.1)


def projected_tokens(payload, scale, overhead):
    return math.ceil(estimate(payload) * scale) + overhead


def risk(budget):
    return (
        budget.tokens_remaining <= budget.config.max_total_tokens * 0.2
        or budget.steps_remaining <= budget.config.max_steps * 0.2
    )


_LEVEL = r"(?:TRACE|DEBUG|INFO|WARN(?:ING)?|ERROR|CRITICAL|FATAL)"
_CLOCK = (
    r"(?:\d{4}-\d\d-\d\d[T ])?\d\d:\d\d:\d\d(?:[.,]\d{1,9})?"
    r"(?:Z|[+-]\d\d:?\d\d)?"
)
_LOG_PREFIX = re.compile(rf"^(\s*(?:\[?{_LEVEL}\]?\s+)?)\[?{_CLOCK}\]?(?=\s+\S)", re.I)
_DURATION = re.compile(
    r"(?i)(\b(?:after|in|took|elapsed|duration)[:= ]+)\d+(?:\.\d+)?\s*(?:ms|seconds?|secs?|s)\b"
)


def _log_line(line):
    """Ignore only log metadata. Leave assertion operands and the stored evidence intact."""
    if len(line) <= 65536 and line.lstrip().startswith("{"):
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            return line
        if not isinstance(record, dict):
            return line
        fields = [record.get("metadata")]
        if {"level", "logger", "message", "msg", "event"} & record.keys():
            fields.append(record)
        for group in fields:
            if isinstance(group, dict):
                for key in ("timestamp", "asctime", "created_at", "ts"):
                    value = group.get(key)
                    if (isinstance(value, str) and re.fullmatch(_CLOCK, value)) or (
                        type(value) in (float, int) and value >= 1_000_000_000
                    ):
                        group[key] = "<timestamp>"
        return json.dumps(record, sort_keys=True)
    line = _LOG_PREFIX.sub(r"\1<timestamp>", line)
    line = re.sub(r"(?<= at )0x[0-9a-fA-F]+(?=>)", "<address>", line)
    line = re.sub(r'(?<=File ")/tmp/[^"]+', "<temporary>", line)
    return _DURATION.sub(r"\1<duration>", line)


class Progress:
    def __init__(self, issue):
        self.seen = set()
        self.idle = 0
        self.terms = set(re.findall(r"[a-z_]\w{3,}", issue.lower()))
        self.returns = set()
        self.remaining = 0
        self.question = ""
        self.scale = 1.0
        self.costs = deque(maxlen=4)
        self.durations = deque(maxlen=4)
        self.payload = None

    def observe(self, entries, changed=False):
        useful = changed
        for e in entries:
            body = e.body
            if e.kind in ("run_example", "check_example", "replace_example"):
                body = "\n".join(_log_line(line) for line in body.splitlines())
            key = digest(e.kind + body)
            if key in self.seen:
                continue
            self.seen.add(key)
            if e.kind in ("run_example", "check_example", "replace_example"):
                useful = True
            elif e.kind in ("read_file_lines", "grep_search", "find_symbol"):
                useful |= bool(
                    self.terms.intersection(re.findall(r"\w+", (body + e.location).lower()))
                )
        self.idle = 0 if useful else self.idle + 1
        return "stop" if self.idle >= 6 else "checkpoint" if self.idle >= 3 else "continue"

    def ticket(self, question):
        if not isinstance(question, str) or not 8 <= len(question.strip()) <= 300:
            return False
        key = " ".join(question.lower().split())
        if self.remaining or len(self.returns) >= 2 or key in self.returns:
            return False
        self.returns.add(key)
        self.question = question
        self.remaining = 3
        return True

    def admit(self, loop, messages, tools):
        budget = loop.budget
        cfg = budget.config
        build = getattr(loop.llm, "build_payload", None)
        if not budget.steps_remaining:
            raise BudgetExhausted("steps exhausted before dispatch")
        early = loop.fsm.current_state.name != "PATCH"
        needs_edit = not getattr(loop, "candidate", None)
        future = int(early) + int(needs_edit) if cfg.max_steps >= 5 else 0
        if budget.steps_remaining <= future:
            raise BudgetExhausted("steps insufficient for reproduction, edit and verification")
        expected = max(self.costs, default=1024)
        reserve = max(
            int(cfg.max_total_tokens * 0.2) if early and cfg.max_steps >= 5 else 0,
            expected * future,
        )
        left = None
        deadline = getattr(loop, "deadline", None)
        check_seconds = getattr(getattr(loop, "baseline", None), "duration_ms", 0) / 1000
        if deadline is not None:
            left = deadline - asyncio.get_running_loop().time()
            if left <= check_seconds + max(self.durations, default=0.1) * (1 + future):
                raise BudgetExhausted("insufficient time for verification")
        limit = min(cfg.max_step_tokens, cfg.context_window, budget.tokens_remaining - reserve)
        include_map = bool(
            getattr(loop, "repo_map", "") and loop.fsm.current_state.name == "EXPLORE"
        )
        from repopilot.llm.client import LLMClient
        from repopilot.llm.codex import PROMPT_RESERVE

        overhead = PROMPT_RESERVE if getattr(loop.llm, "codex", None) else 0

        guided = loop.config.guided
        level = "full"
        while True:
            if isinstance(loop.llm, LLMClient):
                loop.llm.completion_cap = loop.config.model.max_completion_tokens
            payload = (
                build(messages, tools)
                if callable(build)
                else {
                    "messages": [m.model_dump(mode="json") for m in messages],
                    "tools": [t.model_dump(mode="json") for t in tools],
                }
            )
            projected = projected_tokens(payload, self.scale, overhead)
            cap = min(loop.config.model.max_completion_tokens, limit - projected)
            if cap >= 128:
                if isinstance(loop.llm, LLMClient):
                    loop.llm.completion_cap = cap
                    payload = build(messages, tools)
                    projected = projected_tokens(payload, self.scale, overhead)
                    if projected + cap > limit:
                        raise BudgetExhausted("final payload exceeds admission limit")
                    if deadline is not None:
                        loop.llm.dispatch_deadline = deadline - check_seconds
                self.payload = payload
                break
            if guided and level != "none":
                level = "compact" if level == "full" else "none"
                messages = [messages[0], loop._opening(messages[2:], level), *messages[2:]]
            elif len(messages) > 2:
                messages = messages[:2]
                # A failure hint previously in history may now be the only useful handoff.
                if guided:
                    level = "compact"
                    messages[1] = loop._opening([], level)
            elif include_map:
                include_map = False
                messages = [
                    messages[0].model_copy(
                        update={"content": loop._build_system_prompt(include_map=False)}
                    ),
                    messages[1],
                ]
            else:
                raise BudgetExhausted(
                    "mandatory prompt and minimum completion exceed remaining budget"
                )
        loop.tracer.record_event(
            "admission",
            state=loop.fsm.current_state,
            data={
                **({"guidance": loop.guidance_view.metadata()} if guided else {}),
                "estimate": projected,
                "transport_reserve": overhead,
                "step": budget.steps_used + 1,
                "future_steps": future,
                "elapsed_remaining": left,
                "check_seconds": check_seconds,
                "estimated_cycle_tokens": expected * future,
                "payload_digest": digest(
                    json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                ),
                "completion_cap": cap,
                "reserve": reserve,
                "risk": risk(budget),
                "tools": estimate(payload.get("tools", [])),
                "issue": estimate(loop.issue_text),
                "map": estimate(loop.repo_map) if include_map else 0,
                "notes": estimate(
                    loop.guidance_view.body if guided else loop.notes.summary(loop.revision)
                ),
                "history": estimate([m.content for m in messages[2:]]),
            },
        )
        return messages, projected, cap
