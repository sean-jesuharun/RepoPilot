"""Strict reader for SymPy's verbose bin/test report."""

import re
from collections import Counter
from dataclasses import dataclass

_HEADER = re.compile(r"([\w./-]+\.py)\[(\d{1,9})\]")
_ROW = re.compile(r"(test_\w+)\s+(ok|F|E|f|(?:.*\s)?s)(?:\s+\[(OK|FAIL)\])?")
_DETAIL = re.compile(r"_+\s+([\w./-]+\.py):(test_\w+)\s+_+")
_STATUS = {
    "ok": "passed",
    "F": "failed",
    "E": "exceptions",
    "f": "expected to fail",
    "s": "skipped",
}
_SUMMARY = re.compile(
    r"(?m)^[ =]*tests finished:\s+([^=]{1,512}?),\s+in \d+(?:\.\d+)? seconds[ =]*$"
)


@dataclass(frozen=True)
class NativeResult:
    executed: tuple[str, ...]
    skipped: tuple[str, ...]
    failures: tuple[tuple[str, str], ...]
    errors: int


def sympy(output: str, code: int) -> NativeResult | None:
    """Validate per-file counts, result markers, traceback names, totals and status."""
    summaries = list(_SUMMARY.finditer(output))
    if len(summaries) != 1 or output.count("tests finished:") != 1:
        return None
    summary = summaries[0]
    totals = {}
    for entry in summary[1].split(","):
        match = re.fullmatch(r"(\d{1,9}) (.+)", entry.strip())
        if not match or match[2] in totals or match[2] not in _STATUS.values():
            return None
        totals[match[2]] = int(match[1])
    if re.search(r"(?m)^(?:test_\w+\s|[\w./-]+\.py\[\d+]|FAIL|ERROR)", output[summary.end() :]):
        return None
    files = set()
    outcomes = {}
    traces = {}
    path = None
    remaining = 0
    failed = False
    current = None
    for raw in output[: summary.start()].splitlines():
        line = raw.strip()
        if not line:
            continue
        if header := _HEADER.fullmatch(line):
            if remaining or header[1] in files or traces:
                return None
            path = header[1]
            files.add(path)
            remaining = int(header[2])
            failed = False
            if not remaining:
                return None
        elif row := _ROW.fullmatch(line):
            if not remaining:
                return None
            name = f"{path}::{row[1]}"
            if name in outcomes:
                return None
            status = row[2].split()[-1]
            outcomes[name] = status
            remaining -= 1
            failed |= status in ("F", "E")
            if row[3] != (None if remaining else ("FAIL" if failed else "OK")):
                return None
        elif detail := _DETAIL.fullmatch(line):
            current = f"{detail[1]}::{detail[2]}"
            if remaining or current in traces or outcomes.get(current) not in ("F", "E"):
                return None
            traces[current] = ""
        elif remaining or line.startswith("test_") or "[FAIL]" in line:
            return None
        elif current and not line.startswith("_") and not raw[0].isspace():
            traces[current] = line
    counts = Counter(_STATUS[status] for status in outcomes.values())
    broken = {k for k, v in outcomes.items() if v in ("F", "E")}
    if (
        remaining
        or counts != Counter(totals)
        or not outcomes
        or broken != set(traces)
        or not all(traces.values())
        or code != int(bool(broken))
    ):
        return None
    return NativeResult(
        executed=tuple(sorted(k for k, v in outcomes.items() if v in ("ok", "F"))),
        skipped=tuple(sorted(k for k, v in outcomes.items() if v in ("s", "f"))),
        failures=tuple(
            sorted(
                (name, ("FAILED " if outcomes[name] == "F" else "ERROR ") + reason)
                for name, reason in traces.items()
            )
        ),
        errors=counts["exceptions"],
    )
