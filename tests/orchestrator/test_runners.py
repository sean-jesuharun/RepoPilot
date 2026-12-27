import pytest

from repopilot.exceptions import SandboxError
from repopilot.models import SandboxConfig
from repopilot.verification.common.runners import resolve, targeted


class Probe:
    def __init__(self):
        self.config = SandboxConfig()

    async def exec_as_agent(self, cid, cmd, timeout):
        if "for p in" in cmd:
            return 0, "/opt/envs/demo/bin/python", ""
        python = "/opt/envs/demo/bin/python" if "export" in cmd else "/usr/bin/python"
        if "--version" in cmd and "export" not in cmd:
            return 1, "", "missing"
        return 0, f'["{python}","3.11","/workspace"]', ""


async def test_resolution():
    p = Probe()
    plan = await resolve(p, "id", "base", "pytest", print_event)
    assert plan.python.startswith("/opt/")
    p.config.shell_init = "pinned"
    with pytest.raises(SandboxError):
        await resolve(p, "id", "base", "pytest", print_event)
    assert (
        await resolve(p, "id", "base", "./runner auth.tests", print_event)
    ).source == "configured"


def print_event(*args, **kwargs):
    pass


async def test_ambiguity_and_checkout():
    class Multi(Probe):
        preferred = False

        async def exec_as_agent(self, cid, cmd, timeout):
            import json

            if "for p in" in cmd:
                return 0, "/opt/envs/a/bin/python\n/opt/envs/b/bin/python", ""
            if "--version" in cmd:
                return 0, "pytest", ""
            path = next(
                (f"/opt/envs/{v}/bin/python" for v in ("a", "b") if f"/{v}/bin" in cmd),
                "/usr/bin/python",
            )
            modules = ["example"] if self.preferred and "/b/" in path else []
            return 0, json.dumps([path, "3.11", "/workspace", modules]), ""

    p = Multi()
    with pytest.raises(SandboxError, match="ambiguous"):
        await resolve(p, "id", "base", "pytest", print_event)
    p.preferred = True
    assert (
        await resolve(p, "id", "base", "pytest", print_event)
    ).python == "/opt/envs/b/bin/python"


def test_selection():
    for cmd in ("pytest tests/test_a.py", "./runner auth.tests", "make test"):
        assert targeted(cmd, ["other.py"]) == cmd
    assert targeted("pytest", ["a.py", "a.py"]) == "pytest a.py"


def test_exports_do_not_pin():
    from repopilot.benchmark import SWEBenchTask, task_config
    from repopilot.models import HarnessConfig

    task = SWEBenchTask(
        instance_id="a",
        repo="a/b",
        problem_statement="demo",
        base_commit="b",
        eval_script="export LANG=C",
    )
    base = HarnessConfig(
        harness_revision="v2", sandbox={"shell_init": "activate_configured_runtime"}
    )
    assert (
        task_config(base, task, "full", None).sandbox.shell_init
        == "activate_configured_runtime\nexport LANG=C"
    )
    assert targeted("pytest tests/a.py tests/a.py", []) == "pytest tests/a.py"
    assert targeted("pytest -k expr && echo ok", []) == "pytest -k expr && echo ok"


async def test_discovery_constraints_and_collection():
    class Options(Probe):
        async def exec_as_agent(self, cid, cmd, timeout):
            if "for p in" in cmd:
                return 0, "/opt/envs/missing/bin/python\n/opt/envs/good/bin/python", ""
            if "--collect-only" in cmd:
                return (1, "", "bad") if "missing" in cmd else (0, "ok", "")
            if "--version" in cmd:
                return 0, "pytest 8", ""
            which = next((s for s in ("missing", "good") if s in cmd), "old")
            version = "3.9" if which == "old" else "3.11"
            return 0, f'["/opt/envs/{which}/bin/python","{version}","/workspace"]', ""

    p = Options()
    p.config.shell_init = "export LANG=C"
    plan = await resolve(
        p,
        "id",
        "base",
        "pytest",
        print_event,
        files={"pyproject.toml": '[project]\nrequires-python=">=3.10"'},
    )
    assert "/good/" in plan.python and plan.command == "python -m pytest"
    with pytest.raises(SandboxError):
        await resolve(
            p,
            "id",
            "base",
            "pytest",
            print_event,
            files={"pyproject.toml": '[project]\nrequires-python=">3.13"'},
        )


def test_option_aware_deduplication():
    assert (
        targeted("pytest -q tests/t.py::test_a tests/t.py::test_a", [])
        == "pytest -q tests/t.py::test_a"
    )
    opaque = "pytest -k 'match this' tests/t.py"
    assert targeted(opaque, ["other.py"]) == opaque
    for option in ("-k", "-m", "--ignore", "-p"):
        command = f"pytest {option} a.py a.py a.py"
        assert targeted(command, []) == f"pytest {option} a.py a.py"
    assert targeted("pytest -k 'one or two' a.py a.py", []) == "pytest -k 'one or two' a.py"
    for cmd in ("pytest --opaque a.py a.py", "pytest a.py a.py -k", "pytest -k expr *.py *.py"):
        assert targeted(cmd, []) == cmd


def test_command_provenance(configs_dir):
    from repopilot.benchmark import SWEBenchTask, task_config
    from repopilot.models import HarnessConfig

    cfg = HarnessConfig.from_yaml(configs_dir / "default_harness.yaml")
    assert cfg == HarnessConfig()
    assert not cfg.command_pinned("test_command")
    assert HarnessConfig(test_command="python -m pytest").command_pinned("test_command")
    task = SWEBenchTask(
        instance_id="id",
        repo="a/b",
        problem_statement="demo",
        base_commit="x",
        eval_script=">>>>> Start Test Output\npython -m pytest\n>>>>> End Test Output",
    )
    updated = task_config(HarnessConfig(harness_revision="v2"), task, "full", None)
    assert updated.command_pinned("test_command")
