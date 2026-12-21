"""Ablation benchmark runner (plan §18).

The implementation lives in ``repopilot.benchmark`` so the ``repopilot benchmark``
command can use it. This script runs it and adds a comparison of saved results.

Usage:
    # Run one profile (same options as `repopilot benchmark --help`):
    python benchmarks/run_ablation.py run --tasks tasks.jsonl --profile full --evaluate

    # Compare saved profiles (the spec's benchmark table):
    python benchmarks/run_ablation.py compare benchmarks/results/*/results.json
"""

from __future__ import annotations

import sys
from pathlib import Path

from repopilot.benchmark import BenchmarkResults, render_comparison
from repopilot.cli import main as repopilot_main


def compare(paths: list[str]) -> str:
    """Markdown table comparing saved ``results.json`` files, in the order given."""
    results = [
        BenchmarkResults.model_validate_json(Path(p).read_text(encoding="utf-8")) for p in paths
    ]
    return render_comparison(results)


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "compare":
        print(compare(sys.argv[2:]))
    elif len(sys.argv) >= 2 and sys.argv[1] == "run":
        repopilot_main(["benchmark", *sys.argv[2:]], prog_name="run_ablation.py run")
    else:
        print(__doc__)
        sys.exit(2)
