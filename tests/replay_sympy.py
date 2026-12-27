"""Offline v2.1 audit replay with the cached SymPy image and original native runner."""

from pathlib import Path

import pytest

from repopilot.benchmark import load_tasks, task_config
from repopilot.models import HarnessConfig
from repopilot.orchestrator.agent_loop import AgentLoop
from tests._support import ScriptedLLM


@pytest.mark.integration
async def test_native_runner_and_correlated_oracle():
    (task,) = load_tasks(Path("tests/fixtures/swebench_lite_sample.jsonl"), ["sympy__sympy-11400"])
    cfg = task_config(
        HarnessConfig(harness_revision="v2", verification={"mode": "contextual"}),
        task,
        "full",
        None,
    )
    script = """from sympy import Symbol, ccode, sinc, sin, Ne, Piecewise
x = Symbol('x')
for arg in (x, x + 1):
    expected = ccode(Piecewise((sin(arg)/arg, Ne(arg, 0)), (1, True)))
    actual = ccode(sinc(arg))
    assert actual == expected, 'sinc needs a guarded sine quotient'
"""
    old = "    def _print_ITE(self, expr):"
    new = (
        """    def _print_sinc(self, expr):
        if "sinc" in self.known_functions:
            return self._print_Function(expr)
        from sympy.core.relational import Ne
        from sympy.functions import Piecewise, sin
        arg = expr.args[0]
        return self._print(Piecewise((sin(arg)/arg, Ne(arg, 0)), (1, True)))

"""
        + old
    )
    model = ScriptedLLM(
        [
            [
                (
                    "run_example",
                    {
                        "script": script,
                        "expected_error": "AssertionError: sinc needs a guarded sine quotient",
                    },
                )
            ],
            [("edit_file", dict(path="sympy/printing/ccode.py", old_str=old, new_str=new))],
            [("signal_patch_complete", {})],
        ]
    )
    loop = AgentLoop(cfg, None, task.problem_statement, task.base_commit, llm=model)
    trace = await loop.run()
    assert len(model.requests) == 3, trace.stop_reason
    assert loop.base_check.runner == "sympy"
    assert loop.base_check.executed == loop.last_check.executed == 30
    assert loop.base_check.executed_ids == loop.last_check.executed_ids
    assert loop.last_check.status == "passed"
    assert (
        trace.candidate_hash == "b4586eb69fa25d35eb2cfecaf9bc9a675ec16f35927b9c563301385671d00639"
    )
    assert not trace.resolved and trace.check_verdict == "inconclusive"
    evidence = next(e.data for e in trace.events if e.event_type == "case_evidence")
    assert evidence["circular_assertions"] == [6]
