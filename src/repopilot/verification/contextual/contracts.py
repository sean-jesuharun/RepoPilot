"""Immutable, versioned review records. No assessment carries a verdict."""

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Identity(Record):
    version: Literal[1] = 1
    policy: Literal["v2.3", "v2.4", "v2.6"] = "v2.6"
    attempt: str
    base: str
    image: str
    plan: str
    scope: str
    issue: str
    candidate: str
    example: str
    configuration: str
    baseline: str


class Fact(Record):
    id: str
    kind: Literal[
        "issue", "example", "patch", "failure", "base", "test", "inventory", "case", "result"
    ]
    text: str
    source: str
    digest: str
    complete: bool = True


class Finding(Record):
    id: str
    reason: Literal[
        "scope",
        "execution",
        "reproduction",
        "syntax",
        "lint",
        "required",
        "missing_test",
        "new_failure",
        "changed_failure",
        "known_failure",
        "missing_case",
        "circular",
        "unclassified",
    ]
    subject: str
    origin: Literal["suite", "issue", "operator", "example", "harness"]
    severity: Literal["block", "ambiguous"]
    refs: tuple[str, ...] = ()


class Snapshot(Record):
    identity: Identity
    execution: str
    original: str
    suite: str
    passed: bool
    findings: tuple[Finding, ...]
    facts: tuple[Fact, ...]
    outcomes: str

    @property
    def key(self):
        return fingerprint([self.identity.model_dump(), self.outcomes])


class Assessment(Record):
    finding_id: str
    interpretation: Literal[
        "example_reference",
        "diagnostic_literal",
        "evidence_link",
        "possible_contract_conflict",
        "possibly_unrelated",
        "likely_regression",
        "insufficient_evidence",
    ]
    support: tuple[str, ...] = Field(max_length=8)
    counterevidence: tuple[str, ...] = Field(max_length=8)
    suggestion: Literal[
        "validate_link", "strengthen_example", "inspect_regression", "request_review", "abstain"
    ]
    summary: str = Field(max_length=300)


class Response(Record):
    schema_version: Literal[1]
    packet_id: str
    assessments: tuple[Assessment, ...] = Field(min_length=1, max_length=4)


class Decision(Record):
    verdict: str
    action: Literal["complete", "original", "review_required", "strengthen_example"]
    blockers: tuple[str, ...]
    reason: str
    proven: tuple[str, ...] = ()
