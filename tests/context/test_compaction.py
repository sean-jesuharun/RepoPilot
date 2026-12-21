"""Tests for repopilot.context.compaction.

The pytest and traceback fixtures in ``fixtures/`` are real output captured from the
sandbox image (pytest 9.2.0, Python 3.11) running a small project at /workspace/proj.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from repopilot.context.compaction import OutputCompactor, format_tool_message
from repopilot.models import Message, MessageRole, ToolResult

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / f"{name}.txt").read_text(encoding="utf-8")


@pytest.fixture
def compactor() -> OutputCompactor:
    return OutputCompactor(roots=["/workspace/proj"])


# --- compact_pytest_output (plan §11.2) ---


def test_compact_pytest_extracts_summary_line(compactor: OutputCompactor) -> None:
    out = compactor.compact_pytest_output(fixture("default"))
    assert out.splitlines()[0] == "pytest: 2 failed, 2 passed in 0.03s"


def test_compact_pytest_includes_failure_details(compactor: OutputCompactor) -> None:
    out = compactor.compact_pytest_output(fixture("default"))
    assert out == (
        "pytest: 2 failed, 2 passed in 0.03s\n"
        "FAILED test_divide_by_zero_raises_custom\n"
        "  at src/calc/ops.py:6: ZeroDivisionError\n"
        "  E ZeroDivisionError: division by zero\n"
        "FAILED test_divide_result_type\n"
        "  at tests/test_ops.py:20: AssertionError\n"
        "  E AssertionError: expected integer division, got 3.5\n"
        "  E assert 3.5 == 3\n"
        "Failing tests:\n"
        "  FAILED tests/test_ops.py::test_divide_by_zero_raises_custom\n"
        "  FAILED tests/test_ops.py::test_divide_result_type"
    )


def test_compact_pytest_strips_passing_tests(compactor: OutputCompactor) -> None:
    raw = fixture("v")
    assert "PASSED" in raw
    out = compactor.compact_pytest_output(raw)
    assert "PASSED" not in out
    assert "test_divide_ok" not in out
    assert len(out) < len(raw) / 2


def test_compact_pytest_same_result_for_all_verbosities(compactor: OutputCompactor) -> None:
    def body(name: str) -> list[str]:
        return compactor.compact_pytest_output(fixture(name)).splitlines()[1:]

    assert body("default") == body("q") == body("v")


def test_compact_pytest_collection_error(compactor: OutputCompactor) -> None:
    out = compactor.compact_pytest_output(fixture("collect_error"))
    assert out == (
        "pytest: 1 error in 0.11s\n"
        "ERROR collecting tests/test_broken.py\n"
        "  at tests/test_broken.py:1: in <module>\n"
        "  E ImportError: cannot import name 'does_not_exist' from 'calc.ops' "
        "(tests/../src/calc/ops.py)\n"
        "Failing tests:\n"
        "  ERROR tests/test_broken.py"
    )


def test_compact_pytest_all_passing(compactor: OutputCompactor) -> None:
    assert compactor.compact_pytest_output(fixture("all_pass")) == (
        "pytest: 2 passed, 2 deselected in 0.01s"
    )


def test_compact_pytest_non_pytest_falls_back(compactor: OutputCompactor) -> None:
    assert compactor.compact_pytest_output("hello world") == "hello world"
    assert not compactor.is_pytest_output("hello world")
    assert compactor.is_pytest_output(fixture("q"))


def test_compact_pytest_respects_max_chars(compactor: OutputCompactor) -> None:
    sections = "".join(
        f"_____ test_case_{i} _____\n\n    def test_case_{i}():\n>       assert f({i}) == {i}\n"
        f"E       AssertionError: assert {i + 1} == {i}\n\n"
        f"tests/test_many.py:{i * 3}: AssertionError\n"
        for i in range(60)
    )
    short = "".join(
        f"FAILED tests/test_many.py::test_case_{i} - AssertionError\n" for i in range(60)
    )
    raw = (
        "=== FAILURES ===\n"
        + sections
        + "=== short test summary info ===\n"
        + short
        + "=== 60 failed in 1.20s ===\n"
    )
    out = compactor.compact_pytest_output(raw, max_chars=3000)
    assert len(out) <= 3000
    assert out.startswith("pytest: 60 failed in 1.20s\nFAILED test_case_0\n")
    assert "more failure details omitted)" in out
    assert out.endswith("FAILED tests/test_many.py::test_case_59")


# --- compact_traceback (plan §11.2) ---

DEEP_TRACEBACK = (
    "Traceback (most recent call last):\n"
    + "".join(
        f'  File "/home/user/project/src/mod{i}.py", line {10 + i}, in func{i}\n'
        f"    return func{i + 1}()\n"
        f"           ^^^^^^^^^^^\n"
        for i in range(10)
    )
    + "ValueError: <object at 0x7f1234ab> is not valid\n"
)


def test_compact_traceback_keeps_last_n_frames() -> None:
    out = OutputCompactor(roots=["/home/user/project"]).compact_traceback(
        DEEP_TRACEBACK, max_frames=3
    )
    assert out.splitlines() == [
        "Traceback (most recent call last):",
        "  [... 7 earlier frames omitted ...]",
        '  File "src/mod7.py", line 17, in func7',
        "    return func8()",
        '  File "src/mod8.py", line 18, in func8',
        "    return func9()",
        '  File "src/mod9.py", line 19, in func9',
        "    return func10()",
        "ValueError: <object at 0x...> is not valid",
    ]


def test_compact_traceback_strips_abs_paths() -> None:
    out = OutputCompactor(roots=["/home/user/project"]).compact_traceback(DEEP_TRACEBACK)
    assert "/home/user/project/src/foo.py" not in out
    assert '"src/mod9.py"' in out
    assert "/home/user" not in out


def test_compact_traceback_strips_memory_addresses(compactor: OutputCompactor) -> None:
    out = compactor.compact_traceback(DEEP_TRACEBACK)
    assert "<object at 0x...>" in out
    assert "0x7f1234ab" not in out


def test_compact_traceback_chained_and_library_paths(compactor: OutputCompactor) -> None:
    out = compactor.compact_traceback(fixture("traceback"))
    assert out.splitlines() == [
        "Traceback (most recent call last):",
        '  File "/tmp/chain.py", line 21, in <module>',
        "    main()",
        '  File "/tmp/chain.py", line 18, in main',
        '    return Config("{not json").load()',
        '  File "/tmp/chain.py", line 14, in load',
        '    raise RuntimeError(f"bad config at {hex(id(self))}") from err',
        "RuntimeError: bad config at 0x...",
        "Caused by: json.decoder.JSONDecodeError: Expecting property name enclosed in "
        "double quotes: line 1 column 2 (char 1)",
    ]


def test_relativize_paths(compactor: OutputCompactor) -> None:
    text = (
        'File "/usr/local/lib/python3.11/json/decoder.py" and '
        "/opt/venv/lib/python3.11/site-packages/django/db/models.py and "
        "/workspace/proj/src/a.py"
    )
    assert compactor.relativize_paths(text) == (
        'File "<stdlib>/json/decoder.py" and site-packages/django/db/models.py and src/a.py'
    )


# --- compact_command_output (plan §11.2) ---


def test_compact_command_output_short_passthrough(compactor: OutputCompactor) -> None:
    text = "line\n" * 100
    assert compactor.compact_command_output(text, max_chars=5000) == text


def test_compact_command_output_long_truncation(compactor: OutputCompactor) -> None:
    text = "".join(f"{i:05d}\n" for i in range(5000))  # 30,000 chars
    out = compactor.compact_command_output(text, max_chars=5000)
    # First 20% and last 60% of max_chars, joined by the omission marker.
    assert out == text[:1000] + "\n[... 26000 chars omitted ...]\n" + text[-3000:]
    assert len(out) < 5000


def test_compact_dispatches_by_content(compactor: OutputCompactor) -> None:
    assert compactor.compact(fixture("q")).startswith("pytest: 2 failed")
    assert compactor.compact(fixture("traceback")).endswith("(char 1)")
    assert compactor.compact("plain") == "plain"


# --- compute_error_hash (plan §11.2, F14) ---


def test_compute_error_hash_same_error_same_hash(compactor: OutputCompactor) -> None:
    # Traceback-style line numbers.
    a = DEEP_TRACEBACK
    b = DEEP_TRACEBACK.replace("line 19,", "line 42,").replace("line 17,", "line 99,")
    assert compactor.compute_error_hash(a) == compactor.compute_error_hash(b)
    # pytest-style "path:6:" line numbers.
    raw = fixture("default")
    shifted = raw.replace("src/calc/ops.py:6:", "src/calc/ops.py:9:")
    assert compactor.compute_error_hash(raw) == compactor.compute_error_hash(shifted)


def test_compute_error_hash_stable_across_runs(compactor: OutputCompactor) -> None:
    # Two real runs of the same failing tests differ only in duration (0.03s vs 0.04s).
    # The plan's Appendix B hash gave different values for these (F14).
    run1, run2 = fixture("default"), fixture("default_run2")
    assert run1 != run2
    assert compactor.compute_error_hash(run1) == compactor.compute_error_hash(run2)
    hashes = {compactor.compute_error_hash(fixture(n)) for n in ("default", "q", "v")}
    assert len(hashes) == 1


def test_compute_error_hash_different_error_different_hash(compactor: OutputCompactor) -> None:
    raw = fixture("default")
    other_value = raw.replace("got 3.5", "got 4.5").replace("assert 3.5 == 3", "assert 4.5 == 3")
    assert compactor.compute_error_hash(raw) != compactor.compute_error_hash(other_value)
    assert compactor.compute_error_hash(raw) != compactor.compute_error_hash(
        fixture("collect_error")
    )
    value_error = DEEP_TRACEBACK
    type_error = DEEP_TRACEBACK.replace("ValueError:", "TypeError:")
    assert compactor.compute_error_hash(value_error) != compactor.compute_error_hash(type_error)


def test_compute_error_hash_masks_noise(compactor: OutputCompactor) -> None:
    a = "boom at 0x7fa1 on 2026-11-30 10:00:01 in /tmp/pytest-of-agent/pytest-3/x"
    b = "boom at 0x0042 on 2026-12-01 23:59:59 in /tmp/pytest-of-agent/pytest-17/x"
    assert compactor.compute_error_hash(a) == compactor.compute_error_hash(b)
    assert len(compactor.compute_error_hash(a)) == 16


def test_compute_error_hash_includes_exit_code(compactor: OutputCompactor) -> None:
    assert compactor.compute_error_hash("boom", exit_code=1) != compactor.compute_error_hash(
        "boom", exit_code=2
    )


# --- mask_stale_observations (plan §11.2) ---


def conversation(n_tools: int) -> list[Message]:
    messages = [Message(role=MessageRole.SYSTEM, content="sys")]
    for i in range(n_tools):
        messages.append(Message(role=MessageRole.ASSISTANT, content=f"step {i}"))
        content = (
            f"ERROR: exit code 1\nexit_code: 1 #{i}" if i % 2 else f"  \nresult line {i}\nmore"
        )
        messages.append(
            Message(
                role=MessageRole.TOOL, content=content, tool_call_id=f"c{i}", name="run_command"
            )
        )
    return messages


def test_mask_stale_observations_keeps_recent(compactor: OutputCompactor) -> None:
    messages = conversation(15)
    masked = compactor.mask_stale_observations(messages, max_tool_results=10)
    tools = [m for m in masked if m.role is MessageRole.TOOL]
    originals = [m for m in messages if m.role is MessageRole.TOOL]
    assert tools[-10:] == originals[-10:]


def test_mask_stale_observations_collapses_old(compactor: OutputCompactor) -> None:
    messages = conversation(15)
    masked = compactor.mask_stale_observations(messages, max_tool_results=10)
    tools = [m for m in masked if m.role is MessageRole.TOOL]
    assert tools[0].content == "[Previous run_command result - success - result line 0]"
    assert tools[1].content == "[Previous run_command result - failure - exit code 1]"
    assert tools[4].content.startswith("[Previous ")  # 11th-most-recent is collapsed
    assert not tools[5].content.startswith("[Previous ")
    assert tools[0].tool_call_id == "c0"  # Links to the assistant's call are kept.
    # Non-tool messages are untouched; the input list is not modified.
    assert [m for m in masked if m.role is not MessageRole.TOOL] == [
        m for m in messages if m.role is not MessageRole.TOOL
    ]
    assert messages[2].content.startswith("  \nresult line 0")


def test_mask_is_idempotent(compactor: OutputCompactor) -> None:
    once = compactor.mask_stale_observations(conversation(15), max_tool_results=10)
    assert compactor.mask_stale_observations(once, max_tool_results=10) == once


def test_format_tool_message() -> None:
    ok = format_tool_message(
        ToolResult(call_id="c1", tool_name="grep_search", success=True, output="a.py:1:x")
    )
    assert (ok.role, ok.content, ok.tool_call_id, ok.name) == (
        MessageRole.TOOL,
        "a.py:1:x",
        "c1",
        "grep_search",
    )
    bad = format_tool_message(
        ToolResult(
            call_id="c2",
            tool_name="run_command",
            success=False,
            output="exit_code: 1",
            error="exit code 1",
        )
    )
    assert bad.content == "ERROR: exit code 1\nexit_code: 1"
    empty = format_tool_message(
        ToolResult(call_id="c3", tool_name="create_file", success=True, output="")
    )
    assert empty.content == "(no output)"
