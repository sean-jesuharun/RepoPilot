"""Observation masking, output compaction, and error hashing (Module 8).

Keeps the LLM's context focused:

- :meth:`OutputCompactor.compact_pytest_output` turns pytest output into a summary,
  one entry per failure (location plus ``E`` lines), and the failing test IDs.
- :meth:`OutputCompactor.compact_traceback` keeps the last frames of a Python
  traceback, drops caret lines, and makes paths relative.
- :meth:`OutputCompactor.compact_command_output` keeps the head and tail of long output.
- :meth:`OutputCompactor.mask_stale_observations` collapses old tool results to one line.
- :meth:`OutputCompactor.compute_error_hash` fingerprints an error for the stagnation
  detector.

The parsers were built against real pytest 9.2 output captured from the sandbox image
(``tests/context/fixtures``).

Error hash (VERIFICATION_FINDINGS F14): the plan's Appendix B hashes the whole output.
On two identical runs of the same failing test it gave two different hashes, because
pytest prints a duration (``in 0.03s`` vs ``in 0.04s``). A line shift in pytest's
``path:6:`` location format also changed it. So the hash is built from the parts that
identify the failure (failing test IDs, ``E`` lines, failure locations, the final
exception), with durations, line numbers, addresses and temp paths normalized.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from repopilot.models import Message, MessageRole, ToolResult

DEFAULT_ROOTS = ("/workspace", "/testbed")
MAX_E_LINES_PER_FAILURE = 8
MAX_DETAIL_LINE_CHARS = 300
ERROR_PREFIX = "ERROR: "

_SUMMARY_WORDS = (
    r"(?:passed|failed|errors?|skipped|deselected|xfailed|xpassed|warnings?|no tests ran)"
)
_SUMMARY_RE = re.compile(rf"^=*\s*((?:\d+ {_SUMMARY_WORDS}|no tests ran)[^=]*?)\s*=*$")
_SECTION_HEADER_RE = re.compile(r"^=+ (FAILURES|ERRORS|short test summary info) =+$")
_ANY_HEADER_RE = re.compile(r"^=+ .* =+$")
_TITLE_RE = re.compile(r"^_{3,} (.+?) _{3,}$")
_E_LINE_RE = re.compile(r"^E\s+(.*)$")
_LOCATION_RE = re.compile(r"^(\S+?\.py):(\d+): (.+)$")
_SHORT_SUMMARY_RE = re.compile(r"^(FAILED|ERROR) (\S+)(?: - (.*))?$")

_TRACEBACK_HEADER = "Traceback (most recent call last):"
_FRAME_RE = re.compile(r'^\s*File "([^"]+)", line (\d+), in (.+)$')
_CARET_RE = re.compile(r"^\s*[\^~]+\s*$")

_ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]+")
_SITE_PACKAGES_RE = re.compile(r"[^\s\"'(]*/(?:site|dist)-packages/")
_STDLIB_RE = re.compile(r"[^\s\"'(]*/lib/python\d+(?:\.\d+)?/")


def _clip_line(line: str, limit: int = MAX_DETAIL_LINE_CHARS) -> str:
    return line if len(line) <= limit else line[:limit] + " ...[truncated]"


class OutputCompactor:
    """Compacts verbose outputs to keep the LLM's context window focused."""

    def __init__(self, roots: Sequence[str] = DEFAULT_ROOTS) -> None:
        """Create a compactor.

        Args:
            roots: Absolute folders (the workspace) stripped from paths, so
                ``/workspace/src/foo.py`` reads ``src/foo.py``.
        """
        self.roots = sorted({r.rstrip("/") for r in roots if r.rstrip("/")}, key=len, reverse=True)

    # --- Paths ---

    def relativize_paths(self, text: str) -> str:
        """Shorten absolute paths: workspace roots removed, ``site-packages/…`` and
        ``<stdlib>/…`` for installed and standard-library modules."""
        for root in self.roots:
            text = text.replace(root + "/", "")
        text = _SITE_PACKAGES_RE.sub("site-packages/", text)
        return _STDLIB_RE.sub("<stdlib>/", text)

    # --- pytest ---

    @staticmethod
    def find_pytest_summary(raw: str) -> str | None:
        """The final pytest result line (e.g. ``2 failed, 2 passed in 0.03s``), if any."""
        for line in reversed(raw.splitlines()):
            match = _SUMMARY_RE.match(line.strip())
            if match and (" in " in match.group(1) or "no tests ran" in match.group(1)):
                return match.group(1).strip()
        return None

    def _parse_pytest(self, raw: str) -> tuple[str | None, list[dict], list[str]]:
        """Parse pytest output into (summary, failure sections, short-summary lines)."""
        summary = self.find_pytest_summary(raw)
        sections: list[dict] = []
        short: list[str] = []
        mode = None
        current: dict | None = None
        for line in raw.splitlines():
            header = _SECTION_HEADER_RE.match(line)
            if header:
                mode = header.group(1)
                current = None
                continue
            if _ANY_HEADER_RE.match(line) or line.startswith("!!!!"):
                mode = None
                current = None
                continue
            if mode in ("FAILURES", "ERRORS"):
                title = _TITLE_RE.match(line)
                if title:
                    current = {"title": title.group(1), "kind": mode, "e_lines": [], "location": ""}
                    sections.append(current)
                elif current is not None:
                    e_line = _E_LINE_RE.match(line)
                    if e_line:
                        current["e_lines"].append(e_line.group(1).rstrip())
                    elif _LOCATION_RE.match(line.strip()):
                        current["location"] = line.strip()
            elif mode == "short test summary info":
                match = _SHORT_SUMMARY_RE.match(line.strip())
                if match:
                    short.append(f"{match.group(1)} {match.group(2)}")
        return summary, sections, short

    def failing_test_ids(self, raw: str) -> set[str]:
        """Failing and erroring test IDs from pytest's short summary.

        e.g. ``{"FAILED tests/test_ops.py::test_divide", "ERROR tests/test_broken.py"}``.
        Used to compare a run against the baseline run of the same suite.
        """
        return set(self._parse_pytest(raw)[2])

    def is_pytest_output(self, raw: str) -> bool:
        """Heuristic: a pytest result line or a FAILURES/ERRORS section is present."""
        summary, sections, short = self._parse_pytest(raw)
        return bool(summary or sections or short)

    def compact_pytest_output(self, raw_output: str, max_chars: int = 3000) -> str:
        """Extract the essentials from pytest output.

        - The result line (e.g. ``2 failed, 2 passed in 0.03s``).
        - Per failure or error: the test name, where it failed (``path:line: Error``)
          and its ``E`` lines (assertion and exception messages).
        - The failing test IDs from the short summary.

        Passing-test lines, source listings and headers are dropped. Output that isn't
        pytest output falls back to :meth:`compact_command_output`.
        """
        summary, sections, short = self._parse_pytest(raw_output)
        if not (summary or sections or short):
            return self.compact_command_output(raw_output, max_chars)

        parts = [f"pytest: {summary}" if summary else "pytest: (no result line)"]
        failure_blocks = []
        for section in sections:
            title = section["title"]  # Collection errors already read "ERROR collecting …".
            lines = [title if section["kind"] == "ERRORS" else f"FAILED {title}"]
            if section["location"]:
                lines.append(f"  at {_clip_line(section['location'])}")
            e_lines = section["e_lines"]
            for e_line in e_lines[:MAX_E_LINES_PER_FAILURE]:
                lines.append(f"  E {_clip_line(e_line)}")
            if len(e_lines) > MAX_E_LINES_PER_FAILURE:
                lines.append(f"  E ... ({len(e_lines) - MAX_E_LINES_PER_FAILURE} more lines)")
            failure_blocks.append(self.relativize_paths("\n".join(lines)))
        ids = "Failing tests:\n" + "\n".join(f"  {s}" for s in short) if short else ""

        text = "\n".join(parts + failure_blocks + ([ids] if ids else []))
        if len(text) <= max_chars:
            return text
        # Too long: keep the summary and IDs, then as many failure blocks as fit.
        fixed = "\n".join(parts + ([ids] if ids else []))
        if len(fixed) > max_chars:
            return self.compact_command_output(text, max_chars)
        kept: list[str] = []
        used = len(fixed)
        for block in failure_blocks:
            if used + len(block) + 60 > max_chars:
                break
            kept.append(block)
            used += len(block) + 1
        omitted = len(failure_blocks) - len(kept)
        note = [f"... ({omitted} more failure details omitted)"] if omitted else []
        return "\n".join(parts + kept + note + ([ids] if ids else []))

    # --- Tracebacks ---

    def compact_traceback(self, raw_traceback: str, max_frames: int = 3) -> str:
        """Reduce a Python traceback to its last ``max_frames`` frames and the exception.

        Paths are made relative, ``0x…`` addresses masked and caret (``^^^``) lines
        dropped. For chained exceptions the final traceback is compacted, and each
        earlier exception is listed after it as ``Caused by: …``.
        """
        text = _ADDRESS_RE.sub("0x...", self.relativize_paths(raw_traceback))
        blocks = text.split(_TRACEBACK_HEADER)
        if len(blocks) < 2:
            return text.strip()
        final = self._compact_block(blocks[-1], max_frames)
        causes = []
        for block in blocks[1:-1]:
            exception = self._exception_lines(block.splitlines())
            if exception:
                causes.append(f"Caused by: {exception[0]}")
        return "\n".join([_TRACEBACK_HEADER, final, *causes]).strip()

    @staticmethod
    def _exception_lines(lines: list[str]) -> list[str]:
        """The exception message lines at the end of a traceback block."""
        last_frame = max((i for i, line in enumerate(lines) if _FRAME_RE.match(line)), default=-1)
        tail = [line for line in lines[last_frame + 1 :] if line.strip()]
        # Skip the frame's source/caret lines (indented) and chaining sentences.
        result = [
            line
            for line in tail
            if not line.startswith((" ", "\t"))
            and not line.startswith(("The above exception", "During handling"))
        ]
        return result

    def _compact_block(self, block: str, max_frames: int) -> str:
        lines = block.strip("\n").splitlines()
        frames: list[list[str]] = []
        for line in lines:
            if _FRAME_RE.match(line):
                frames.append([line])
            elif (
                frames
                and line.startswith((" ", "\t"))
                and not _CARET_RE.match(line)
                and len(frames[-1]) < 2  # Keep the frame line plus its source line.
            ):
                frames[-1].append(line)
        exception = self._exception_lines(lines)
        out = []
        if len(frames) > max_frames:
            out.append(f"  [... {len(frames) - max_frames} earlier frames omitted ...]")
        for frame in frames[-max_frames:]:
            out.extend(frame)
        out.extend(_clip_line(line) for line in exception)
        return "\n".join(out)

    # --- Generic ---

    def compact_command_output(self, raw_output: str, max_chars: int = 5000) -> str:
        """Keep output as-is if short; else its first 20% and last 60% of ``max_chars``.

        The two parts are joined by ``[... {N} chars omitted ...]``.
        """
        if len(raw_output) <= max_chars:
            return raw_output
        head = int(max_chars * 0.2)
        tail = int(max_chars * 0.6)
        omitted = len(raw_output) - head - tail
        return f"{raw_output[:head]}\n[... {omitted} chars omitted ...]\n{raw_output[-tail:]}"

    def compact(self, raw_output: str, max_chars: int = 3000) -> str:
        """Pick the right compaction: pytest, traceback, or generic head/tail."""
        if self.is_pytest_output(raw_output):
            return self.compact_pytest_output(raw_output, max_chars)
        if _TRACEBACK_HEADER in raw_output:
            compacted = self.compact_traceback(raw_output)
            return self.compact_command_output(compacted, max_chars)
        return self.compact_command_output(raw_output, max_chars)

    # --- Error hashing ---

    def error_signature(self, error_output: str) -> str:
        """The parts of an error that identify it, before normalization.

        pytest output: failing test IDs, failure locations and ``E`` lines. A
        traceback: the final exception line and the innermost frame's file and
        function. Anything else: the whole output.
        """
        _, sections, short = self._parse_pytest(error_output)
        if sections or short:
            parts = sorted(short)
            for section in sections:
                parts.append(section["title"])
                parts.append(section["location"])
                parts.extend(section["e_lines"])
            return "\n".join(parts)
        if _TRACEBACK_HEADER in error_output:
            block = error_output.split(_TRACEBACK_HEADER)[-1]
            lines = block.splitlines()
            frames = [m for m in (_FRAME_RE.match(line) for line in lines) if m]
            exception = self._exception_lines(lines)
            last = (
                f"{frames[-1].group(1).rsplit('/', 1)[-1]} in {frames[-1].group(3)}"
                if frames
                else ""
            )
            return "\n".join([last, *exception])
        return error_output

    def compute_error_hash(self, error_output: str, exit_code: int | None = None) -> str:
        """Compute a normalized hash of an error for stagnation detection.

        The :meth:`error_signature` is normalized: line numbers (``line 42`` and
        ``path:42:``) become ``N``, file paths keep only their basename, memory addresses
        become ``0x...``, timestamps, durations and pytest temp folders are masked, and
        whitespace is collapsed. The exit code, when given, is part of the hash.

        Returns:
            The first 16 hex characters of the SHA-256.
        """
        normalized = self.error_signature(error_output)
        normalized = re.sub(r"line \d+", "line N", normalized)
        normalized = re.sub(r'File ".*[/\\]([^/\\"]+)"', r'File "\1"', normalized)
        normalized = re.sub(r"(?:[\w.\-<>]+/)+([\w.\-]+\.py)", r"\1", normalized)
        normalized = re.sub(r"(\.py):\d+", r"\1:N", normalized)
        normalized = _ADDRESS_RE.sub("0x...", normalized)
        normalized = re.sub(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?", "TIMESTAMP", normalized
        )
        normalized = re.sub(r"\bin \d+(?:\.\d+)?s\b", "in Xs", normalized)
        normalized = re.sub(r"pytest-\d+", "pytest-N", normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip()
        if exit_code is not None:
            normalized = f"exit={exit_code} {normalized}"
        return hashlib.sha256(normalized.encode()).hexdigest()[:16]

    # --- Conversation masking ---

    @staticmethod
    def mask_stale_observations(
        messages: list[Message], max_tool_results: int = 10
    ) -> list[Message]:
        """Collapse old tool results to one-line summaries.

        The most recent ``max_tool_results`` tool messages stay in full. Older ones are
        replaced with ``[Previous {tool_name} result - {success/failure} -
        {first_line_of_output}]``. A result counts as a failure when its content starts
        with ``ERROR: `` (see :func:`format_tool_message`). Returns a new list; the input
        is not modified.
        """
        tool_indexes = [i for i, m in enumerate(messages) if m.role is MessageRole.TOOL]
        stale = set(tool_indexes[:-max_tool_results] if max_tool_results > 0 else tool_indexes)
        masked: list[Message] = []
        for index, message in enumerate(messages):
            if index not in stale or message.content.startswith("[Previous "):
                masked.append(message)
                continue
            failed = message.content.startswith(ERROR_PREFIX)
            body = message.content[len(ERROR_PREFIX) :] if failed else message.content
            first_line = next((line.strip() for line in body.splitlines() if line.strip()), "")
            summary = (
                f"[Previous {message.name or 'tool'} result - "
                f"{'failure' if failed else 'success'} - {_clip_line(first_line, 120)}]"
            )
            masked.append(message.model_copy(update={"content": summary}))
        return masked


def format_tool_message(result: ToolResult) -> Message:
    """Render a ToolResult as the tool message the LLM sees.

    Failures start with ``ERROR: `` followed by the error, then any output. This prefix
    is what :meth:`OutputCompactor.mask_stale_observations` uses to tell success from
    failure.
    """
    if result.success:
        content = result.output or "(no output)"
    else:
        content = f"{ERROR_PREFIX}{result.error}" + (f"\n{result.output}" if result.output else "")
    return Message(
        role=MessageRole.TOOL,
        content=content,
        tool_call_id=result.call_id,
        name=result.tool_name,
    )
