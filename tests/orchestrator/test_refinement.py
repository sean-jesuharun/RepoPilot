import pytest

from repopilot.models import HarnessConfig


def refined():
    return HarnessConfig(harness_revision="v2", investigation_mode="guided", guidance_version=2)


def test_versions():
    cfg=refined()
    cfg.validate_revision("full")
    assert cfg.release=="v3.1"
    assert HarnessConfig.model_validate_json(cfg.model_dump_json()).refined
    assert "guidance_version" not in HarnessConfig().model_dump()
    with pytest.raises(ValueError):
        HarnessConfig(guidance_version=2).validate_revision("full")
    with pytest.raises(ValueError):
        cfg.validate_revision("custom")
