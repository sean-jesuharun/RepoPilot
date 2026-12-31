"""Bounded, advisory facts. No access to dispatch, budgets or transition policy."""

import json
from collections import Counter, deque
from dataclasses import dataclass

from repopilot.telemetry.storage import digest


@dataclass(frozen=True)
class Observation:
    tool: str
    success: bool
    revision: str
    case: str = ""
    evidence: str = ""
    path: str = ""
    start: int = 0
    end: int = 0
    search: str = ""
    snapshot: str = ""
    partial: int = 0
    unknown: bool = False


HINTS = {
    "invalid_example": (
        "For a wrong result, end with a fixed message like assert actual == expected, "
        '"Unexpected result" and omit expected_error. Otherwise supply the exact exception line.'
    ),
    "base_clean_exit": (
        "The original run exited normally. Check the reported conditions and assert "
        "the expected behaviour instead of printing it."
    ),
    "base_mismatch": (
        "The declared failure was not confirmed. Inspect the traceback and checkout "
        "diagnostics before changing the example."
    ),
    "candidate_failed": "Inspect the check failure and revise the candidate if needed.",
    "unavailable": "Check the evidence ID and offset or read the relevant source again.",
    "denied": "Respect the restriction. Inspect a permitted source path or use an allowed tool.",
    "tool_failed": "Review the diagnostic and check the tool arguments before retrying.",
}


@dataclass(frozen=True)
class Feedback:
    reason: str
    tool: str
    revision: str
    case: str
    call_id: str

    @property
    def text(self):
        return HINTS[self.reason]


@dataclass(frozen=True)
class View:
    body: str = ""
    ids: tuple[str, ...] = ()
    reason: str = ""
    level: str = "none"

    metrics: dict | None = None
    action: str = ""
    omitted: tuple[str, ...] = ()

    def metadata(self):
        return dict(
            level=self.level,
            chars=len(self.body),
            digest=digest(self.body),
            evidence=self.ids,
            feedback=self.reason,
            activity=self.metrics,
            **({"action": self.action, "omitted": self.omitted} if self.action else {}),
        )


def _coverage(records):
    """Compare only completed, numbered reads in this window on this revision."""
    seen = {}
    repeated = total = 0
    for item in records:
        if not item.start:
            continue
        previous = seen.setdefault(item.snapshot or item.path, set())
        lines = set(range(item.start, item.end + 1))
        repeated += len(previous & lines)
        total += len(lines)
        previous.update(lines)
    return repeated, total


class Investigation:
    def __init__(self, refined=False):
        self.refined = refined
        self.last_check = None
        self.recent = deque(maxlen=12)

    def record(self, item, success, metadata, args):
        path = ""
        start = end = 0
        search = ""
        if success and item.kind == "read_file_lines":
            a, b = metadata.get("start_line"), metadata.get("end_line")
            if (
                isinstance(a, int)
                and isinstance(b, int)
                and 0 < a <= b < a + 1000
                and metadata.get("path")
                and len(metadata["path"]) <= 200
            ):
                path = metadata["path"]
                start, end = a, b
        if success and item.kind in ("grep_search", "find_symbol"):
            query = {
                k: v
                for k, v in args.items()
                if k not in {"hypothesis", "question", "rejected", "next_action"}
            }
            search = digest(json.dumps([item.kind, query], sort_keys=True))
        if self.refined and item.kind == "check_example":
            self.last_check = (item.revision, item.case, success)
        snapshot = ""
        partial = 0
        unknown = False
        if self.refined:
            search = metadata.get("query_id", "") if success else ""
            if success and item.kind == "read_file_lines" and not metadata.get("empty"):
                from repopilot.tools.filesystem import MAX_READ_LINES

                version = metadata.get("snapshot")
                if (
                    start
                    and type(start) is int
                    and type(end) is int
                    and end - start < MAX_READ_LINES
                    and isinstance(version, str)
                    and version
                ):
                    snapshot = digest(item.plan + ":" + version)
                    partial = metadata.get("partial", 0)
                else:
                    start = end = 0
                    unknown = True
        self.recent.append(
            Observation(
                item.kind,
                success,
                item.revision,
                item.case,
                item.key,
                path,
                start,
                end,
                search,
                snapshot,
                partial,
                unknown,
            )
        )

    def checked(self, revision, case):
        return next(
            (
                item.success
                for item in reversed(self.recent)
                if item.tool == "check_example" and item.revision == revision and item.case == case
            ),
            False,
        )

    def activity(self, revision):
        records = [e for e in self.recent if self.refined or e.revision == revision]
        counts = Counter(e.tool for e in records)
        searches = [(e.revision, e.search) for e in records if e.search]
        duplicate, total = _coverage(records)
        return {
            **(
                dict(
                    window=len(records),
                    unknown=sum(e.unknown for e in records),
                    partial=sum(e.partial for e in records),
                )
                if self.refined
                else {}
            ),
            "recent_tools": dict(counts),
            "failures": sum(not e.success for e in records),
            "read_lines": total,
            "previously_returned": duplicate,
            "repeated_searches": len(searches) - len(set(searches)),
        }

    def summary(
        self, notebook, revision, case, feedback, *, tools, candidate, reserved, compact=False
    ):
        """Render only confirmed status and attributed observations, without mutating them."""
        limit = 520 if compact else 1720
        lines = []
        omitted = []
        ids = []

        def add(label, text):
            line = f"{label} - {text}"
            if sum(len(x) + 1 for x in lines) + len(line) > limit:
                omitted.append(label)
                return False
            lines.append(line)
            return True

        status, action, advice = self.decision(case, revision, candidate, tools, reserved)
        add("Objective", status)
        if feedback and not reserved:
            action = "recover"
            add("Recovery", feedback.text)
        elif advice:
            add("Next option", advice)
        primary = notebook.primary
        if primary:
            scope = "earlier" if (primary.revision, primary.case) != (revision, case) else "current"
            add(
                "Unconfirmed explanation",
                f"{scope} turn {primary.turn}, " + json.dumps(primary.text),
            )
        if notebook.conflict:
            add("Update", "Conflicting explanations supplied together. No change made.")
        activity = self.activity(revision)
        if not compact:
            total = activity["read_lines"]
            text = f"Last {activity['window']} operations, {activity['failures']} unsuccessful."
            if total:
                text += f" {activity['previously_returned']} of {total} lines repeated."
            if activity["partial"]:
                text += f" {activity['partial']} rows shortened."
            if activity["unknown"]:
                text += f" {activity['unknown']} reads excluded for missing range data."
            if activity["repeated_searches"]:
                text += f" Repeated searches: {activity['repeated_searches']}."
            if activity["window"]:
                add("Activity", text)
            records = list(self.recent)
            reads = [r for r in records if r.start]
            if reads:
                last = reads[-1]
                overlap = _coverage(reads)[0] - _coverage(reads[:-1])[0]
                add(
                    "Last read",
                    f"{json.dumps(last.path)} lines {last.start}-{last.end}, "
                    f"{overlap} repeated at that file version.",
                )
        else:
            omitted.append("Activity")

        entries = {e.key: e for e in notebook.entries if not e.unavailable}
        for r in reversed(self.recent):
            e = entries.get(r.evidence)
            if not e or e.key in ids:
                continue
            old = e.revision != revision or (e.case and e.case != case)
            label = "Historical" if old else "Evidence"
            result = "succeeded" if r.success else "failed"
            if add(label, f"{e.key} {r.tool} {result} {json.dumps(e.location)}"):
                ids.append(e.key)
                note = notebook.notes[e.key]
                if not old and not compact:
                    for name, value in (
                        ("Local idea", note.hypothesis),
                        ("Open question", note.question),
                        ("Rejected idea", note.rejected),
                    ):
                        if value:
                            add(name, json.dumps(value))
            if len(ids) >= (1 if compact else 4):
                break
        return View(
            chr(10).join(lines),
            tuple(ids),
            feedback.reason if feedback else "",
            "compact" if compact else "full",
            activity,
            action,
            tuple(dict.fromkeys(omitted)),
        )

    def decision(self, case, revision, candidate, tools, reserved):
        if reserved:
            return "Use the current feedback or focused investigation instruction.", "reserved", ""
        if not case and "run_example" in tools:
            return (
                "Reproduce the reported symptom on the original checkout.",
                "reproduce",
                "Try run_example with a check of the expected result. "
                "If blocked, inspect the specific missing fact.",
            )
        if case and not candidate and "edit_file" in tools:
            return (
                "The symptom is confirmed. Correct the source.",
                "edit",
                "Try a small reversible edit, or identify what is missing before editing.",
            )
        if case and candidate:
            if self.last_check == (revision, case, True) and "signal_patch_complete" in tools:
                return (
                    "The current change passed its example.",
                    "verify",
                    "Consider signal_patch_complete for clean verification.",
                )
            if self.last_check == (revision, case, False):
                return (
                    "The change failed its example.",
                    "revise",
                    "Use the failure to reconsider the change or explanation.",
                )
            if "check_example" in tools:
                return (
                    "The current change is untested against the example.",
                    "check",
                    "Try check_example.",
                )
        return "Continue with the available tools.", "inspect", ""

    def view(self, notebook, revision, feedback, compact=False, case=""):
        data = {}
        if feedback:
            data["last_failure"] = feedback.text
        if not compact:
            data["activity"] = self.activity(revision)
        # Always retain facts before spending space on optional interpretations.
        entries = {e.key: e for e in notebook.entries if not e.unavailable}
        facts = {}
        ids = []
        seen = set()
        limit = 520 if compact else 1720

        def fits():
            return len(json.dumps(data, ensure_ascii=True)) <= limit

        data["observations"] = facts
        recent = list(reversed(self.recent))
        # Surface the last source and preceding state's observation even after a batch.
        latest_owner = (
            entries[recent[0].evidence].owner if recent and recent[0].evidence in entries else None
        )
        source = next((r for r in recent if r.path and r.revision == revision), None)
        prior = next(
            (
                r
                for r in recent
                if r.evidence in entries and entries[r.evidence].owner != latest_owner
            ),
            None,
        )
        for record in [*recent[:1], source, prior, *recent[1:]]:
            if record is None:
                continue
            entry = entries.get(record.evidence)
            if not entry or entry.key in seen:
                continue
            seen.add(entry.key)
            historical = entry.revision != revision or bool(entry.case and entry.case != case)
            location = entry.location
            if record.path:
                location = f"{record.path}:{record.start}-{record.end}"
            label = "historical" if historical else "current"
            status = "ok" if record.success else "failed"
            facts[entry.key] = f"{label} {entry.owner} {entry.kind} {status} {location[:160]}"
            if not fits():
                del facts[entry.key]
                continue
            ids.append(entry.key)
            if len(ids) >= (2 if compact else 5):
                break
        if not compact:
            annotations = {}
            data["unconfirmed"] = annotations
            for e in reversed(notebook.entries):
                if e.unavailable or e.revision != revision or (e.case and e.case != case):
                    continue
                note = notebook.notes[e.key]
                for name in ("hypothesis", "question", "rejected", "next_action"):
                    value = getattr(note, name)
                    if value and name not in annotations:
                        annotations[name] = [e.key, value]
                        if not fits():
                            del annotations[name]
                        elif e.key not in ids:
                            ids.append(e.key)
            if not annotations:
                del data["unconfirmed"]
            # Preserve a short factual excerpt at state boundaries without copying a transcript.
            if source and source.evidence in facts:
                data["source_excerpt"] = [source.evidence, entries[source.evidence].body[:210]]
                if not fits():
                    del data["source_excerpt"]
        body = json.dumps(data, ensure_ascii=True)
        return View(
            body,
            tuple(ids),
            feedback.reason if feedback else "",
            "compact" if compact else "full",
            data.get("activity"),
        )


def suggestion(state, candidate, checked):
    if state == "EXPLORE":
        return (
            "What observation would distinguish your explanation? If you can demonstrate "
            "the symptom, try run_example now."
        )
    if state == "REPRODUCE":
        return (
            "Show the expected behaviour on the reported input. If the last example "
            "missed it, change the condition that prevented the check."
        )
    if state == "PATCH":
        if not candidate:
            return (
                "The symptom is confirmed. If you have a likely cause, try a small "
                "reversible source edit. Otherwise investigate the specific missing fact."
            )
        if checked:
            return (
                "The candidate passed the example. Consider signal_patch_complete for verification."
            )
        return "Try check_example on this candidate. Use a new failure to decide what to revise."
    return ""
