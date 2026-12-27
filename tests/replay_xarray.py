"""Manual offline replay with a locally available SWE-bench image and task metadata."""

from pathlib import Path

import pytest

from repopilot.benchmark import load_tasks, task_config
from repopilot.models import HarnessConfig
from repopilot.orchestrator.agent_loop import AgentLoop
from tests._support import ScriptedLLM


@pytest.mark.integration
async def test_image():
    (task,) = load_tasks(Path("benchmarks/tasks/xarray_4094.jsonl"))
    cfg = task_config(
        HarnessConfig(
            harness_revision="v2",
            verification={"mode": "contextual"},
            test_command="python -m pytest xarray/tests/test_dataarray.py -k stack",
        ),
        task,
        "full",
        None,
    )
    script = """import xarray as xr
import numpy as np
arr=xr.DataArray(np.arange(3),coords=[("x",[0,1,2])])
data=xr.Dataset({"a":arr,"b":arr})
stacked=data.to_stacked_array("y",sample_dims=["x"])
assert stacked.sizes['x']==3
assert data.identical(stacked.to_unstacked_dataset("y"))
"""
    error = (
        "xarray.core.merge.MergeError: conflicting values for variable 'y' on objects "
        "to be combined. You can skip this check by specifying compat='override'."
    )
    old = "            data_dict[k] = self.sel({variable_dim: k}).squeeze(drop=True)"
    new = old + '.drop_vars(\n                dim, errors="ignore"\n            )'
    model = ScriptedLLM(
        [
            [("run_example", dict(script=script, expected_error=error))],
            [("edit_file", dict(path="xarray/core/dataarray.py", old_str=old, new_str=new))],
            [("signal_patch_complete", {})],
        ]
    )
    loop = AgentLoop(cfg, None, task.problem_statement, task.base_commit, llm=model)
    trace = await loop.run()
    print(loop.plan, trace.stop_reason, loop.feedback[-600:])
    if not trace.resolved:
        print([e.data for e in trace.events if e.event_type == "runtime_probe"])
    assert trace.resolved, (
        trace.stop_reason,
        [e.data for e in trace.events if e.event_type == "tool_result"][:2],
    )
    assert "reproduce.py" not in trace.patch_diff
    assert trace.patch_diff.count("diff --git ") == 1
    evidence = next(e.data for e in trace.events if e.event_type == "case_evidence")
    assert evidence["complete"] and evidence["covered"] == {
        "np.arange(3)": "example:7",
        "stacked.to_unstacked_dataset('y')": "example:7",
    }
