"""File tools the LLM can call: read_file_lines, grep_search, find_symbol, edit_file,
create_file (Module 5).

Every operation goes through the sandbox, never the host. Writes run as agent_user, so
the Layer 1 OS locks apply. A write the kernel refuses comes back as a
``governance_blocked`` result, not an exception. Policy checks (Layer 2, which state
allows which tool) belong to the router (Module 6).

Tools never raise for problems the model can fix (missing file, no match, bad regex):
they return ``ToolResult(success=False, error=...)`` with a message that says what to
do instead.
"""

from __future__ import annotations

import hashlib
import re
import shlex
from typing import Protocol

from repopilot.exceptions import SandboxError, SandboxFileNotFoundError, SandboxPermissionError
from repopilot.models import SandboxConfig, ToolDefinition, ToolParameter, ToolResult
from repopilot.sandbox.governance import normalize_workspace_path

MAX_READ_LINES = 200
DEFAULT_READ_SPAN = 100  # Plan §8.1: end_line defaults to start_line + 100.
MAX_LINE_CHARS = 2000
MAX_GREP_MATCHES = 50
MAX_GREP_LINE_CHARS = 300
# grep output is cut off here; only used to report "N+ matches" without reading MBs.
_GREP_COUNT_LIMIT = 1000
_SIGPIPE_EXIT = 141
_RC_MARKER = "__REPOPILOT_GREP_RC__="


class SandboxLike(Protocol):
    """The parts of SandboxManager the tools use (lets tests pass a fake)."""

    config: SandboxConfig

    async def get_file_content(self, container_id: str, file_path: str) -> str: ...

    async def get_file_bytes(self, container_id: str, file_path: str) -> bytes: ...

    async def write_file_content(self, container_id: str, file_path: str, content: str) -> None: ...

    async def path_exists(self, container_id: str, file_path: str) -> bool: ...

    async def exec_as_agent(
        self,
        container_id: str,
        command: str,
        timeout: int | None = None,
        workdir: str | None = None,
    ) -> tuple[int, str, str]: ...

    async def exec_as_root(
        self, container_id: str, command: str, timeout: int | None = None
    ) -> tuple[int, str, str]: ...


# --- Tool schemas the LLM sees (plan §8.1) ---

READ_FILE_LINES = ToolDefinition(
    name="read_file_lines",
    description="Read a range of lines from a file. Returns the content with line numbers.",
    parameters=[
        ToolParameter(name="path", type="string", description="Path relative to workspace root."),
        ToolParameter(
            name="start_line",
            type="integer",
            description="1-indexed start line (inclusive). Default: 1.",
            required=False,
        ),
        ToolParameter(
            name="end_line",
            type="integer",
            description="1-indexed end line (inclusive). Default: start_line + 100.",
            required=False,
        ),
    ],
)
GREP_SEARCH = ToolDefinition(
    name="grep_search",
    description="Search for a pattern across files. Returns matching file paths and line numbers.",
    parameters=[
        ToolParameter(
            name="pattern",
            type="string",
            description="Regex pattern to search for (Perl-compatible, e.g. \\d, \\s, \\b).",
        ),
        ToolParameter(
            name="path",
            type="string",
            description="Directory or file to search in (relative to workspace). Default: '.'",
            required=False,
        ),
        ToolParameter(
            name="include_glob",
            type="string",
            description="File glob to include (e.g., '*.py'). Default: all files.",
            required=False,
        ),
    ],
)
FIND_SYMBOL = ToolDefinition(
    name="find_symbol",
    description=(
        "Find where a Python symbol (class, function, variable) is defined across the codebase."
    ),
    parameters=[
        ToolParameter(name="symbol", type="string", description="Name of the symbol to find."),
        ToolParameter(
            name="path",
            type="string",
            description="Directory to search in. Default: '.'",
            required=False,
        ),
    ],
)
EDIT_FILE = ToolDefinition(
    name="edit_file",
    description=(
        "Replace a specific string in a file with new content. "
        "The old_str must match exactly one location in the file."
    ),
    parameters=[
        ToolParameter(name="path", type="string", description="Path relative to workspace root."),
        ToolParameter(
            name="old_str",
            type="string",
            description="Exact string to find and replace. Must match exactly once.",
        ),
        ToolParameter(name="new_str", type="string", description="Replacement string."),
    ],
)
CREATE_FILE = ToolDefinition(
    name="create_file",
    description="Create a new file with the given content.",
    parameters=[
        ToolParameter(name="path", type="string", description="Path relative to workspace root."),
        ToolParameter(name="content", type="string", description="Full file content."),
    ],
)
FILESYSTEM_TOOLS = [READ_FILE_LINES, GREP_SEARCH, FIND_SYMBOL, EDIT_FILE, CREATE_FILE]


# --- Pure helpers ---


def number_lines(lines: list[str], first_line: int) -> str:
    """Prefix lines with right-aligned line numbers: ``"  42 | content"``.

    Lines longer than ``MAX_LINE_CHARS`` are cut with a marker.
    """
    width = len(str(first_line + len(lines) - 1))
    out = []
    for offset, line in enumerate(lines):
        if len(line) > MAX_LINE_CHARS:
            line = line[:MAX_LINE_CHARS] + f" ...[line truncated, {len(line)} chars]"
        out.append(f"{first_line + offset:>{width}} | {line}")
    return "\n".join(out)


def split_lines(content: str) -> list[str]:
    """Split file content into lines without their endings (``\\r\\n`` or ``\\n``)."""
    if not content:
        return []
    lines = content.split("\n")
    if lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def format_grep_output(raw: str, max_matches: int = MAX_GREP_MATCHES) -> tuple[str, int]:
    """Clean up ``grep -rn`` output and cap it.

    Strips a leading ``./`` from paths and cuts long lines.

    Returns:
        (formatted text, number of match lines seen). The count stops at
        ``_GREP_COUNT_LIMIT``.
    """
    lines = [line for line in raw.split("\n") if line]
    shown = []
    for line in lines[:max_matches]:
        if line.startswith("./"):
            line = line[2:]
        if len(line) > MAX_GREP_LINE_CHARS:
            line = line[:MAX_GREP_LINE_CHARS] + " ...[truncated]"
        shown.append(line)
    total = len(lines)
    text = "\n".join(shown)
    if total > max_matches:
        more = f"{total}+" if total >= _GREP_COUNT_LIMIT else str(total)
        text += (
            f"\n... [showing first {max_matches} of {more} matches; "
            "narrow the pattern, path or include_glob]"
        )
    return text, total


def _match_line_numbers(content: str, needle: str) -> list[int]:
    """1-indexed line numbers where each occurrence of ``needle`` starts."""
    numbers = []
    start = content.find(needle)
    while start != -1:
        numbers.append(content.count("\n", 0, start) + 1)
        start = content.find(needle, start + 1)
    return numbers


# --- Tools ---


class FilesystemTools:
    """File reading, searching and editing inside one sandbox container."""

    def __init__(self, sandbox: SandboxLike, container_id: str) -> None:
        """Bind the tools to a container."""
        self.sandbox = sandbox
        self.container_id = container_id
        self.workspace_dir = sandbox.config.workspace_dir
        self.measure_reads = False

    def _rel(self, path: str) -> str | None:
        """Workspace-relative path, or None if it points outside the workspace."""
        return normalize_workspace_path(path, self.workspace_dir)

    @staticmethod
    def _fail(name: str, call_id: str, error: str, **kwargs: object) -> ToolResult:
        return ToolResult(
            call_id=call_id, tool_name=name, success=False, output="", error=error, **kwargs
        )

    def _outside(self, name: str, call_id: str, path: str) -> ToolResult:
        return self._fail(
            name, call_id, f"Path '{path}' is outside the workspace ({self.workspace_dir})."
        )

    # --- read_file_lines ---

    async def read_file_lines(
        self,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
        call_id: str = "",
    ) -> ToolResult:
        """Read lines ``start_line..end_line`` (inclusive) with line numbers.

        At most ``MAX_READ_LINES`` lines are returned. A footer says how to read on.
        """
        name = READ_FILE_LINES.name
        rel = self._rel(path)
        if rel is None:
            return self._outside(name, call_id, path)
        try:
            content = await self.sandbox.get_file_content(self.container_id, rel)
        except SandboxFileNotFoundError:
            return self._fail(
                name, call_id, f"File not found: {path}. Use grep_search to locate it."
            )
        except SandboxError as err:
            return self._fail(name, call_id, f"Cannot read {path}: {err}")

        lines = split_lines(content)
        total = len(lines)
        start = max(1, start_line or 1)
        end = end_line if end_line is not None else start + DEFAULT_READ_SPAN
        if total == 0:
            return ToolResult(
                call_id=call_id,
                tool_name=name,
                success=True,
                output=f"{rel}: (empty file)",
                metadata={"empty": True} if self.measure_reads else {},
            )
        if start > total:
            return self._fail(
                name, call_id, f"start_line {start} is past the end of {rel} ({total} lines)."
            )
        if end < start:
            return self._fail(name, call_id, f"end_line {end} is before start_line {start}.")
        end = min(end, total, start + MAX_READ_LINES - 1)

        metrics = {}
        if self.measure_reads:
            identity = hashlib.sha256((rel + "\0" + content).encode()).hexdigest()
            metrics = dict(
                snapshot=identity,
                partial=sum(len(line) > MAX_LINE_CHARS for line in lines[start - 1 : end]),
            )
        body = number_lines(lines[start - 1 : end], start)
        footer = f"[{rel}: lines {start}-{end} of {total}"
        footer += f"; continue with start_line={end + 1}]" if end < total else "]"
        return ToolResult(
            call_id=call_id,
            tool_name=name,
            success=True,
            output=f"{body}\n{footer}",
            metadata={
                "path": rel,
                "start_line": start,
                "end_line": end,
                "total_lines": total,
                **metrics,
            },
        )

    # --- grep_search ---

    async def _grep(self, args: str, call_id: str, name: str) -> ToolResult:
        """Run grep as agent_user (PCRE, falling back to ERE) and format the result."""
        for flavor in ("-P", "-E"):
            cmd = (
                f"{{ grep -rnI {flavor} --exclude-dir=.git --exclude-dir=__pycache__ {args}; "
                f"echo {_RC_MARKER}$? >&2; }} | head -n {_GREP_COUNT_LIMIT}"
            )
            _, out, err = await self.sandbox.exec_as_agent(self.container_id, cmd)
            marker = err.rfind(_RC_MARKER)
            rc = int(err[marker + len(_RC_MARKER) :].split()[0]) if marker != -1 else 2
            grep_err = (err[:marker] if marker != -1 else err).strip()
            if rc == 2 and flavor == "-P" and "-P" in grep_err and "support" in grep_err:
                continue  # This grep was built without PCRE; retry with -E.
            break
        metrics = {}
        if self.measure_reads:
            metrics["query_id"] = hashlib.sha256(f"{name} {flavor} {args}".encode()).hexdigest()
        if rc == 1 or (rc == 0 and not out.strip()):
            return ToolResult(
                call_id=call_id,
                tool_name=name,
                success=True,
                output="No matches found.",
                metadata={"matches": 0, **metrics},
            )
        if rc not in (0, _SIGPIPE_EXIT):
            return self._fail(name, call_id, f"grep failed: {grep_err or f'exit {rc}'}")
        text, total = format_grep_output(out)
        return ToolResult(
            call_id=call_id,
            tool_name=name,
            success=True,
            output=text,
            metadata={"matches": total, **metrics},
        )

    async def grep_search(
        self,
        pattern: str,
        path: str = ".",
        include_glob: str | None = None,
        call_id: str = "",
    ) -> ToolResult:
        """Search files under ``path`` for a Perl-compatible regex.

        No match is a success with "No matches found." Results are capped at
        ``MAX_GREP_MATCHES`` with a notice.
        """
        name = GREP_SEARCH.name
        if not pattern:
            return self._fail(name, call_id, "pattern must not be empty.")
        rel = self._rel(path or ".")
        if rel is None:
            return self._outside(name, call_id, path)
        include = f"--include={shlex.quote(include_glob)} " if include_glob else ""
        args = f"{include}-e {shlex.quote(pattern)} -- {shlex.quote(rel)}"
        return await self._grep(args, call_id, name)

    # --- find_symbol ---

    async def find_symbol(self, symbol: str, path: str = ".", call_id: str = "") -> ToolResult:
        """Find Python definitions of a class, function or module-level variable.

        Heuristic: lines like ``class X``, ``def X``, ``async def X``, or ``X =`` /
        ``X: T =`` at the start of a line (not ``==``). ``Class.method`` searches for
        ``method``.
        """
        name = FIND_SYMBOL.name
        target = symbol.strip().split(".")[-1]
        if not target.isidentifier():
            return self._fail(name, call_id, f"'{symbol}' is not a valid Python identifier.")
        rel = self._rel(path or ".")
        if rel is None:
            return self._outside(name, call_id, path)
        word = re.escape(target)
        regex = (
            rf"^\s*(?:async\s+def|def|class)\s+{word}\b"
            rf"|^{word}\s*(?::[^=]*)?=(?!=)"
        )
        args = f"--include='*.py' -e {shlex.quote(regex)} -- {shlex.quote(rel)}"
        return await self._grep(args, call_id, name)

    # --- edit_file ---

    async def edit_file(
        self, path: str, old_str: str, new_str: str, call_id: str = ""
    ) -> ToolResult:
        """Replace the single occurrence of ``old_str`` with ``new_str``.

        Fails (without writing) if ``old_str`` occurs zero or several times. In a file
        with CRLF endings, an LF-only ``old_str`` is matched against the CRLF form.
        Returns the edited region with line numbers.
        """
        name = EDIT_FILE.name
        rel = self._rel(path)
        if rel is None:
            return self._outside(name, call_id, path)
        if not old_str:
            return self._fail(
                name, call_id, "old_str must not be empty. Use create_file for new files."
            )
        if old_str == new_str:
            return self._fail(
                name, call_id, "old_str and new_str are identical; nothing to change."
            )
        try:
            content = await self.sandbox.get_file_content(self.container_id, rel)
        except SandboxFileNotFoundError:
            return self._fail(name, call_id, f"File not found: {path}.")
        except SandboxError as err:
            return self._fail(name, call_id, f"Cannot read {path}: {err}")

        needle, replacement = old_str, new_str
        count = content.count(needle)
        if count == 0 and "\r\n" in content and "\n" in old_str and "\r\n" not in old_str:
            needle = old_str.replace("\n", "\r\n")
            replacement = new_str.replace("\r\n", "\n").replace("\n", "\r\n")
            count = content.count(needle)
        if count == 0:
            return self._fail(
                name,
                call_id,
                f"old_str was not found in {rel}. It must match the file exactly, including "
                "whitespace and indentation. Re-read the file with read_file_lines and copy "
                "the text.",
            )
        if count > 1:
            where = ", ".join(str(n) for n in _match_line_numbers(content, needle)[:10])
            return self._fail(
                name,
                call_id,
                f"old_str matches {count} locations in {rel} (lines {where}). Include more "
                "surrounding lines so it matches exactly one.",
            )

        start_index = content.index(needle)
        updated = content[:start_index] + replacement + content[start_index + len(needle) :]
        try:
            await self.sandbox.write_file_content(self.container_id, rel, updated)
        except SandboxPermissionError:
            return self._fail(
                name,
                call_id,
                f"GOVERNANCE_VIOLATION: {rel} is locked by the operating system (a protected "
                "test, config or CI file). Fix the application source instead.",
                governance_blocked=True,
            )
        except SandboxError as err:
            return self._fail(name, call_id, f"Writing {rel} failed: {err}")

        first = updated.count("\n", 0, start_index) + 1
        last = first + max(replacement.count("\n"), 0)
        lines = split_lines(updated)
        lo, hi = max(1, first - 3), min(len(lines), last + 3)
        snippet = number_lines(lines[lo - 1 : hi], lo) if lines else "(file is now empty)"
        return ToolResult(
            call_id=call_id,
            tool_name=name,
            success=True,
            output=f"Edited {rel} (lines {first}-{last}):\n{snippet}",
            metadata={"path": rel, "first_line": first, "last_line": last},
        )

    # --- create_file ---

    async def create_file(self, path: str, content: str, call_id: str = "") -> ToolResult:
        """Create a new file (parent folders are created). Fails if the path exists."""
        name = CREATE_FILE.name
        rel = self._rel(path)
        if rel is None or rel == ".":
            return self._outside(name, call_id, path)
        if await self.sandbox.path_exists(self.container_id, rel):
            return self._fail(
                name, call_id, f"{rel} already exists. Use edit_file to change an existing file."
            )
        try:
            await self.sandbox.write_file_content(self.container_id, rel, content)
        except SandboxPermissionError:
            return self._fail(
                name,
                call_id,
                f"GOVERNANCE_VIOLATION: cannot create {rel}: its folder is locked by the "
                "operating system (protected test, config or CI location).",
                governance_blocked=True,
            )
        except SandboxError as err:
            return self._fail(name, call_id, f"Creating {rel} failed: {err}")
        line_count = len(split_lines(content))
        return ToolResult(
            call_id=call_id,
            tool_name=name,
            success=True,
            output=f"Created {rel} ({line_count} lines).",
            metadata={"path": rel},
        )
