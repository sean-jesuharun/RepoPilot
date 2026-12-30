"""Policy boundaries for the public v2.6 interface."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from click import BadParameter

from repopilot.cli import build_config
from repopilot.models import HarnessConfig
from repopilot.telemetry.storage import manifest
from repopilot.verification.engine import build_verifier
from tests.orchestrator.test_simple_verification import A, suite


@pytest.mark.parametrize("mode", ["simple", "contextual"])
def test_yaml_mode_and_roundtrip(tmp_path, mode):
    path = tmp_path / "run.yaml"
    path.write_text(f"harness_revision: v2\nverification:\n  mode: {mode}\n")
    cfg, profile = build_config(path, profile="full")
    assert profile == "full"
    assert cfg.verification.mode == mode
    assert HarnessConfig.model_validate_json(cfg.model_dump_json()).model_dump() == cfg.model_dump()
    loop = SimpleNamespace(
        config=cfg,
        base_check=suite(A),
        issue_text="See tests/demo.py::test_demo",
        outcome=SimpleNamespace(base_sha="b"),
    )
    verifier = build_verifier(cfg)
    status, info = verifier.accept(loop, suite(A))
    if mode == "simple":
        assert status == "known" and info["existing_failures"] == [A]
    else:
        assert status == "inconclusive" and info["missing"] == ["tests/demo.py::test_demo"]
    assert verifier.compare(suite(), suite(A)) == "regression"


@pytest.mark.parametrize(
    "key",
    ["verification_policy: strict", "review: {mode: assist}", "verification_mode: contextual"],
)
def test_config_migration_error(tmp_path, key):
    path = tmp_path / "old.yaml"
    path.write_text(f"harness_revision: v2\n{key}\n")
    with pytest.raises(BadParameter, match=r"verification\.mode"):
        build_config(path, profile="full")


def test_simple_isolation():
    program = """
import sys
from repopilot.models import HarnessConfig
from repopilot.orchestrator.agent_loop import AgentLoop
loop=AgentLoop(HarnessConfig(harness_revision='v2'),None,'issue',llm=object())
assert loop.verifier.__class__.__name__=='SimpleVerifier'
assert not any(n.startswith('repopilot.verification.contextual') for n in sys.modules)
"""
    subprocess.run([sys.executable, "-B", "-c", program], check=True, timeout=30)


def test_reviewer_limits_are_recorded_only_for_contextual_runs():
    limits = dict(max_tokens=8192, timeout_seconds=45, output_tokens=512)
    cfg = HarnessConfig(harness_revision="v2", verification=dict(mode="contextual", **limits))
    assert manifest(cfg, "full")["reviewer_limits"] == limits
    for other in (HarnessConfig(), HarnessConfig(harness_revision="v2")):
        assert "reviewer_limits" not in manifest(other, "full")


@pytest.mark.parametrize("config", ["v2/openrouter", "v2/codex-cli", "v2/vercel-kimi"])
def test_shipped_default(config):
    cfg = HarnessConfig.from_yaml(Path("configs") / f"{config}.yaml")
    assert cfg.v2 and cfg.verification.mode == "simple"


def test_minimax_full_preset():
    cfg, profile = build_config(Path("configs/v2/vercel-minimax-m2.5.yaml"), profile="full")
    assert profile == "full" and cfg.v2 and cfg.verification.mode == "simple"
    assert cfg.model.provider == "vercel"
    assert cfg.model.model_name == "minimax/minimax-m2.5"
    assert cfg.model.base_url == "https://ai-gateway.vercel.sh/v1"
    assert cfg.budget.max_steps == 80
    assert cfg.budget.max_total_tokens == 1_000_000
    assert cfg.sandbox.network_mode == "none"


def test_kimi_comparison_preset():
    kimi, _ = build_config(Path("configs/v2/vercel-kimi.yaml"), profile="full")
    codex, _ = build_config(Path("configs/v2/codex-cli.yaml"), profile="full")
    assert kimi.model.provider == "vercel"
    assert kimi.model.model_name == "moonshotai/kimi-k2.7-code"
    assert kimi.model.base_url == "https://ai-gateway.vercel.sh/v1"
    assert kimi.budget == codex.budget
    assert kimi.sandbox == codex.sandbox
    assert kimi.verification == codex.verification
    assert kimi.model.max_completion_tokens == codex.model.max_completion_tokens


def test_duplicate_identity_is_per_run():
    cfg = HarnessConfig(harness_revision="v2")
    v = build_verifier(cfg)
    loop = SimpleNamespace(candidate="one", example=SimpleNamespace(key="example"))
    v.remember_failure(loop)
    assert v.duplicate_reason(loop) and loop.check_status == "inconclusive"
    assert not build_verifier(cfg).duplicate_reason(loop)
    loop.example.key = "new"
    assert not v.duplicate_reason(loop)
    loop.example.key = "example"
    loop.candidate = "two"
    assert not v.duplicate_reason(loop)
