import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from repopilot.context.notes import Notebook
from repopilot.exceptions import BudgetExhausted, ModelError
from repopilot.llm.client import LLMClient
from repopilot.models import (
    AgentState,
    BudgetConfig,
    HarnessConfig,
    Message,
    MessageRole,
    ModelConfig,
)
from repopilot.orchestrator.budget import BudgetManager
from repopilot.orchestrator.progress import Progress, risk
from repopilot.orchestrator.state_machine import AgentFSM


def test_stall():
    progress = Progress("divide")
    e = Notebook().add("PATCH", "read_file_lines", "rev", {}, "divide(x,y)")
    assert progress.observe([e]) == "continue"
    assert [progress.observe([e]) for _ in range(6)] == [
        "continue",
        "continue",
        "checkpoint",
        "checkpoint",
        "checkpoint",
        "stop",
    ]
    progress.observe([e], True)
    assert progress.idle == 0


def test_ticket():
    fsm = AgentFSM(HarnessConfig(harness_revision="v2"), Mock())
    p = Progress("divide")
    fsm.transition(AgentState.EXPLORE)
    assert not fsm.can_transition_to(AgentState.PATCH)
    fsm.transition(AgentState.REPRODUCE)
    assert fsm.record_reproduction_attempt("id", 1, "specific issue")
    fsm.transition(AgentState.PATCH)
    assert not fsm.can_transition_to(AgentState.EXPLORE)
    assert p.ticket("where is divide?")
    fsm.resume_state = fsm.current_state
    fsm.transition(AgentState.EXPLORE)
    fsm.transition(AgentState.PATCH)
    assert not fsm.resume_state
    p.remaining = 0
    assert not p.ticket("WHERE is divide?")
    assert p.ticket("What about modulo?")
    p.remaining = 0
    assert not p.ticket("A third attempt?")


@pytest.mark.parametrize(
    "cfg", [BudgetConfig(), BudgetConfig(max_steps=80, max_total_tokens=1000000)]
)
def test_admission(cfg):
    b = BudgetManager(cfg)
    p = Progress("divide")
    loop = SimpleNamespace(
        budget=b,
        llm=None,
        config=HarnessConfig(),
        fsm=SimpleNamespace(current_state=AgentState.EXPLORE),
        tracer=Mock(),
        notes=Notebook(),
        issue_text="divide",
        revision="base",
    )
    msg = Message(role=MessageRole.USER, content="divide")
    huge = msg.model_copy(update={"content": "x" * 90000})
    messages, estimate, cap = p.admit(loop, [msg, msg, huge], [])
    assert len(messages) == 2 and estimate + cap <= cfg.max_step_tokens
    with pytest.raises(BudgetExhausted):
        p.admit(loop, [huge, msg], [])
    b.consume_tokens(int(cfg.max_total_tokens * 0.81), 0)
    assert risk(b)
    loop.budget = BudgetManager(BudgetConfig(max_step_tokens=256))
    with pytest.raises(BudgetExhausted):
        p.admit(loop, [msg.model_copy(update={"content": "a" * 900}), msg], [])


async def test_402():
    seen = []

    def send(request):
        seen.append(request)
        return httpx.Response(402)

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as http:
        client = LLMClient(ModelConfig(provider="vercel"), http_client=http)
        client.campaign_stop = asyncio.Event()
        client.completion_cap = 567
        assert client.build_payload([], [])["max_tokens"] == 567
        for _ in range(2):
            with pytest.raises(ModelError, match="402"):
                await client.chat([])
        assert len(seen) == 1 and client.campaign_stop.is_set()


def test_noisy_stall():
    p = Progress("divide")
    notes = Notebook()
    actions = [
        p.observe([notes.add("PATCH", "check_example", "base", {}, f"failure in {i}.12s")])
        for i in range(9)
    ]
    assert actions[3] == "checkpoint" and actions[6] == "stop"
    assert (
        p.observe([notes.add("PATCH", "check_example", "base", {}, "new assertion")]) == "continue"
    )


@pytest.mark.parametrize("steps", [40, 80])
async def test_final_cycle_reservation(steps):
    p = Progress("divide")
    b = BudgetManager(BudgetConfig(max_steps=steps))
    loop = SimpleNamespace(
        budget=b,
        llm=None,
        fsm=SimpleNamespace(current_state=AgentState.EXPLORE),
        baseline=SimpleNamespace(duration_ms=5000),
        deadline=asyncio.get_running_loop().time() + 2,
    )
    with pytest.raises(BudgetExhausted, match="time"):
        p.admit(loop, [], [])
    for _ in range(steps - 1):
        b.consume_step()
    with pytest.raises(BudgetExhausted, match="steps"):
        p.admit(loop, [], [])


async def test_admitted_payload(monkeypatch):
    import json

    from repopilot.orchestrator.agent_loop import AgentLoop
    from repopilot.orchestrator.progress import estimate

    captured = []

    def send(req):
        captured.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as http:
        client = LLMClient(ModelConfig(), http_client=http)
        cfg = HarnessConfig(harness_revision="v2", budget={"max_step_tokens": 1400})
        loop = AgentLoop(cfg, None, "divide", llm=client)
        loop.available_tools = lambda: []
        loop.build_messages = lambda: [Message(role="user", content="divide")]
        from repopilot.orchestrator.agent_loop import _RunStopped

        with pytest.raises(_RunStopped, match="usage_unknown"):
            await loop._dispatch_step()
        assert captured == [loop.progress.payload]
        assert estimate(captured[0]) + client.completion_cap <= 1400
        assert loop.budget.tokens_consumed == estimate(captured[0]) + client.completion_cap
