import pytest

from repopilot.models import HarnessConfig


def refined():
    return HarnessConfig(harness_revision="v2", investigation_mode="guided", guidance_version=2)


def test_versions():
    cfg = refined()
    cfg.validate_revision("full")
    assert cfg.release == "v3.1"
    assert HarnessConfig.model_validate_json(cfg.model_dump_json()).refined
    assert "guidance_version" not in HarnessConfig().model_dump()
    with pytest.raises(ValueError):
        HarnessConfig(guidance_version=2).validate_revision("full")
    with pytest.raises(ValueError):
        cfg.validate_revision("custom")


def test_frequency_oracle():
    from collections import Counter
    from random import Random

    from repopilot.context.guidance import Investigation
    from repopilot.context.notes import Notebook

    rng = Random(123)
    v = Investigation(True)
    history = []
    b = Notebook()
    for i in range(250):
        key = rng.choice(["a1", "a2", "b1"])
        a = rng.randint(1, 100)
        z = a + rng.randrange(50)
        ok = i % 7 != 0
        meta = dict(path=key[0], start_line=a, end_line=z, snapshot=key)
        v.record(b.add("PATCH", "read_file_lines", str(i), {}, "x"), ok, meta, {})
        history.append([(key, x) for x in range(a, z + 1)] if ok else [])
        freq = Counter(x for group in history[-12:] for x in group)
        actual = v.activity(str(i))
        assert actual["read_lines"] == freq.total()
        assert actual["previously_returned"] == sum(n - 1 for n in freq.values())
    v.record(b.entries[-1], True, {}, {})
    assert v.activity("")["unknown"] == 1


def test_primary_survives_local_findings_and_conflicting_batch():
    from repopilot.context.notes import Notebook

    n = Notebook(guided=True, refined=True, limit=2)
    n.propose("settings explain symptom")
    n.propose("settings explain symptom")
    n.finish_turn(1, "base", "")
    first = n.primary
    for i in range(8):
        n.add("PATCH", "read_file_lines", "new", {"hypothesis": str(i)}, str(i))
    assert {x.hypothesis for x in n.notes.values()} == {"6", "7"}
    for x in ["A", "B", None, 42, "z" * 321]:
        n.propose(x)
    n.finish_turn(2, "new", "c")
    assert n.conflict and n.primary == first
    n.finish_turn(3, "new", "c")
    assert n.primary == first and not n.conflict
    n.propose("revised")
    n.finish_turn(4, "new", "c")
    assert n.primary.text == "revised" and n.previous == first
    n.propose("")
    n.finish_turn(5, "new", "c")
    assert n.primary is None


def test_plain_view_limits_and_decisions():
    from repopilot.context.guidance import Investigation
    from repopilot.context.notes import Notebook

    n = Notebook(refined=True, guided=True)
    v = Investigation(True)
    for a, z in [(1, 100), (51, 150), (101, 200), (1, 100)]:
        args = {"path": "a.py", "start_line": a, "next_action": "REPEAT THIS"}
        e = n.add("EXPLORE", "read_file_lines", "r", args, "ok")
        v.record(e, True, dict(path="a.py", start_line=a, end_line=z, snapshot="s"), args)

    def render(compact=False):
        return v.summary(
            n,
            "r",
            "",
            None,
            tools={"run_example"},
            candidate=False,
            reserved=False,
            compact=compact,
        )

    full = render()
    assert "200 of 400" in full.body and "100 repeated" in full.body
    assert full.metadata()["activity"]["read_lines"] == 400
    assert "REPEAT THIS" not in full.body and full.action == "reproduce"
    assert len(full.body) <= 1720 and len(render(True).body) <= 520
    assert v.decision("c", "r", False, {"edit_file"}, False)[1] == "edit"
    assert v.decision("c", "r", True, {"check_example"}, True)[1] == "reserved"
    assert v.decision("c", "r", True, set(), False)[1] == "inspect"
    v.last_check = ("r", "c", True)
    assert v.decision("new", "r", True, {"check_example"}, False)[1] == "check"


def test_refined_request_survives_trimming_and_redaction():
    from types import SimpleNamespace

    from repopilot.context.guidance import Feedback
    from repopilot.models import Message, MessageRole, ToolCall
    from repopilot.orchestrator.agent_loop import AgentLoop

    loop = AgentLoop(refined(), None, "issue", llm=object())
    loop.plan = SimpleNamespace(fingerprint="plan")
    loop.tracer.secrets = ("test-sentinel",)
    loop.available_tools = lambda: [SimpleNamespace(name="run_example")]
    loop.history = [Message(role=MessageRole.TOOL, tool_call_id="a", content="x" * 99000)]
    loop._observe(
        ToolCall(
            tool_name="read_file_lines",
            arguments={"path": "test-sentinel", "issue_hypothesis": "test-sentinel"},
        ),
        loop.fsm.current_state,
    )
    loop.notes.finish_turn(1, loop.revision, "")
    loop.guidance_feedback = Feedback("invalid_example", "run_example", loop.revision, "", "a")
    system = Message(role=MessageRole.SYSTEM, content="test")
    messages, _, _ = loop.progress.admit(
        loop, [system, loop._opening(loop.history), *loop.history], []
    )
    assert len(messages) == 2 and loop.guidance_view.level == "compact"
    assert (
        "test-sentinel" not in messages[1].content and "omit expected_error" in messages[1].content
    )
    assert loop.guidance_view.metadata()["action"] == "recover"


def test_refined_vercel_tool_contract():
    from types import SimpleNamespace

    from repopilot.llm.client import LLMClient
    from repopilot.models import AgentState
    from repopilot.orchestrator.agent_loop import AgentLoop

    loop = AgentLoop(refined(), None, "issue", llm=object())
    loop.router = SimpleNamespace(get_available_tools=lambda: [])
    loop.fsm.transition(AgentState.EXPLORE)
    from repopilot.models import ModelConfig

    client = LLMClient(ModelConfig(provider="vercel", api_key="test"), http_client=object())
    tools = client.format_tools_for_model(loop.available_tools())
    schema = next(
        x["function"]["parameters"] for x in tools if x["function"]["name"] == "run_example"
    )
    assert "issue_hypothesis" in schema["properties"]
    assert "next_action" not in schema["properties"]
    assert schema["required"] == ["script"]
