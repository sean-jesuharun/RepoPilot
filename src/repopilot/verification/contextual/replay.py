"""Offline decision replay. Never used to select candidates or authorize a pass."""

import json

from .contracts import Snapshot, fingerprint
from .packet import build, clean, parse, serialize
from .policy import decide


def record(
    snapshot,
    answer,
    proven,
    confirmation,
    repair,
    secrets,
    *,
    context="patch_complete",
    shadow=False,
    validation=None,
):
    data = dict(
        snapshot=snapshot.model_dump(mode="json"),
        answer=answer.model_dump(mode="json") if answer else None,
        proven=list(proven),
        confirmation=confirmation,
        repair=repair,
        context=context,
        shadow=shadow,
        validation=validation,
    )
    if not clean(data, secrets) or len(json.dumps(data)) > 14000:
        return {"incomplete": True}
    return {"data": data, "digest": fingerprint(data)}


def replay(record, *, shadow_response=None):
    """Re-evaluate recorded evidence, optionally with an offline shadow response.

    Digests detect accidental corruption. They do not attest to the source of a file.
    """
    try:
        if not isinstance(record, dict) or set(record) != {"data", "digest"}:
            return None
        data = record["data"]
        if not clean(data) or fingerprint(data) != record["digest"]:
            return None
        snap = Snapshot.model_validate_json(serialize(data["snapshot"]))
        if any(not f.complete or f.digest != fingerprint(f.text) for f in snap.facts):
            return None
        if data["proven"] and data["confirmation"] != snap.key:
            return None
        raw = shadow_response
        if raw is None and data["answer"] is not None:
            raw = serialize(data["answer"])
        answer = None
        if raw is not None:
            packet = build(snap)
            if not packet:
                return None
            answer = parse(raw, packet)
        if snap.identity.policy in ("v2.4", "v2.6") and data["proven"] and answer is not None:
            from .roundtrip import match

            chain = match(snap)
            if (
                not chain
                or data.get("validation") != {**chain.reference(), "outcome": "confirmed"}
                or not all(
                    a.suggestion == "validate_link" and a.interpretation == "evidence_link"
                    for a in answer.assessments
                )
            ):
                return None
        return decide(
            snap,
            tuple(data["proven"]),
            answer.assessments if answer else (),
            repair=data["repair"],
            context=data["context"],
            shadow=data["shadow"] and shadow_response is None,
        )
    except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
        return None


def report(trace):
    """Read completed decisions only. Truncated or absent evidence is explicit."""
    results = []
    for e in trace.events:
        if e.event_type != "verification_decision":
            continue
        event = e.data
        records = [
            x.data
            for x in trace.events
            if x.event_type == "review_evidence"
            and x.data.get("execution") == event.get("execution")
        ]
        decision = None
        if len(records) == 1 and not records[0].get("redacted"):
            record = records[0].get("record")
            decision = replay(record)
            if decision:
                snap = record["data"]["snapshot"]
                if (
                    snap["execution"] != event.get("execution")
                    or snap["identity"]["candidate"] != event.get("candidate")
                    or decision.model_dump(mode="json") != event.get("decision")
                ):
                    decision = None
        results.append(decision.model_dump(mode="json") if decision else "replay_incomplete")
    return results or ["replay_incomplete"]


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    from repopilot.models import ExecutionTrace

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    args = parser.parse_args()
    print(json.dumps(report(ExecutionTrace.model_validate_json(args.trace.read_bytes())), indent=2))
