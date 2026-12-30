"""V3 rollout boundaries and investigation contracts."""

import pytest

from repopilot.models import HarnessConfig
from repopilot.telemetry.storage import manifest


def guided(**kwargs):
    return HarnessConfig(harness_revision="v2", investigation_mode="guided", **kwargs)


def test_identity_and_compatibility():
    old = HarnessConfig(harness_revision="v2")
    explicit = HarnessConfig(harness_revision="v2", investigation_mode="classic")
    assert old.model_dump_json() == explicit.model_dump_json()
    assert "investigation_mode" not in old.model_dump()
    current = guided()
    current.validate_revision("full")
    assert current.v2 and current.release == "v3"
    assert HarnessConfig.model_validate_json(current.model_dump_json()).guided
    info = manifest(current, "full")
    assert info["engine"] == "v2" and info["revision"] == "v3"
    assert info["configuration_hash"] != manifest(old, "full")["configuration_hash"]


@pytest.mark.parametrize(
    "cfg,profile",
    [
        (guided(), "custom"),
        (guided(), "governance"),
        (guided(verification={"mode": "contextual"}), "full"),
        (HarnessConfig(investigation_mode="guided"), "full"),
    ],
)
def test_invalid_combinations(cfg, profile):
    with pytest.raises(ValueError, match="Guided"):
        cfg.validate_revision(profile)


SCRIPT = "import pkg\nassert pkg.run(1), 'regular case'\nassert pkg.run(0), 'wrong result'"


def test_shorthand():
    from repopilot.verification.common.examples import (
        EXAMPLE,
        Example,
        guided_example,
        guided_schema,
    )

    example = guided_example({"script": SCRIPT}, "p")
    assert example.key == Example(SCRIPT, "AssertionError: wrong result", "p").key
    assert EXAMPLE.parameters[1].required
    assert not guided_schema(EXAMPLE).parameters[1].required
    explicit = {"script": "import pkg\npkg.run()", "expected_error": "ValueError: exact"}
    assert guided_example(explicit, "p").expected_error == explicit["expected_error"]


@pytest.mark.parametrize(
    "args",
    [{"script": SCRIPT, "expected_error": x} for x in ("", "AssertionError", None)]
    + [
        {"script": text}
        for text in (
            SCRIPT.replace("wrong result", "regular case"),
            SCRIPT + " + str(1)",
            SCRIPT + "\nprint(1)",
            SCRIPT.replace("wrong result", "line\\nline"),
            "assert (",
            "x" * 24001,
            "",
            SCRIPT.replace("wrong result", "bad "),
        )
    ],
)
def test_reject_shorthand(args):
    from repopilot.verification.common.examples import guided_example

    with pytest.raises((ValueError, SyntaxError)):
        guided_example(args, "p")


def test_intervals_and_window():
    from repopilot.context.guidance import Investigation
    from repopilot.context.notes import Notebook

    view = Investigation()
    notes = Notebook()

    def read(a, b, ok=True, rev="r", path="p"):
        item = notes.add("PATCH", "read_file_lines", rev, {}, "ok")
        view.record(item, ok, dict(path=path, start_line=a, end_line=b), {})

    read(1, 10)
    read(7, 12)
    read(2, 4)
    read(2, 4)
    read(15, 24)
    read(1, 10, False)
    read(1, 10, rev="new")
    read(1, 10, path="other")
    read(None, None)
    assert view.activity("r")["previously_returned"] == 10
    assert view.activity("r")["read_lines"] == 42
    assert view.activity("new")["previously_returned"] == 0
    for i in range(12):
        item = notes.add("EXPLORE", "grep_search", "r", {}, "result")
        view.record(item, True, {}, {"path": str(i % 2), "pattern": "x"})
    assert view.activity("r")["repeated_searches"] == 10
    assert view.activity("r")["read_lines"] == 0


def test_progress_unchanged():
    from repopilot.context.guidance import Investigation
    from repopilot.context.notes import Notebook
    from repopilot.orchestrator.progress import Progress

    item = Notebook().add("PATCH", "read_file_lines", "r", {}, "divide(x)")
    view = Investigation()
    a, b = Progress("divide"), Progress("divide")
    for _ in range(8):
        view.record(item, True, dict(path="p", start_line=1, end_line=3), {})
        assert a.observe([item]) == b.observe([item])


def test_optional_suggestions():
    from repopilot.context.guidance import Investigation, Observation, suggestion

    view = Investigation()
    assert "run_example" in suggestion("EXPLORE", False, False)
    assert "reported input" in suggestion("REPRODUCE", False, False)
    assert "reversible" in suggestion("PATCH", False, False)
    assert "check_example" in suggestion("PATCH", True, False)
    view.recent.append(Observation("check_example", True, "rev", "case"))
    assert view.checked("rev", "case")
    assert not view.checked("rev", "replacement")
    assert not view.checked("new", "case")
    assert "signal_patch_complete" in suggestion("PATCH", True, True)
    assert not suggestion("VERIFY", True, False)


def test_note_lifecycle():
    import json

    from repopilot.context.guidance import Investigation
    from repopilot.context.notes import Notebook

    notes = Notebook(guided=True, limit=6)
    view = Investigation()

    def add(path, **kwargs):
        e = notes.add("EXPLORE", "read_file_lines", "rev", {"path": path, **kwargs}, "text")
        view.record(e, True, {}, {})
        return e.key

    key = add("src/core.py")
    assert "src/core.py" in view.view(notes, "rev", None).body
    assert key == add("src/core.py", hypothesis="check operator")
    add("src/core.py")
    for i in range(4):
        add(f"new{i}.py")
    assert "check operator" in view.view(notes, "rev", None).body
    historical = view.view(notes, "next", None).body
    assert "historical" in historical and "check operator" not in historical
    add("src/core.py", hypothesis="")
    assert "unconfirmed" not in json.loads(view.view(notes, "rev", None).body)
    for i in range(8):
        add("a\n" * 60 + str(i), next_action="x" * 180, question="x" * 180)
    full = view.view(notes, "rev", None)
    assert key not in full.ids and not notes.retrieve(key, "rev")
    assert len(full.body) <= 1720 and "\n" not in full.body
    assert len(view.view(notes, "rev", None, True).body) <= 520


def test_renderer_fallback_and_secret(monkeypatch):
    from repopilot.orchestrator.agent_loop import AgentLoop

    agent = AgentLoop(guided(), None, "problem", llm=object())

    def fail(*args, **kwargs):
        raise ValueError("hidden secret")

    monkeypatch.setattr(agent.investigation, "view", fail)
    assert (
        agent._opening([]).content == "Resolve the issue described in the system prompt. Start now."
    )
    assert agent.guidance_view.level == "none"


async def test_vercel_contract():
    import json

    import httpx

    from repopilot.llm.client import LLMClient
    from repopilot.models import ModelConfig
    from repopilot.orchestrator.agent_loop import AgentLoop
    from repopilot.verification.common.examples import EXAMPLE, guided_schema

    sent = []

    def reply(request):
        sent.append(json.loads(request.content))
        message = {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "id1",
                    "type": "function",
                    "function": {
                        "name": "run_example",
                        "arguments": json.dumps({"script": SCRIPT}),
                    },
                }
            ],
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": message}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 15},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
        llm = LLMClient(ModelConfig(provider="vercel", api_key="test-only"), http_client=http)
        loop = AgentLoop(guided(), None, "issue", llm=llm)
        response = await llm.chat([loop._opening([])], [guided_schema(EXAMPLE)])
        assert response[0].tool_calls[0].arguments == {"script": SCRIPT}
        assert sent[0]["tools"][0]["function"]["parameters"]["required"] == ["script"]
        assert "Investigation data" in sent[0]["messages"][0]["content"]


def test_trimmed_admission_and_redacted_notes():
    from types import SimpleNamespace

    from repopilot.context.guidance import Feedback
    from repopilot.models import Message, MessageRole, ToolCall
    from repopilot.orchestrator.agent_loop import AgentLoop

    loop = AgentLoop(guided(budget={"max_step_tokens": 4096}), None, "issue", llm=object())
    loop.plan = SimpleNamespace(fingerprint="hash")
    loop.tracer.secrets = ("secret-sentinel",)
    loop.history = [
        Message(role=MessageRole.TOOL, tool_call_id="a", content="payload" + "x" * 30000)
    ]
    loop._observe(
        ToolCall(
            tool_name="read_file_lines", arguments={"path": "p", "hypothesis": "secret-sentinel"}
        ),
        loop.fsm.current_state,
    )
    loop.guidance_feedback = Feedback("invalid_example", "run_example", loop.revision, "", "a")
    opening = loop._opening(loop.history)
    assert "secret-sentinel" not in opening.content
    assert "redacted" in opening.content
    system = Message(role=MessageRole.SYSTEM, content="test")
    messages, _, _ = loop.progress.admit(loop, [system, opening, *loop.history], [])
    assert len(messages) == 2 and "omit expected_error" in messages[1].content
    assert loop.guidance_view.level == "compact"


def test_isolation_and_config_round_trip(tmp_path):
    import json
    from pathlib import Path

    from repopilot.benchmark import AblationRunner
    from repopilot.cli import build_config

    roots = set()
    for preset in ["vercel-minimax-m2.5", "codex-cli"]:
        cfg, profile = build_config(Path("configs/v3") / f"{preset}.yaml", profile="full")
        assert profile == "full" and cfg.guided and cfg.budget.max_steps == 16
        for _ in range(2):
            run = AblationRunner(
                Path("benchmarks/tasks/django_11099.jsonl"),
                profile,
                "test",
                tmp_path,
                base_config=cfg,
            )
            assert run.output_dir.relative_to(tmp_path).parts[0] == "v3"
            roots.add(run.output_dir)
            out = run.write_predictions({"django__django-11099": ""})
            assert json.loads(out.read_text())["model_name_or_path"].startswith("v3-")
    assert len(roots) == 4


def test_repeated_annotation_can_supersede_newer_evidence():
    from repopilot.context.guidance import Investigation
    from repopilot.context.notes import Notebook

    book = Notebook(guided=True)
    guide = Investigation()
    for path, hyp in [("a", "first"), ("b", "second"), ("a", "third")]:
        entry = book.add("EXPLORE", "read_file_lines", "r", dict(path=path, hypothesis=hyp), "body")
        guide.record(entry, True, dict(path=path, start_line=1, end_line=1), {})
    body = guide.view(book, "r", None).body
    assert "third" in body and "second" not in body and "body" in body
