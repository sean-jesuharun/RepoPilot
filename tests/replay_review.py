"""Offline characterization. Ignore evaluator files and never execute historical scripts."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from repopilot.models import HarnessConfig
from repopilot.orchestrator.examples import Example
from repopilot.orchestrator.review import facts, policy, proofs
from repopilot.orchestrator.verification import CheckResult, acceptance
from repopilot.telemetry.storage import digest

CASES = {
    "pylint-dev__pylint-5859": ("passed", "passed"),
    "scikit-learn__scikit-learn-13584": ("passed", "passed"),
    "sympy__sympy-12481": ("regression", "regression"),
    "pallets__flask-4992": ("passed", "inconclusive"),
    "pallets__flask-4045": ("regression", "regression"),
    "django__django-11099": ("passed", "passed"),
    "pytest-dev__pytest-9359": ("inconclusive", "inconclusive"),
    "pydata__xarray-4094": ("passed", "inconclusive"),
    "matplotlib__matplotlib-23299": ("inconclusive", "inconclusive"),
}


@pytest.mark.parametrize("task", CASES)
def test_local_verdict(task):
    root = Path("benchmarks/results/v22_gpt_campaign_01")
    attempts = [json.loads(p.read_bytes()) for p in root.glob(f"*/v2/*/full/{task}/trace.json")]
    (trace,) = [t for t in attempts if t["total_tokens"]]

    def last(kind):
        return next(e["data"] for e in reversed(trace["events"]) if e["event_type"] == kind)

    base = CheckResult.model_validate(last("base_check"))
    check = CheckResult.model_validate(last("check")["result"])
    suite, reasons = acceptance(
        base, check, HarnessConfig(harness_revision="v2"), trace["base_sha"], trace["issue"]
    )
    assert reasons["missing"] == last("acceptance")["missing"]
    assert reasons["unresolved"] == last("acceptance")["unresolved"]
    assert last("verification")["reproduction"] == "passed"
    verdict = suite if last("case_evidence")["complete"] else "inconclusive"
    assert (suite, verdict) == CASES[task]
    assert trace["check_verdict"] == verdict
    # Reconstruct public observations only. The historical record is missing the new
    # execution identity, inventory, observer results and protected source snippets.
    verification = last("verification")
    assert (
        verification["candidate"]
        == check.revision
        == trace["candidate_hash"]
        == digest(trace["patch_diff"])
    )
    assert verification["base"] == base.revision == trace["base_sha"]
    plan = SimpleNamespace(**last("execution_plan"))
    example = last("example")
    args = next(
        e["data"]["arguments"]
        for e in trace["events"]
        if e["event_type"] == "tool_call"
        and e["data"].get("correlation_id") == example["correlation_id"]
    )
    case = Example(args["script"], args["expected_error"], plan.fingerprint)
    assert case.key == example["id"] == verification["case"]
    for mode in ("proof", "assist"):
        loop = SimpleNamespace(
            base_check=base,
            last_check=check,
            plan=plan,
            outcome=SimpleNamespace(base_sha=trace["base_sha"]),
            issue_text=trace["issue"],
            config=HarnessConfig(harness_revision="v2", review={"mode": mode}),
            run_id="offline",
            candidate=SimpleNamespace(key=check.revision, patch=trace["patch_diff"]),
            example=case,
            check_status=verdict,
        )
        snap = facts.collect(
            loop,
            passed=verification["passed"],
            symptom=True,
            evidence=last("case_evidence"),
            syntax=verification["syntax_errors"],
            lint=verification["lint"],
            suite=suite,
        )
        assert not proofs.links(loop, snap)
        assert policy.decide(snap).verdict == verdict
        if mode == "assist":
            print(task, trace["total_tokens"], [f.reason for f in snap.findings])
