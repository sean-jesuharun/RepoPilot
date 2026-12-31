"""Bounded, revision-aware state handoffs with complete tool exchanges."""

import json
import re
from collections import deque
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from repopilot.models import MessageRole, ToolDefinition, ToolParameter
from repopilot.telemetry.storage import digest, safe

RETRIEVE = ToolDefinition(
    name="retrieve_evidence",
    description="Retrieve an earlier observation, labeled with its revision.",
    parameters=[
        ToolParameter(name="id", type="string", description="Evidence ID in notes"),
        ToolParameter(
            name="offset", type="integer", description="Starting character", required=False
        ),
    ],
)


def recent(history, limit=3):
    starts = [n for n, m in enumerate(history) if m.role is MessageRole.ASSISTANT]
    return history[starts[-limit] :] if len(starts) > limit else history


@dataclass(frozen=True)
class Evidence:
    key: str
    owner: str
    kind: str
    revision: str
    location: str
    body: str
    plan: str = ""
    case: str = ""
    unavailable: bool = False


class StateNote(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    owner: str
    revision: str
    evidence_id: str
    hypothesis: str = ""
    rejected: str = ""
    question: str = ""
    next_action: str = ""


INTERPRETATION = [
    ToolParameter(name=name, type="string", required=False, description=hint + " (up to 180 chars)")
    for name, hint in (
        ("hypothesis", "Provisional explanation"),
        ("rejected", "Rejected alternative"),
        ("question", "Unresolved fact"),
        ("next_action", "Next discriminating action"),
    )
]


REFINED_FIELDS = [
    ToolParameter(
        name="issue_hypothesis",
        type="string",
        required=False,
        description="Optional explanation of the whole reported symptom. "
        "Update only when your theory changes. Empty withdraws it. Max 320 characters.",
    ),
    ToolParameter(
        name="hypothesis",
        type="string",
        required=False,
        description="Local interpretation only, up to 180 characters.",
    ),
    *[p for p in INTERPRETATION if p.name in ("rejected", "question")],
]


@dataclass(frozen=True)
class Explanation:
    text: str
    turn: int
    revision: str
    case: str


class Notebook:
    def __init__(self, limit=160, max_bytes=8_000_000, *, guided=False, refined=False):
        self.refined = refined
        self.primary = None
        self.previous = None
        self.conflict = False
        self.pending = set()
        self.guided = guided
        if limit < 1 or max_bytes < 1:
            raise ValueError("Invalid evidence limits")
        self.entries = deque()
        self.limit = limit
        self.max_bytes = max_bytes
        self.used = 0
        self.evictions = 0
        self.misses = 0
        self.notes = {}

    def propose(self, value):
        # Only executed annotation-capable calls contribute to a turn.
        if isinstance(value, str) and len(value) <= 320:
            self.pending.add(" ".join(safe(value).split()))

    def finish_turn(self, turn, revision, case):
        self.conflict = len(self.pending) > 1
        if len(self.pending) == 1:
            text = self.pending.pop()
            if text != (self.primary.text if self.primary else ""):
                self.previous = self.primary
                self.primary = Explanation(text, turn, revision, case) if text else None
        self.pending.clear()

    def _drop(self):
        old = self.entries.popleft()
        self.used -= len(old.body.encode())
        self.notes.pop(old.key, None)
        self.evictions += 1

    def add(self, owner, kind, revision, args, output, *, plan="", case=""):
        location = safe(str(args.get("path") or args.get("symbol") or args.get("pattern") or ""))[
            :150
        ]
        if "start_line" in args:
            location += f":{args['start_line']}-{args.get('end_line', '')}"
        body = safe(output)
        key = digest(json.dumps([owner, kind, revision, location, body, plan, case]))[:16]
        size = len(body.encode())
        unavailable = size > self.max_bytes
        if unavailable:
            body = ""
            size = 0
        item = Evidence(key, owner, kind, revision, location, body, plan, case, unavailable)
        if item not in self.entries:
            while self.entries and (
                len(self.entries) >= self.limit or self.used + size > self.max_bytes
            ):
                self._drop()
            self.entries.append(item)
            self.used += size
        fields = {
            p.name: safe(args[p.name])
            for p in INTERPRETATION
            if isinstance(args.get(p.name), str) and len(args[p.name]) <= 180
        }
        if self.guided and key in self.notes:
            self.notes[key] = self.notes[key].model_copy(update=fields)
        else:
            self.notes[key] = StateNote(owner=owner, revision=revision, evidence_id=key, **fields)
        if self.guided:
            # Supersede only the field supplied, including an intentional empty value.
            for name in fields:
                if self.refined and name == "hypothesis":
                    continue
                for other, note in self.notes.items():
                    if other != key and note.revision == revision and getattr(note, name):
                        self.notes[other] = note.model_copy(update={name: ""})
        return item

    def retrieve(self, key, current, offset=0):
        for e in reversed(self.entries):
            if e.key == key and isinstance(offset, int) and 0 <= offset < len(e.body):
                label = "current" if e.revision == current else "historical"
                return (
                    f"{label} revision {e.revision} {e.location}\n" + e.body[offset : offset + 2200]
                )
        self.misses += 1
        return ""

    def summary(self, current):
        lines = []
        for state in dict.fromkeys(e.owner for e in self.entries):
            for e in [e for e in self.entries if e.owner == state][-3:]:
                status = "current" if e.revision == current else "historical"
                excerpt = (
                    " ".join(e.body.split())
                    if not e.unavailable
                    else "[unavailable: exceeds evidence limit]"
                )
                if len(excerpt) > 235:
                    excerpt = excerpt[:115] + " … " + excerpt[-115:]
                lines.append(f"{e.owner} {e.key} {status} {e.kind} {e.location} {excerpt}")
                note = self.notes[e.key]
                fields = [
                    f"{p.name}={getattr(note, p.name)}"
                    for p in INTERPRETATION
                    if getattr(note, p.name)
                ]
                if fields:
                    lines.append("Interpretation (unconfirmed): " + " ".join(fields))
        if self.evictions:
            lines.append(f"{self.evictions} older observations evicted.")
        return "\n".join(lines)


def ranked_map(mapper, sources, issue, limit=5000):
    terms = set(re.findall(r"[a-z_]\w{2,}", issue.lower())) - {
        "the",
        "this",
        "and",
        "from",
        "with",
        "for",
        "that",
        "when",
        "not",
    }
    ranked = []
    for path, source in sources.items():
        syms = mapper.parse_file(path, source)
        matches = [s for s in syms if s["name"].lower() in terms]
        words = set(re.findall(r"\w+", source[:50000].lower()))
        calls = set(re.findall(r"\b([a-z_]\w*)\s*\(", source[:50000].lower())) & terms
        test_file = path.rsplit("/", 1)[-1].startswith("test_") or path.endswith("_test.py")
        score = (
            100 * int(path in issue)
            + 15 * min(4, len(matches))
            + min(8, len(calls) * 4)
            + 4 * int(test_file and bool(calls))
            + 6 * len(set(re.findall(r"\w+", path.lower())) & terms)
            + min(6, len(terms & words))
        )
        block = mapper._format_file(path, (matches or syms)[:6])
        if not syms:
            for n, line in enumerate(source.splitlines(), 1):
                if terms.intersection(re.findall(r"\w+", line.lower())):
                    block += f"\n  [L{n}] {line.strip()[:160]}"
                    break
        ranked.append((-score, path, block))
    return "\n".join(block for _, _, block in sorted(ranked))[:limit]
