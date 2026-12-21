"""Tests for repopilot.context.repo_map."""

from __future__ import annotations

import pytest

from repopilot.context.repo_map import MAX_MAP_CHARS, RepoMapper, load_python_sources
from repopilot.sandbox.docker_env import SandboxManager
from tests._support import requires_docker

SAMPLE = '''"""Module docstring."""
import os


class AgentFSM(BaseFSM, metaclass=Meta):
    """FSM."""

    max_steps: int = 40
    plain = 3

    def __init__(self, config: HarnessConfig) -> None:
        def helper():
            pass

    async def transition(self, to_state: AgentState, *, reason: str = "") -> bool:
        return True

    class Inner:
        def deep(self, *args, **kwargs):
            pass


def validate_transition(from_s: AgentState, to_s: AgentState = None) -> bool:
    return True
'''


@pytest.fixture
def mapper() -> RepoMapper:
    return RepoMapper()


def by_name(symbols: list[dict]) -> dict[str, dict]:
    return {s["name"]: s for s in symbols}


# --- parse_file (plan §10.3) ---


def test_parse_file_extracts_classes(mapper: RepoMapper) -> None:
    fsm = by_name(mapper.parse_file("fsm.py", SAMPLE))["AgentFSM"]
    assert fsm == {
        "type": "class",
        "name": "AgentFSM",
        "line": 5,
        "signature": "class AgentFSM(BaseFSM, metaclass=Meta)",
        "parent": None,
    }


def test_parse_file_extracts_methods(mapper: RepoMapper) -> None:
    symbols = by_name(mapper.parse_file("fsm.py", SAMPLE))
    assert symbols["__init__"]["type"] == "method"
    assert symbols["__init__"]["parent"] == "AgentFSM"
    assert symbols["transition"]["parent"] == "AgentFSM"
    # Nested classes keep a dotted parent; functions inside functions are skipped.
    assert symbols["deep"]["parent"] == "AgentFSM.Inner"
    assert "helper" not in symbols


def test_parse_file_extracts_functions(mapper: RepoMapper) -> None:
    func = by_name(mapper.parse_file("fsm.py", SAMPLE))["validate_transition"]
    assert (func["type"], func["parent"], func["line"]) == ("function", None, 23)


def test_parse_file_includes_signatures(mapper: RepoMapper) -> None:
    symbols = by_name(mapper.parse_file("fsm.py", SAMPLE))
    assert symbols["__init__"]["signature"] == "def __init__(self, config: HarnessConfig) -> None"
    assert symbols["transition"]["signature"] == (
        "async def transition(self, to_state: AgentState, *, reason: str='') -> bool"
    )
    assert symbols["deep"]["signature"] == "def deep(self, *args, **kwargs)"
    assert symbols["validate_transition"]["signature"] == (
        "def validate_transition(from_s: AgentState, to_s: AgentState=None) -> bool"
    )
    # A plain `def foo(x: int, y: str) -> bool`, as in the plan.
    (foo,) = mapper.parse_file("f.py", "def foo(x: int, y: str) -> bool:\n    pass\n")
    assert foo["signature"] == "def foo(x: int, y: str) -> bool"


def test_parse_file_extracts_annotated_class_variables(mapper: RepoMapper) -> None:
    symbols = by_name(mapper.parse_file("fsm.py", SAMPLE))
    assert symbols["max_steps"] == {
        "type": "variable",
        "name": "max_steps",
        "line": 8,
        "signature": "max_steps: int",
        "parent": "AgentFSM",
    }
    assert "plain" not in symbols  # Not annotated.
    assert "os" not in symbols


def test_parse_file_handles_syntax_error(mapper: RepoMapper) -> None:
    assert mapper.parse_file("bad.py", "def (:::\n    ???\n") == []
    assert mapper.parse_file("bad.py", "") == []


def test_parse_file_recovers_definitions_with_tree_sitter(mapper: RepoMapper) -> None:
    broken = (
        "class Foo(Base):\n"
        "    def ok(self, a: int) -> bool:\n"
        "        return True\n"
        "    async def aok(self):\n"
        "        pass\n"
        "\n"
        "def broken(a, b:\n"
        "    return a +\n"
    )
    symbols = mapper.parse_file("broken.py", broken)
    assert [(s["type"], s["name"], s["parent"], s["line"]) for s in symbols] == [
        ("class", "Foo", None, 1),
        ("method", "ok", "Foo", 2),
        ("method", "aok", "Foo", 4),
    ]
    assert symbols[0]["signature"] == "class Foo(Base)"
    assert symbols[1]["signature"] == "def ok(self, a: int) -> bool"
    assert symbols[2]["signature"] == "async def aok(self)"


def test_tree_sitter_handles_decorators(mapper: RepoMapper) -> None:
    source = "@decorator\ndef top(x) -> str:\n    return x\n\nprint(\n"
    assert [(s["name"], s["signature"]) for s in mapper.parse_file("d.py", source)] == [
        ("top", "def top(x) -> str")
    ]


def test_long_signature_is_clipped(mapper: RepoMapper) -> None:
    source = f"def f(x={'a' * 500!r}):\n    pass\n"
    (func,) = mapper.parse_file("f.py", source)
    assert len(func["signature"]) == 200
    assert func["signature"].endswith("...")


# --- format_map / generate_map (plan §10.3) ---


def test_format_map_indents_methods(mapper: RepoMapper) -> None:
    text = mapper.format_map({"fsm.py": mapper.parse_file("fsm.py", SAMPLE)})
    assert text.splitlines() == [
        "fsm.py",
        "  class AgentFSM(BaseFSM, metaclass=Meta)  [L5]",
        "    max_steps: int  [L8]",
        "    def __init__(self, config: HarnessConfig) -> None  [L11]",
        "    async def transition(self, to_state: AgentState, *, reason: str='') -> bool  [L15]",
        "    class Inner  [L18]",
        "      def deep(self, *args, **kwargs)  [L19]",
        "  def validate_transition(from_s: AgentState, to_s: AgentState=None) -> bool  [L23]",
    ]


def test_generate_map_produces_readable_output(mapper: RepoMapper) -> None:
    text = mapper.generate_map(
        "/workspace",
        {
            "/workspace/src/a.py": "class A:\n    def run(self) -> int:\n        return 1\n",
            "src/b.py": "def helper(x):\n    pass\n",
        },
    )
    assert text == (
        "src/a.py\n  class A  [L1]\n    def run(self) -> int  [L2]\nsrc/b.py\n  def helper(x)  [L1]"
    )


def test_generate_map_sorts_alphabetically(mapper: RepoMapper) -> None:
    text = mapper.generate_map(".", {"z.py": "def z(): pass\n", "a.py": "def a(): pass\n"})
    assert text.index("a.py") < text.index("z.py")


def test_generate_map_excludes_non_python(mapper: RepoMapper) -> None:
    text = mapper.generate_map(
        ".",
        {
            "notes.txt": "def fake(): pass",
            "README.md": "# x",
            "conf.yaml": "a: 1",
            "real.py": "def real(): pass\n",
        },
    )
    assert text == "real.py\n  def real()  [L1]"


def test_generate_map_caps_at_8000_chars(mapper: RepoMapper) -> None:
    files = {}
    for i in range(100):
        defs = "".join(
            f"def function_number_{j}_in_module(arg_one, arg_two):\n    pass\n"
            for j in range(i % 7 + 3)
        )
        files[f"pkg/module_{i:03d}.py"] = defs
    text = mapper.generate_map(".", files)
    assert len(text) <= MAX_MAP_CHARS
    last = text.splitlines()[-1]
    assert last.startswith("... and ") and last.endswith(" more files")
    shown = [line for line in text.splitlines() if line.startswith("pkg/")]
    omitted = int(last.split()[2])
    assert len(shown) + omitted == 100
    # Files are listed alphabetically, and every symbol-richest file (9 defs: i % 7 == 6)
    # is kept; leftover room is filled with smaller files.
    assert shown == sorted(shown)
    richest = {f"pkg/module_{i:03d}.py" for i in range(100) if i % 7 == 6}
    assert richest <= set(shown)


def test_generate_map_cuts_a_single_huge_file() -> None:
    source = "".join(f"def f{i}(alpha, beta, gamma):\n    pass\n" for i in range(2000))
    text = RepoMapper().generate_map(".", {"huge.py": source})
    assert len(text) <= MAX_MAP_CHARS
    assert text.startswith("huge.py\n  def f0(alpha, beta, gamma)  [L1]")


def test_custom_budget() -> None:
    files = {
        "a.py": "def a(): pass\n",
        "b.py": "def b(): pass\ndef c(): pass\n",
        "z.py": "def z(): pass\n",
    }
    assert len(RepoMapper().generate_map(".", files)) == 78  # Over the budget below.
    text = RepoMapper(max_chars=60).generate_map(".", files)
    # The file with the most symbols wins; the others are summarized.
    assert text == "b.py\n  def b()  [L1]\n  def c()  [L2]\n... and 2 more files"
    assert len(text) <= 60


# --- Loading sources from a real container ---


@pytest.mark.integration
@requires_docker
class TestRepoMapIntegration:
    async def test_load_python_sources_and_map(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        # Untracked .py files (not in the base commit) are not part of the map.
        await sandbox.exec_as_agent(real_container, "echo 'def stray(): pass' > src/stray.py")
        sources = await load_python_sources(sandbox, real_container)
        assert sorted(sources) == [
            "src/calculator/__init__.py",
            "src/calculator/app.py",
            "src/calculator/math_ops.py",
            "tests/test_math_ops.py",
        ]
        repo_map = RepoMapper().generate_map("/workspace", sources)
        assert (
            "src/calculator/math_ops.py\n  class DivisionByZeroError(Exception)  [L1]" in repo_map
        )
        assert "  def divide(a, b)  [L8]" in repo_map
        assert "stray" not in repo_map
        _, leftovers, _ = await sandbox.exec_as_root(real_container, "ls /tmp")
        assert ".repopilot_py_sources.tar" not in leftovers
