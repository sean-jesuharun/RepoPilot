"""Optional checks of public behavior and reviewed historical edits on cached images."""

import json
import shlex
from pathlib import Path

import pytest

from repopilot.benchmark import load_tasks, task_config
from repopilot.models import HarnessConfig
from repopilot.orchestrator.agent_loop import AgentLoop
from tests._support import ScriptedLLM

pytestmark = pytest.mark.integration


def replica(task_name):
    (task,) = load_tasks(Path("benchmarks/tasks") / f"{task_name}.jsonl")
    config = task_config(HarnessConfig(harness_revision="v2"), task, "full", None)
    loop = AgentLoop(config, None, task.problem_statement, task.base_commit, llm=ScriptedLLM([]))
    loop.replay = True
    return loop


async def run(loop, source):
    code, stdout, stderr = await loop.sandbox.exec_as_agent(
        loop.container_id, "python -c " + shlex.quote(source)
    )
    assert code == 0, stderr[-800:]
    return json.loads(stdout.strip().splitlines()[-1])


async def test_statement_edges():
    """Evaluate reviewed algorithms in memory, leaving the container checkout read-only."""
    loop = replica("pytest_9359")
    try:
        await loop._run_init_stage()
        values = await run(
            loop,
            r'''
import ast, json
from pathlib import Path
source = Path("src/_pytest/_code/source.py").read_text()
func = next(n for n in ast.parse(source).body if getattr(n, "name", "")=="get_statement_startend2")
body = ast.get_source_segment(source, func)
tree = ast.parse("def test():\n    assert 1 == 2\n\n    @t\n    def inner():\n        pass\n")
full = body.replace("    return start, end", """    if end is None or end - start > 1:
        for x in ast.walk(node):
            if isinstance(x, (ast.stmt, ast.ExceptHandler)):
                end_lineno = getattr(x, "end_lineno", None)
                if end_lineno is not None and x.lineno - 1 <= lineno < end_lineno:
                    end = min(end, end_lineno) if end is not None else end_lineno
    return start, end""")
context = body.replace("values.append(x.lineno - 1)", """start = x.lineno - 1
            for d in getattr(x, "decorator_list", ()):
                start = min(start, d.lineno - 1)
            values.append(start)""")
assert full != body and context != body
def probe(text):
    env = {}
    imports="from __future__ import annotations\nimport ast\nfrom bisect import bisect_right\n"
    exec(imports+text,env)
    fn = env["get_statement_startend2"]
    return [fn(1,tree)[1],fn(3,tree)[0]]
print(json.dumps([probe(t) for t in (body,full,context)]))
''',
        )
        print("Statement end and decorator start, base/full/context", values)
        assert values[0][0] > 3
        assert values[1][0] <= 3 and values[2] == [3, 3]
    finally:
        await loop._cleanup()


async def test_backend_condition():
    loop = replica("matplotlib_23299")
    try:
        await loop._run_init_stage()
        script = """
import json
import matplotlib.pyplot as plt
from matplotlib import get_backend, rc_context
with rc_context():
    fig = plt.figure()
before = list(plt._pylab_helpers.Gcf.figs)
get_backend()
after = list(plt._pylab_helpers.Gcf.figs)
print(json.dumps([before,after]))
"""
        original = await run(loop, script)
        forced = await run(loop, "import matplotlib\nmatplotlib.use('agg', force=False)\n" + script)
        print("Figure IDs before and after, original/forced", original, forced)
        assert original[0] and forced[0]
        assert original[0] != original[1] and forced[0] == forced[1]
    finally:
        await loop._cleanup()
