import pytest

from repopilot.models import HarnessConfig


def refined():
    return HarnessConfig(harness_revision="v2", investigation_mode="guided", guidance_version=2)


def test_versions():
    cfg = refined()
    cfg.validate_revision("full")
    assert cfg.release == "v3.1"
    assert HarnessConfig.model_validate_json(cfg.model_dump_json()).refined
    assert "guidance_version" not in HarnessConfig().model_dump()
    with pytest.raises(ValueError):
        HarnessConfig(guidance_version=2).validate_revision("full")
    with pytest.raises(ValueError):
        cfg.validate_revision("custom")


def test_frequency_oracle():
    from collections import Counter
    from random import Random

    from repopilot.context.guidance import Investigation
    from repopilot.context.notes import Notebook

    rng = Random(123)
    v = Investigation(True)
    history = []
    b = Notebook()
    for i in range(250):
        key = rng.choice(["a1", "a2", "b1"])
        a = rng.randint(1, 100)
        z = a + rng.randrange(50)
        ok = i % 7 != 0
        meta = dict(path=key[0], start_line=a, end_line=z, snapshot=key)
        v.record(b.add("PATCH", "read_file_lines", str(i), {}, "x"), ok, meta, {})
        history.append([(key, x) for x in range(a, z + 1)] if ok else [])
        freq = Counter(x for group in history[-12:] for x in group)
        actual = v.activity(str(i))
        assert actual["read_lines"] == freq.total()
        assert actual["previously_returned"] == sum(n - 1 for n in freq.values())
    v.record(b.entries[-1], True, {}, {})
    assert v.activity("")["unknown"] == 1
