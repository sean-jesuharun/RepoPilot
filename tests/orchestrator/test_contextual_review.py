import json
from types import SimpleNamespace as NS

import pytest

from repopilot.models import HarnessConfig
from repopilot.orchestrator.review.facts import collect
from repopilot.orchestrator.verification import classify
from repopilot.telemetry.storage import manifest

NAME = "tests/test_core.py::test_example"


def make_loop(issue="Parse inputs safely", mode="assist", **kw):
    cfg = HarnessConfig(harness_revision="v2", review=dict(mode=mode), **kw)
    good = classify(0, f"{NAME} PASSED\n1 passed in 1s", scope="pytest", plan="p")
    return NS(
        config=cfg,
        issue_text=issue,
        base_check=good,
        last_check=good,
        outcome=NS(base_sha="sha"),
        run_id="r",
        plan=NS(image_id="image", fingerprint="p", command="pytest"),
        example=NS(
            key="example", script="assert parse(0) == 1", expected_error="AssertionError: wrong"
        ),
        candidate=NS(key="patch", patch="+return 1"),
        check_status="inconclusive",
    )


def snapshot(loop, missing=(), **kwargs):
    opts = dict(
        passed=False,
        symptom=True,
        syntax=[],
        lint={},
        suite="passed",
        evidence=dict(missing=list(missing), circular_assertions=[]),
    )
    return collect(loop, **{**opts, **kwargs})


def red(reason="AssertionError: wrong"):
    return classify(
        1, f"{NAME} FAILED\nFAILED {NAME} - {reason}\n1 failed in 1s", scope="pytest", plan="p"
    )


def test_config():
    cfg = HarnessConfig()
    assert "review" not in cfg.model_dump()
    assert "review" not in json.loads(cfg.model_dump_json())
    assert manifest(cfg, "full")["policy_revision"] == "v2.2"
    cfg = make_loop().config
    assert manifest(cfg, "full")["policy_revision"] == "v2.4"
    with pytest.raises(ValueError):
        cfg.validate_revision("custom")
    with pytest.raises(ValueError):
        HarnessConfig(review={"mode": "assist"}).validate_revision("full")
    with pytest.raises(ValueError):
        HarnessConfig(review={"mode": "assist", "max_tokens": 20001})


def test_multiple_blockers():
    loop = make_loop(required_tests=(NAME,))
    loop.last_check = red()
    snap = snapshot(
        loop, ["parse(1)"], syntax=["broken.py"], lint={"other.py": False}, symptom=False
    )
    assert {i.reason for i in snap.findings} == {
        "required",
        "new_failure",
        "syntax",
        "lint",
        "reproduction",
        "missing_case",
    }
    with pytest.raises(ValueError):
        snap.passed = True


def test_identity_and_changed_cause():
    loop = make_loop()
    loop.base_check = loop.last_check = red()
    a = snapshot(loop)
    assert a.findings[0].reason == "known_failure"
    loop.last_check = red().model_copy(update=dict(duration_ms=100))
    assert snapshot(loop).key == a.key
    loop.last_check = red("ValueError: invalid")
    b = snapshot(loop)
    assert a.key != b.key and b.findings[0].reason == "changed_failure"
    loop.last_check = classify(0, "1 passed in 1s")
    assert any(f.reason == "scope" for f in snapshot(loop).findings)
