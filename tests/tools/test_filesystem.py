"""Tests for repopilot.tools.filesystem.

read/edit/create use a host-backed fake sandbox. grep_search and find_symbol need a
real grep, so they run in a container (``integration``).
"""

from __future__ import annotations

import pytest

from repopilot.sandbox.docker_env import SandboxManager
from repopilot.sandbox.governance import GovernanceManager
from repopilot.tools.filesystem import (
    FILESYSTEM_TOOLS,
    MAX_GREP_MATCHES,
    FilesystemTools,
    format_grep_output,
    number_lines,
    split_lines,
)
from tests._support import requires_docker
from tests.tools.conftest import CONTAINER, FakeSandbox


def put(fake: FakeSandbox, rel: str, content: str) -> None:
    path = fake.root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode())


def read(fake: FakeSandbox, rel: str) -> str:
    return (fake.root / rel).read_bytes().decode()


@pytest.fixture
def tools(fake: FakeSandbox) -> FilesystemTools:
    return FilesystemTools(fake, CONTAINER)


NUMBERED = "".join(f"line {i}\n" for i in range(1, 501))


# --- read_file_lines (plan §8.3) ---


async def test_read_file_lines_returns_numbered_lines(
    fake: FakeSandbox, tools: FilesystemTools
) -> None:
    put(fake, "a.py", "x = 1\ny = 2\n")
    result = await tools.read_file_lines("a.py", call_id="c1")
    assert result.success
    assert result.call_id == "c1"
    assert result.output == "1 | x = 1\n2 | y = 2\n[a.py: lines 1-2 of 2]"


async def test_read_file_lines_respects_range(fake: FakeSandbox, tools: FilesystemTools) -> None:
    put(fake, "big.txt", NUMBERED)
    result = await tools.read_file_lines("big.txt", start_line=98, end_line=101)
    assert result.output.splitlines()[:4] == [
        " 98 | line 98",
        " 99 | line 99",
        "100 | line 100",
        "101 | line 101",
    ]
    assert result.output.endswith("[big.txt: lines 98-101 of 500; continue with start_line=102]")
    assert result.metadata == {
        "path": "big.txt",
        "start_line": 98,
        "end_line": 101,
        "total_lines": 500,
    }


async def test_read_file_lines_caps_at_200(fake: FakeSandbox, tools: FilesystemTools) -> None:
    put(fake, "big.txt", NUMBERED)
    result = await tools.read_file_lines("big.txt", start_line=1, end_line=500)
    body = result.output.splitlines()[:-1]
    assert len(body) == 200
    assert body[-1] == "200 | line 200"
    assert "continue with start_line=201" in result.output


async def test_read_file_lines_default_span(fake: FakeSandbox, tools: FilesystemTools) -> None:
    put(fake, "big.txt", NUMBERED)
    result = await tools.read_file_lines("big.txt", start_line=10)
    assert result.metadata["end_line"] == 110  # start_line + 100, per plan §8.1


async def test_read_file_lines_nonexistent_file(tools: FilesystemTools) -> None:
    result = await tools.read_file_lines("src/missing.py")
    assert not result.success
    assert "File not found: src/missing.py" in result.error


async def test_read_file_lines_bad_ranges(fake: FakeSandbox, tools: FilesystemTools) -> None:
    put(fake, "a.py", "x = 1\n")
    past = await tools.read_file_lines("a.py", start_line=5)
    assert not past.success
    assert "past the end of a.py (1 lines)" in past.error
    backwards = await tools.read_file_lines("a.py", start_line=1, end_line=0)
    assert not backwards.success


async def test_read_empty_crlf_and_long_lines(fake: FakeSandbox, tools: FilesystemTools) -> None:
    put(fake, "empty.py", "")
    assert (await tools.read_file_lines("empty.py")).output == "empty.py: (empty file)"
    put(fake, "win.py", "a\r\nb\r\n")
    assert (await tools.read_file_lines("win.py")).output.splitlines()[:2] == ["1 | a", "2 | b"]
    put(fake, "long.py", "x" * 5000 + "\n")
    out = (await tools.read_file_lines("long.py")).output
    assert "...[line truncated, 5000 chars]" in out
    assert len(out) < 2200


async def test_read_outside_workspace_is_refused(fake: FakeSandbox, tools: FilesystemTools) -> None:
    for path in ("../secret.txt", "/etc/passwd"):
        result = await tools.read_file_lines(path)
        assert not result.success
        assert "outside the workspace" in result.error


async def test_read_binary_file(fake: FakeSandbox, tools: FilesystemTools) -> None:
    (fake.root / "blob.bin").write_bytes(b"\xff\xfe")
    result = await tools.read_file_lines("blob.bin")
    assert not result.success
    assert "not UTF-8" in result.error


# --- edit_file (plan §8.3) ---


async def test_edit_file_replaces_exact_match(fake: FakeSandbox, tools: FilesystemTools) -> None:
    put(fake, "m.py", "def divide(a, b):\n    return a / b\n")
    result = await tools.edit_file(
        "m.py",
        old_str="    return a / b\n",
        new_str="    if b == 0:\n        raise ValueError\n    return a / b\n",
    )
    assert result.success, result.error
    assert read(fake, "m.py") == (
        "def divide(a, b):\n    if b == 0:\n        raise ValueError\n    return a / b\n"
    )
    assert result.output.startswith("Edited m.py (lines 2-5):")
    assert "3 |         raise ValueError" in result.output
    assert result.metadata["path"] == "m.py"


async def test_edit_file_fails_on_no_match(fake: FakeSandbox, tools: FilesystemTools) -> None:
    put(fake, "m.py", "x = 1\n")
    result = await tools.edit_file("m.py", old_str="x = 2", new_str="x = 3")
    assert not result.success
    assert "was not found in m.py" in result.error
    assert read(fake, "m.py") == "x = 1\n"


async def test_edit_file_fails_on_multiple_matches(
    fake: FakeSandbox, tools: FilesystemTools
) -> None:
    put(fake, "m.py", "x = 1\ny = 2\nx = 1\n")
    result = await tools.edit_file("m.py", old_str="x = 1", new_str="x = 9")
    assert not result.success
    assert "matches 2 locations in m.py (lines 1, 3)" in result.error
    assert "Include more surrounding lines" in result.error
    assert read(fake, "m.py") == "x = 1\ny = 2\nx = 1\n"


async def test_edit_file_crlf_file_with_lf_old_str(
    fake: FakeSandbox, tools: FilesystemTools
) -> None:
    put(fake, "w.py", "a = 1\r\nb = 2\r\n")
    result = await tools.edit_file("w.py", old_str="a = 1\nb = 2", new_str="a = 1\nb = 3")
    assert result.success, result.error
    assert read(fake, "w.py") == "a = 1\r\nb = 3\r\n"


async def test_edit_file_argument_errors(fake: FakeSandbox, tools: FilesystemTools) -> None:
    put(fake, "m.py", "x = 1\n")
    assert "must not be empty" in (await tools.edit_file("m.py", "", "y")).error
    assert "identical" in (await tools.edit_file("m.py", "x", "x")).error
    assert "File not found" in (await tools.edit_file("nope.py", "a", "b")).error
    assert "outside the workspace" in (await tools.edit_file("../m.py", "a", "b")).error


async def test_edit_locked_file_is_governance_blocked(
    fake: FakeSandbox, tools: FilesystemTools
) -> None:
    put(fake, "tests/test_x.py", "assert True\n")
    fake.locked.add("tests")
    result = await tools.edit_file("tests/test_x.py", "assert True", "pass")
    assert not result.success
    assert result.governance_blocked
    assert result.error.startswith("GOVERNANCE_VIOLATION:")
    assert read(fake, "tests/test_x.py") == "assert True\n"


# --- create_file (plan §8.3) ---


async def test_create_file_writes_content(fake: FakeSandbox, tools: FilesystemTools) -> None:
    result = await tools.create_file(
        ".repopilot_tmp/repro.py", "from m import divide\ndivide(1, 0)\n"
    )
    assert result.success
    assert result.output == "Created .repopilot_tmp/repro.py (2 lines)."
    assert read(fake, ".repopilot_tmp/repro.py") == "from m import divide\ndivide(1, 0)\n"


async def test_create_file_fails_if_exists(fake: FakeSandbox, tools: FilesystemTools) -> None:
    put(fake, "m.py", "x = 1\n")
    result = await tools.create_file("m.py", "overwritten\n")
    assert not result.success
    assert "already exists" in result.error
    assert read(fake, "m.py") == "x = 1\n"


async def test_create_in_locked_folder_is_governance_blocked(
    fake: FakeSandbox, tools: FilesystemTools
) -> None:
    fake.locked.add("tests")
    result = await tools.create_file("tests/test_new.py", "x\n")
    assert result.governance_blocked
    assert not (fake.root / "tests" / "test_new.py").exists()


async def test_create_outside_workspace(tools: FilesystemTools) -> None:
    for path in ("../evil.py", "/tmp/evil.py", "."):
        assert not (await tools.create_file(path, "x")).success


# --- find_symbol argument checks (no exec needed) ---


async def test_find_symbol_rejects_non_identifier(
    fake: FakeSandbox, tools: FilesystemTools
) -> None:
    result = await tools.find_symbol("divide(")
    assert not result.success
    assert fake.exec_calls == []


async def test_grep_rejects_empty_and_outside(fake: FakeSandbox, tools: FilesystemTools) -> None:
    assert not (await tools.grep_search("")).success
    assert "outside the workspace" in (await tools.grep_search("x", path="../")).error
    assert fake.exec_calls == []


# --- Pure helpers ---


def test_split_and_number_lines() -> None:
    assert split_lines("a\r\nb\nc") == ["a", "b", "c"]
    assert split_lines("a\n\n") == ["a", ""]
    assert split_lines("") == []
    assert number_lines(["x", "y"], 9) == " 9 | x\n10 | y"


def test_format_grep_output_caps_and_strips() -> None:
    raw = "\n".join(f"./src/f{i}.py:1:match" for i in range(120))
    text, total = format_grep_output(raw)
    lines = text.splitlines()
    assert total == 120
    assert len(lines) == MAX_GREP_MATCHES + 1
    assert lines[0] == "src/f0.py:1:match"
    assert lines[-1].startswith(f"... [showing first {MAX_GREP_MATCHES} of 120 matches")


def test_tool_schemas_match_plan() -> None:
    names = [t.name for t in FILESYSTEM_TOOLS]
    assert names == ["read_file_lines", "grep_search", "find_symbol", "edit_file", "create_file"]
    edit = FILESYSTEM_TOOLS[3]
    assert [(p.name, p.required) for p in edit.parameters] == [
        ("path", True),
        ("old_str", True),
        ("new_str", True),
    ]


# --- grep_search / find_symbol / locks in a real container ---


@pytest.mark.integration
@requires_docker
class TestFilesystemIntegration:
    async def test_grep_search_finds_matches(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        tools = FilesystemTools(sandbox, real_container)
        result = await tools.grep_search("def divide", include_glob="*.py")
        assert result.success
        assert result.output == "src/calculator/math_ops.py:8:def divide(a, b):"
        assert result.metadata == {"matches": 1}

    async def test_grep_search_supports_perl_regex(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        # \d is silently unsupported by grep -E, which made it report "no match".
        result = await FilesystemTools(sandbox, real_container).grep_search(r"value = \d+")
        assert result.output == "docs/notes.txt:2:value = 42"

    async def test_grep_search_path_and_glob(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        tools = FilesystemTools(sandbox, real_container)
        everywhere = await tools.grep_search("divide")
        assert "docs/notes.txt:1:divide is documented here" in everywhere.output
        only_tests = await tools.grep_search("divide", path="tests")
        assert only_tests.output.splitlines()[0].startswith("tests/test_math_ops.py:")
        assert all(line.startswith("tests/") for line in only_tests.output.splitlines())

    async def test_grep_search_caps_results(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        await sandbox.exec_as_agent(
            real_container, "for i in $(seq 1 120); do echo needle; done > src/many.txt"
        )
        result = await FilesystemTools(sandbox, real_container).grep_search("needle")
        lines = result.output.splitlines()
        assert len(lines) == MAX_GREP_MATCHES + 1
        assert "showing first 50 of 120 matches" in lines[-1]

    async def test_grep_search_no_matches(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        result = await FilesystemTools(sandbox, real_container).grep_search("zzz_not_here")
        assert result.success
        assert result.output == "No matches found."

    async def test_grep_search_bad_regex_and_path(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        tools = FilesystemTools(sandbox, real_container)
        bad = await tools.grep_search("(unclosed")
        assert not bad.success
        assert "grep failed" in bad.error
        missing = await tools.grep_search("x", path="no_such_dir")
        assert not missing.success
        assert "No such file or directory" in missing.error

    async def test_find_symbol_finds_definitions_not_usages(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        tools = FilesystemTools(sandbox, real_container)
        assert (await tools.find_symbol("divide")).output == (
            "src/calculator/math_ops.py:8:def divide(a, b):"
        )
        assert (await tools.find_symbol("DivisionByZeroError")).output == (
            "src/calculator/math_ops.py:1:class DivisionByZeroError(Exception):"
        )
        assert (await tools.find_symbol("fetch_divide")).output.endswith(
            ":12:async def fetch_divide(a, b):"
        )
        assert (await tools.find_symbol("PRECISION")).output.endswith(":5:PRECISION: int = 10")
        assert (await tools.find_symbol("calculator.math_ops.divide")).metadata["matches"] == 1
        assert (await tools.find_symbol("nothing_like_this")).output == "No matches found."

    async def test_edit_and_create_respect_real_os_locks(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        gov = GovernanceManager()
        found = await gov.discover_protected_paths_in_container(sandbox, real_container)
        await gov.apply_os_locks(sandbox, real_container, found)
        tools = FilesystemTools(sandbox, real_container)

        blocked = await tools.edit_file("tests/test_math_ops.py", "== 2", "== 3")
        assert blocked.governance_blocked
        assert (await tools.create_file("tests/test_new.py", "x\n")).governance_blocked

        ok = await tools.edit_file(
            "src/calculator/math_ops.py", "    return a / b\n", "    return a / b  # ok\n"
        )
        assert ok.success, ok.error
        created = await tools.create_file(".repopilot_tmp/repro.py", "print('repro')\n")
        assert created.success, created.error


@pytest.mark.integration
@requires_docker
async def test_guidance_snapshot(sandbox, real_container):
    tools = FilesystemTools(sandbox, real_container)
    tools.measure_reads = True
    result = await tools.read_file_lines("src/calculator/math_ops.py", 1, 999)
    assert result.metadata["snapshot"]
    assert result.metadata["end_line"] == len(result.output.splitlines()) - 1
    a = await tools.grep_search("divide")
    b = await tools.grep_search("divide", path="./")
    c = await tools.grep_search("DIVIDE")
    assert a.metadata["query_id"] == b.metadata["query_id"] != c.metadata["query_id"]
