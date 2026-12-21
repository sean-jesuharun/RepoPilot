"""Tests for repopilot.orchestrator.state_machine (AgentFSM and the reproduction gate).

The reproduction outputs below are real Python 3.11 output captured in the sandbox image.
"""

from __future__ import annotations

import pytest

from repopilot.exceptions import ReproductionNotConfirmed
from repopilot.models import AgentState, FeatureFlags, HarnessConfig
from repopilot.orchestrator.state_machine import (
    SIGNAL_BUG_REPRODUCED,
    SIGNAL_PATCH_COMPLETE,
    SIGNAL_READY_TO_PATCH,
    SIGNAL_REPRODUCE_READY,
    AgentFSM,
    assess_reproduction,
)
from repopilot.telemetry.tracer import EVENT_STATE_TRANSITION, ExecutionTracer

S = AgentState
GENUINE = (
    "Traceback (most recent call last):\n"
    '  File "/workspace/.repopilot_tmp/r.py", line 1, in <module>\n'
    "    print(1/0)\n"
    "          ~^~\n"
    "ZeroDivisionError: division by zero\n"
)
ASSERTION = (
    "Traceback (most recent call last):\n"
    '  File "/workspace/.repopilot_tmp/a.py", line 1, in <module>\n'
    '    assert 1 + 1 == 3, "wrong sum"\n'
    "           ^^^^^^^^^^\n"
    "AssertionError: wrong sum\n"
)
MISSING = (
    "python: can't open file '/workspace/.repopilot_tmp/nope.py': "
    "[Errno 2] No such file or directory\n"
)
SCRIPT_SYNTAX = (
    '  File "/workspace/.repopilot_tmp/bad.py", line 1\n'
    "    x = (\n"
    "        ^\n"
    "SyntaxError: '(' was never closed\n"
)
SCRIPT_INDENT = (
    '  File "/workspace/.repopilot_tmp/ind.py", line 2\n'
    "    print(1)\n"
    "    ^\n"
    "IndentationError: expected an indented block after 'if' statement on line 1\n"
)
# A syntax error in the *project* (raised while the script imports it) is a real bug.
PROJECT_SYNTAX = (
    "Traceback (most recent call last):\n"
    '  File "/workspace/.repopilot_tmp/r.py", line 3, in <module>\n'
    "    import calc.ops\n"
    '  File "/workspace/src/calc/ops.py", line 2\n'
    "    return a /\n"
    "              ^\n"
    "SyntaxError: invalid syntax\n"
)


def make_fsm(gate: bool = True) -> AgentFSM:
    config = HarnessConfig(features=FeatureFlags(enable_reproduction_gate=gate))
    tracer = ExecutionTracer(
        run_id="r", repo="repo", issue="i", base_sha="b", model="m", harness_config="full"
    )
    return AgentFSM(config, tracer)


def walk(fsm: AgentFSM, *states: AgentState) -> None:
    for state in states:
        fsm.transition(state)


# --- Plan §13.4 ---


def test_initial_state_is_init() -> None:
    fsm = make_fsm()
    assert fsm.current_state is S.INIT
    assert not fsm.is_terminal()


def test_valid_transition_succeeds() -> None:
    fsm = make_fsm()
    fsm.transition(S.EXPLORE)
    assert fsm.current_state is S.EXPLORE


def test_invalid_transition_raises() -> None:
    fsm = make_fsm()
    with pytest.raises(ValueError, match=r"Invalid transition INIT -> PATCH.*'EXPLORE', 'FAILED'"):
        fsm.transition(S.PATCH)
    assert fsm.current_state is S.INIT


def test_complete_is_terminal() -> None:
    fsm = make_fsm()
    walk(fsm, S.EXPLORE, S.REPRODUCE)
    fsm.record_reproduction_attempt(".repopilot_tmp/r.py", 1, GENUINE)
    walk(fsm, S.PATCH, S.VERIFY, S.COMPLETE)
    assert fsm.is_terminal()
    with pytest.raises(ValueError):
        fsm.transition(S.PATCH)


def test_failed_is_terminal() -> None:
    fsm = make_fsm()
    walk(fsm, S.EXPLORE, S.FAILED)
    assert fsm.is_terminal()
    assert fsm.allowed_targets() == set()


def test_full_happy_path() -> None:
    fsm = make_fsm()
    walk(fsm, S.EXPLORE, S.REPRODUCE)
    assert fsm.record_reproduction_attempt(".repopilot_tmp/r.py", 1, GENUINE)
    walk(fsm, S.PATCH, S.VERIFY, S.COMPLETE)
    assert fsm.current_state is S.COMPLETE


def test_verify_can_loop_back_to_patch() -> None:
    fsm = make_fsm(gate=False)
    walk(fsm, S.EXPLORE, S.PATCH, S.VERIFY)
    assert fsm.can_transition_to(S.PATCH)
    fsm.transition(S.PATCH, reason="tests failed")
    assert fsm.current_state is S.PATCH


def test_reproduce_can_go_back_to_explore() -> None:
    fsm = make_fsm()
    walk(fsm, S.EXPLORE, S.REPRODUCE, S.EXPLORE)
    assert fsm.current_state is S.EXPLORE


def test_init_can_fail() -> None:
    fsm = make_fsm()
    fsm.transition(S.FAILED, reason="sandbox did not start")
    assert fsm.is_terminal()


def test_transition_records_telemetry() -> None:
    fsm = make_fsm()
    fsm.transition(S.EXPLORE, reason="sandbox ready")
    (event,) = fsm.tracer.finalize(S.EXPLORE).events
    assert event.event_type == EVENT_STATE_TRANSITION
    assert event.data == {"from_state": "INIT", "to_state": "EXPLORE", "reason": "sandbox ready"}


def test_get_state_instruction_varies_by_state() -> None:
    fsm = make_fsm()
    seen = {S.INIT: fsm.get_state_instruction()}
    walk(fsm, S.EXPLORE)
    seen[S.EXPLORE] = fsm.get_state_instruction()
    walk(fsm, S.REPRODUCE)
    seen[S.REPRODUCE] = fsm.get_state_instruction()
    fsm.record_reproduction_attempt(".repopilot_tmp/r.py", 1, GENUINE)
    walk(fsm, S.PATCH)
    seen[S.PATCH] = fsm.get_state_instruction()
    walk(fsm, S.VERIFY)
    seen[S.VERIFY] = fsm.get_state_instruction()
    walk(fsm, S.COMPLETE)
    seen[S.COMPLETE] = fsm.get_state_instruction()
    assert len(set(seen.values())) == len(seen)
    assert SIGNAL_REPRODUCE_READY in seen[S.EXPLORE]
    assert SIGNAL_BUG_REPRODUCED in seen[S.REPRODUCE]
    assert SIGNAL_PATCH_COMPLETE in seen[S.PATCH]
    assert "reproduction script passes" in seen[S.PATCH]


def test_system_prompt_contains_state_and_rules() -> None:
    fsm = make_fsm()
    fsm.transition(S.EXPLORE)
    prompt = fsm.get_system_prompt()
    assert prompt.startswith("You are RepoPilot, an autonomous software maintenance agent.")
    assert "## Current State: EXPLORE\n" in prompt
    assert "1. NEVER modify test files, config files, or CI files. You will be blocked." in prompt
    assert "2. Write reproduction scripts ONLY in .repopilot_tmp/." in prompt


# --- Reproduction gate (G3, F8) ---


def test_reproduce_to_patch_blocked_without_evidence() -> None:
    fsm = make_fsm()
    walk(fsm, S.EXPLORE, S.REPRODUCE)
    assert not fsm.can_transition_to(S.PATCH)
    with pytest.raises(ReproductionNotConfirmed, match="stays locked"):
        fsm.transition(S.PATCH)
    assert fsm.current_state is S.REPRODUCE


@pytest.mark.parametrize(
    ("exit_code", "output", "reason"),
    [
        (0, "all good\n", "exited with code 0"),
        (124, "\n[repopilot] Command timed out after 300s", "timed out"),
        (2, MISSING, "does not exist"),
        (1, SCRIPT_SYNTAX, "script itself has a syntax error"),
        (1, SCRIPT_INDENT, "script itself has a syntax error"),
    ],
)
def test_false_reproductions_are_rejected(exit_code: int, output: str, reason: str) -> None:
    fsm = make_fsm()
    walk(fsm, S.EXPLORE, S.REPRODUCE)
    assert not fsm.record_reproduction_attempt(".repopilot_tmp/r.py", exit_code, output)
    assert reason in fsm.last_reproduction_reason
    with pytest.raises(ReproductionNotConfirmed, match=reason):
        fsm.transition(S.PATCH)


@pytest.mark.parametrize("output", [GENUINE, ASSERTION, PROJECT_SYNTAX])
def test_real_failures_confirm_reproduction(output: str) -> None:
    fsm = make_fsm()
    walk(fsm, S.EXPLORE, S.REPRODUCE)
    assert fsm.record_reproduction_attempt(".repopilot_tmp/r.py", 1, output)
    assert fsm.reproduction_confirmed
    assert fsm.reproduction_evidence is not None
    assert fsm.reproduction_evidence.exit_code == 1
    fsm.transition(S.PATCH)
    assert fsm.current_state is S.PATCH


def test_expected_error_must_appear() -> None:
    assert assess_reproduction(1, GENUINE, expected_error="ZeroDivisionError")[0]
    confirmed, reason = assess_reproduction(1, GENUINE, expected_error="DivisionByZeroError")
    assert not confirmed
    assert "expected error 'DivisionByZeroError'" in reason


def test_accepted_evidence_is_kept_after_a_later_bad_run() -> None:
    fsm = make_fsm()
    walk(fsm, S.EXPLORE, S.REPRODUCE)
    fsm.record_reproduction_attempt(".repopilot_tmp/r.py", 1, GENUINE)
    fsm.record_reproduction_attempt(".repopilot_tmp/r2.py", 0, "ok")
    assert fsm.reproduction_confirmed
    fsm.transition(S.PATCH)


def test_reproduction_attempts_are_traced() -> None:
    fsm = make_fsm()
    walk(fsm, S.EXPLORE, S.REPRODUCE)
    fsm.record_reproduction_attempt(".repopilot_tmp/r.py", 2, MISSING)
    event = fsm.tracer.finalize(S.REPRODUCE).events[-1]
    assert event.event_type == "reproduction_attempt"
    assert event.data["confirmed"] is False
    assert event.data["exit_code"] == 2
    assert event.state is S.REPRODUCE


# --- Profiles without the gate (F9) ---


def test_gate_off_allows_explore_to_patch() -> None:
    fsm = make_fsm(gate=False)
    fsm.transition(S.EXPLORE)
    assert S.PATCH in fsm.allowed_targets()
    fsm.transition(S.PATCH)
    assert fsm.current_state is S.PATCH


def test_gate_on_forbids_explore_to_patch() -> None:
    fsm = make_fsm(gate=True)
    fsm.transition(S.EXPLORE)
    with pytest.raises(ValueError, match="Invalid transition EXPLORE -> PATCH"):
        fsm.transition(S.PATCH)


def test_gate_off_reproduce_to_patch_needs_no_evidence() -> None:
    fsm = make_fsm(gate=False)
    walk(fsm, S.EXPLORE, S.REPRODUCE, S.PATCH)
    assert fsm.current_state is S.PATCH


def test_gate_off_instructions() -> None:
    fsm = make_fsm(gate=False)
    fsm.transition(S.EXPLORE)
    assert SIGNAL_READY_TO_PATCH in fsm.get_state_instruction()
    fsm.transition(S.PATCH)
    assert "reproduction script" not in fsm.get_state_instruction()
