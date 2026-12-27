import asyncio
import json
from unittest.mock import Mock

import httpx
import pytest

from repopilot.exceptions import ModelError
from repopilot.llm.client import LLMClient
from repopilot.orchestrator.budget import BudgetManager
from repopilot.orchestrator.progress import Progress
from repopilot.verification.contextual.packet import build, parse, serialize
from repopilot.verification.contextual.reviewer import ask
from tests.orchestrator.test_contextual_review import make_loop, snapshot


def response(packet, method="strengthen_example"):
    return dict(
        schema_version=1,
        packet_id=packet["packet_id"],
        assessments=[
            dict(
                finding_id=f,
                interpretation="evidence_link",
                suggestion=method,
                support=["e0", "e1", "e3", item["refs"][0]],
                counterevidence=[],
                summary="Need proof.",
            )
            for f, item in packet["findings"].items()
        ],
    )


def setup(**kw):
    loop = make_loop("Use parse(0) and parse(2)", **kw)
    loop.budget = BudgetManager(loop.config.budget)
    loop.progress = Progress(loop.issue_text)
    loop.tracer = Mock(secrets=("private-value",))
    return loop, build(snapshot(loop, ["parse(0)"]))


@pytest.mark.parametrize(
    "bad",
    [
        "extra",
        "unknown",
        "duplicate",
        "wrong",
        "fake",
        "unsafe",
        "size",
        "nan",
        "tool",
        "cross",
        "missing",
        "empty",
        "action",
    ],
)
def test_invalid(bad):
    loop, _ = setup()
    packet = build(snapshot(loop, ["parse(0)", "parse(2)"]))
    obj = response(packet)
    assert parse(serialize(obj), packet)
    entry = obj["assessments"][0]
    if bad == "extra":
        entry["tool_calls"] = []
    if bad == "wrong":
        obj["packet_id"] = "swapped"
    if bad == "unknown":
        entry["interpretation"] = "auto_pass"
    if bad == "empty":
        entry["support"] = []
    if bad == "fake":
        entry["support"] = ["bogus"]
    if bad == "cross":
        entry["support"][-1] = "e5"
    if bad == "missing":
        obj["assessments"].pop()
    if bad == "unsafe":
        entry["summary"] = "private-value"
    if bad == "action":
        entry["suggestion"] = "request_review"
    raw = serialize(obj)
    if bad == "size":
        raw += " " * 8192
    if bad == "duplicate":
        raw = '{"packet_id":"x",' + raw[1:]
    if bad == "nan":
        raw = raw.replace('"schema_version":1', '"schema_version":NaN')
    if bad == "tool":
        raw += "<tool_call>run_command</tool_call>"
    with pytest.raises(ValueError):
        parse(raw, packet, loop.tracer.secrets)


@pytest.mark.parametrize(
    "bad",
    ["private-value", '{"headers":{"Authorization":"Bearer abctoken"}}', "[redacted]", "x" * 25000],
)
def test_privacy(bad):
    loop, _ = setup()
    loop.example.script += bad
    assert build(snapshot(loop, ["parse(0)"]), loop.tracer.secrets) is None


@pytest.mark.parametrize(
    "kind",
    [
        "ok",
        "bad",
        "action",
        "missing",
        "402",
        "503",
        "paused",
        "budget",
        "timeout",
        "cancel",
        "overrun",
        "deadline",
    ],
)
async def test_http(kind):
    loop, packet = setup()
    events = []
    calls = []

    def emit(name, **data):
        events.append((name, data))

    async def send(req):
        body = json.loads(req.content)
        calls.append(body)
        assert "tools" not in body and "tool_choice" not in body
        assert len(body["messages"]) == 2
        assert body.get("max_tokens", body.get("max_completion_tokens")) == 1024
        assert "private-value" not in req.content.decode()
        if kind in ("402", "503"):
            return httpx.Response(int(kind), text="private-value")
        if kind == "timeout":
            raise TimeoutError()
        if kind == "cancel":
            raise asyncio.CancelledError()
        msg = dict(content="private-value" if kind == "bad" else serialize(response(packet)))
        if kind == "action":
            msg["tool_calls"] = [{}]
        usage = dict(prompt_tokens=100, completion_tokens=1025 if kind == "overrun" else 10)
        return httpx.Response(
            200, json=dict(choices=[dict(message=msg)], usage=None if kind == "missing" else usage)
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as session:
        loop.llm = LLMClient(loop.config.model, http_client=session)
        stop = loop.llm.campaign_stop = asyncio.Event()
        if kind == "paused":
            stop.set()
        if kind == "budget":
            loop.budget.config.max_step_tokens = 256
        if kind == "deadline":
            loop.deadline = asyncio.get_running_loop().time() + 0.1
        if kind in ("missing", "402", "503", "timeout", "cancel", "overrun"):
            with pytest.raises(asyncio.CancelledError if kind == "cancel" else ModelError):
                await ask(loop, packet, emit)
            assert stop.is_set() and loop.budget.tokens_consumed >= 110
        else:
            result = await ask(loop, packet, emit)
            if kind in ("paused", "budget", "deadline"):
                assert not calls and loop.budget.steps_used == 0 and not result.dispatched
                return
            assert bool(result.answer) == (kind == "ok")
            assert loop.budget.tokens_consumed == 110
        assert "private-value" not in str(events)
        assert len(calls) == loop.tracer.record_event.call_count == loop.budget.steps_used == 1


async def test_codex(monkeypatch):
    from repopilot.llm.codex import CodexCLI, _message

    loop, packet = setup(model={"provider": "codex_cli"})

    async def complete(self, payload, tools):
        assert tools == [] and "tools" not in payload
        self.metadata = dict(input_tokens=9300, output_tokens=201)
        return (
            _message(serialize(dict(content=serialize(response(packet)))), payload, tools),
            9300,
            201,
        )

    monkeypatch.setattr(CodexCLI, "complete", complete)
    loop.llm = LLMClient(loop.config.model)
    events = Mock()
    assert (await ask(loop, packet, events)).answer
    assert events.call_args_list[0].kwargs["overhead"] == 10000
    assert loop.budget.tokens_consumed == 9501
