"""Tests for repopilot.telemetry.tracer."""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from repopilot.models import AgentState, ExecutionTrace
from repopilot.telemetry.tracer import (
    EVENT_GOVERNANCE_BLOCK,
    EVENT_HOOK_RESULT,
    EVENT_LLM_CALL,
    EVENT_STATE_TRANSITION,
    EVENT_TOOL_CALL,
    EVENT_TOOL_RESULT,
    ExecutionTracer,
)

META = {
    "run_id": "run-123",
    "repo": "sample_repo",
    "issue": "divide(10, 0) raises ZeroDivisionError",
    "base_sha": "abc123",
    "model": "qwen/qwen3-coder",
    "harness_config": "full",
}


def fake_clock(times: list[float]) -> Callable[[], float]:
    """Return a clock that yields the given times in order."""
    it = iter(times)
    return lambda: next(it)


@pytest.fixture
def tracer() -> ExecutionTracer:
    return ExecutionTracer(**META)


def events(t: ExecutionTracer) -> list:
    return t.finalize(AgentState.COMPLETE).events


# --- Plan §4.3 tests ---


def test_tracer_init_creates_empty_trace(tracer: ExecutionTracer) -> None:
    trace = tracer.finalize(AgentState.INIT)
    assert trace.events == []
    assert trace.total_tokens == 0
    for key, value in META.items():
        assert getattr(trace, key) == value


def test_record_event_appends(tracer: ExecutionTracer) -> None:
    for i in range(3):
        tracer.record_event("custom", state=AgentState.EXPLORE, data={"i": i})
    evs = events(tracer)
    assert len(evs) == 3
    assert [e.data["i"] for e in evs] == [0, 1, 2]
    assert all(e.event_type == "custom" and e.state is AgentState.EXPLORE for e in evs)


def test_record_state_transition_captures_from_to(tracer: ExecutionTracer) -> None:
    tracer.record_state_transition(AgentState.INIT, AgentState.EXPLORE, reason="sandbox ready")
    (ev,) = events(tracer)
    assert ev.event_type == EVENT_STATE_TRANSITION
    assert ev.data == {"from_state": "INIT", "to_state": "EXPLORE", "reason": "sandbox ready"}
    assert ev.state is AgentState.EXPLORE


def test_record_tool_call_returns_unique_ids(tracer: ExecutionTracer) -> None:
    a = tracer.record_tool_call("grep_search", {"pattern": "divide"}, AgentState.EXPLORE)
    b = tracer.record_tool_call("grep_search", {"pattern": "divide"}, AgentState.EXPLORE)
    assert a != b
    assert len(a) == 36  # UUID4 string form
    evs = events(tracer)
    assert [e.event_type for e in evs] == [EVENT_TOOL_CALL, EVENT_TOOL_CALL]
    assert evs[0].data == {
        "correlation_id": a,
        "tool_name": "grep_search",
        "arguments": {"pattern": "divide"},
    }


def test_record_tool_result_links_to_call(tracer: ExecutionTracer) -> None:
    cid = tracer.record_tool_call("read_file_lines", {"path": "a.py"}, AgentState.REPRODUCE)
    tracer.record_tool_result(cid, "read_file_lines", success=True, output="1 | x = 1")
    call, result = events(tracer)
    assert result.event_type == EVENT_TOOL_RESULT
    assert result.data["correlation_id"] == call.data["correlation_id"] == cid
    assert result.data["success"] is True
    assert result.data["output"] == "1 | x = 1"
    assert result.data["governance_blocked"] is False
    assert "unmatched_call" not in result.data
    # The result inherits the call's state.
    assert result.state is AgentState.REPRODUCE


def test_record_llm_call_tracks_tokens(tracer: ExecutionTracer) -> None:
    tracer.record_llm_call(100, 20, 1500.0, AgentState.EXPLORE)
    tracer.record_llm_call(300, 80, 900.0, AgentState.PATCH)
    assert tracer.get_total_tokens() == 500
    first = events(tracer)[0]
    assert first.event_type == EVENT_LLM_CALL
    assert (first.tokens_prompt, first.tokens_completion, first.duration_ms) == (100, 20, 1500.0)


def test_record_initial_llm_request_captures_body_and_stable_hash(
    tracer: ExecutionTracer,
) -> None:
    payload = {
        "model": "example/model",
        "temperature": 0,
        "messages": [{"role": "system", "content": "same prompt"}],
        "tools": [{"type": "function", "function": {"name": "read_file"}}],
    }
    tracer.record_initial_llm_request("https://gateway.example/v1/chat/completions", payload)
    trace = tracer.finalize(AgentState.COMPLETE)

    expected_request = {
        "endpoint": "https://gateway.example/v1/chat/completions",
        "payload": payload,
    }
    canonical = json.dumps(
        expected_request, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    message_canonical = json.dumps(
        payload["messages"], sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    assert trace.initial_llm_request == expected_request
    assert trace.initial_llm_request_sha256 == hashlib.sha256(canonical).hexdigest()
    assert trace.initial_messages_sha256 == hashlib.sha256(message_canonical).hexdigest()


def test_initial_llm_request_keeps_first_snapshot(tracer: ExecutionTracer) -> None:
    tracer.record_initial_llm_request("https://gateway.example/first", {"messages": []})
    tracer.record_initial_llm_request("https://gateway.example/second", {"messages": ["later"]})
    trace = tracer.finalize(AgentState.COMPLETE)

    assert trace.initial_llm_request == {
        "endpoint": "https://gateway.example/first",
        "payload": {"messages": []},
    }


def test_record_governance_block_captures_path(tracer: ExecutionTracer) -> None:
    tracer.record_governance_block(
        "edit_file", "tests/test_math_ops.py", "protected test file", AgentState.PATCH
    )
    (ev,) = events(tracer)
    assert ev.event_type == EVENT_GOVERNANCE_BLOCK
    assert ev.data["target_path"] == "tests/test_math_ops.py"
    assert ev.data["reason"] == "protected test file"
    assert ev.data["tool_name"] == "edit_file"
    assert ev.state is AgentState.PATCH


def test_finalize_computes_totals() -> None:
    t = ExecutionTracer(**META, clock=fake_clock([10.0, 12.5]))
    t.record_llm_call(1000, 200, 50.0, AgentState.EXPLORE)
    t.record_tool_call("grep_search", {}, AgentState.EXPLORE)
    t.record_llm_call(2000, 300, 70.0, AgentState.PATCH)
    trace = t.finalize(AgentState.COMPLETE, patch_diff="diff --git a b", resolved=True)
    assert isinstance(trace, ExecutionTrace)
    assert trace.total_tokens == 3500
    assert trace.final_state is AgentState.COMPLETE
    assert trace.patch_diff == "diff --git a b"
    assert trace.resolved is True
    assert trace.total_duration_ms == pytest.approx(2500.0)
    assert len(trace.events) == 3
    assert t.is_finalized


def test_save_to_file_writes_valid_json(tmp_path: Path, tracer: ExecutionTracer) -> None:
    tracer.record_state_transition(AgentState.INIT, AgentState.EXPLORE)
    tracer.record_llm_call(10, 5, 1.0, AgentState.EXPLORE)
    tracer.finalize(AgentState.FAILED)
    out = tmp_path / "nested" / "dir" / "trace_run-123.json"
    tracer.save_to_file(out)
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["run_id"] == "run-123"
    assert data["final_state"] == "FAILED"
    assert data["total_tokens"] == 15
    assert [e["event_type"] for e in data["events"]] == [EVENT_STATE_TRANSITION, EVENT_LLM_CALL]
    # Round-trips back into the model.
    assert ExecutionTrace.model_validate(data).events[1].tokens_prompt == 10


def test_tracer_is_thread_safe(tracer: ExecutionTracer) -> None:
    barrier = threading.Barrier(10)

    def worker(n: int) -> None:
        barrier.wait()
        for i in range(100):
            tracer.record_event("tick", data={"thread": n, "i": i}, tokens_prompt=1)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(10)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    evs = events(tracer)
    assert len(evs) == 1000
    assert tracer.get_total_tokens() == 1000
    # Every (thread, i) pair is present exactly once.
    assert {(e.data["thread"], e.data["i"]) for e in evs} == {
        (n, i) for n in range(10) for i in range(100)
    }


# --- Additional behavior ---


def test_record_hook_result_captures_fields(tracer: ExecutionTracer) -> None:
    tracer.record_hook_result("syntax_check", False, "line 3: invalid syntax", AgentState.PATCH)
    (ev,) = events(tracer)
    assert ev.event_type == EVENT_HOOK_RESULT
    assert ev.data == {
        "hook_name": "syntax_check",
        "passed": False,
        "output": "line 3: invalid syntax",
    }


def test_tool_result_with_unknown_id_is_flagged(tracer: ExecutionTracer) -> None:
    tracer.record_tool_result("no-such-id", "edit_file", success=False, output="", error="boom")
    (ev,) = events(tracer)
    assert ev.state is None
    assert ev.data["unmatched_call"] is True
    assert ev.data["error"] == "boom"


def test_tool_result_records_governance_block_flag(tracer: ExecutionTracer) -> None:
    cid = tracer.record_tool_call("edit_file", {"path": "tests/t.py"}, AgentState.PATCH)
    tracer.record_tool_result(
        cid,
        "edit_file",
        success=False,
        output="",
        error="GOVERNANCE_VIOLATION",
        governance_blocked=True,
    )
    assert events(tracer)[1].data["governance_blocked"] is True


def test_event_data_is_copied(tracer: ExecutionTracer) -> None:
    payload = {"k": 1}
    args = {"path": "a.py"}
    tracer.record_event("custom", data=payload)
    tracer.record_tool_call("read_file_lines", args, AgentState.EXPLORE)
    payload["k"] = 2
    args["path"] = "changed.py"
    evs = events(tracer)
    assert evs[0].data == {"k": 1}
    assert evs[1].data["arguments"] == {"path": "a.py"}


def test_returned_trace_is_independent_of_tracer(tracer: ExecutionTracer) -> None:
    tracer.record_event("a")
    trace = tracer.finalize(AgentState.COMPLETE)
    trace.events.clear()
    tracer.record_event("b")
    assert [e.event_type for e in tracer.finalize(AgentState.COMPLETE).events] == ["a", "b"]


def test_save_before_finalize_writes_snapshot(tmp_path: Path, tracer: ExecutionTracer) -> None:
    tracer.record_llm_call(7, 3, 1.0, AgentState.EXPLORE)
    out = tmp_path / "partial.json"
    tracer.save_to_file(out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert not tracer.is_finalized
    assert data["final_state"] == "INIT"
    assert data["total_tokens"] == 10
    assert len(data["events"]) == 1


def test_event_timestamps_are_ordered_and_utc(tracer: ExecutionTracer) -> None:
    for _ in range(5):
        tracer.record_event("x")
    stamps = [e.timestamp for e in events(tracer)]
    assert stamps == sorted(stamps)
    assert all(s.tzinfo is not None for s in stamps)


def test_listener_receives_events(tracer: ExecutionTracer) -> None:
    seen: list[str] = []
    tracer.add_listener(lambda e: seen.append(e.event_type))
    tracer.record_state_transition(AgentState.INIT, AgentState.EXPLORE)
    tracer.record_llm_call(1, 1, 1.0, AgentState.EXPLORE)
    assert seen == [EVENT_STATE_TRANSITION, EVENT_LLM_CALL]


def test_failing_listener_is_removed_without_breaking_the_run(tracer: ExecutionTracer) -> None:
    calls: list[int] = []

    def broken(_event: object) -> None:
        calls.append(1)
        raise RuntimeError("display crashed")

    tracer.add_listener(broken)
    tracer.record_event("a")
    tracer.record_event("b")  # The broken listener is gone; recording still works.
    assert calls == [1]
    assert [e.event_type for e in events(tracer)] == ["a", "b"]
