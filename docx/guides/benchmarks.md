# Running and reading SWE-bench experiments

Run commands from the repository root after the [development setup](../../README.md#first-run). The [task directory](../../benchmarks/tasks) contains single-issue JSONL files. Each task uses its own SWE-bench environment. Have the corresponding Docker image available before testing.

## Check one task

```sh
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --config configs/v2/codex-cli.yaml --profile full --limit 1 --dry-run
```

This checks setup and baseline tests. Remove `--dry-run` to make live model calls. Use `--max-workers 1` when managing a limited allowance.

## Grade a patch during a live run

The separate [scorer](../../docker/scorer/Dockerfile) uses the host Docker socket. Only run trusted scoring images and inputs. The scorer has access to the host Docker daemon.

```sh
docker build -t repopilot-swebench-scorer:5.0.2 docker/scorer
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --config configs/v2/codex-cli.yaml --profile full --evaluate --scorer docker --output-dir benchmarks/results/runs/django-11099-codex-simple-01
```

Without `--evaluate` you get RepoPilot's local decision only. The example above starts a new solve. It consumes provider allowance.

## Compare Kimi and Codex on Django 11099

Both models previously resolved this task on different harness versions. For a matched comparison, run both presets on the same v2.6 checkout with the same task image and scorer. The commands below consume provider allowance. Use `--dry-run` in place of `--evaluate` for setup only.

```sh
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --config configs/v2/vercel-kimi.yaml --profile full --evaluate --output-dir benchmarks/results/runs/django-11099-kimi-simple-01
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --config configs/v2/codex-cli.yaml --profile full --evaluate --output-dir benchmarks/results/runs/django-11099-codex-simple-01
```

Compare official resolution, local verdict, model calls, reported tokens and elapsed time. Both presets allow 16 steps, 250,000 total tokens and 30 minutes. Kimi inherits the historical 13-second request spacing. Account for this delay when interpreting elapsed time. Token accounting also varies by provider. One issue is a workflow check and cannot establish a model ranking.

## Find a result

New benchmarks default to `benchmarks/results/runs/`. For named campaigns use `<project>-<issue>-<provider>-<mode>-<attempt>` as in the example. The v2 runner appends `v2/<run-id>/full/` to the output directory. Start with `summary.md` and `results.json`, then inspect the task's `patch.diff` and `trace.json`. Keep the entire run together, including predictions and grading logs.

- Use `python -m repopilot inspect-trace <trace.json>` to compare saved request hashes.
- Use `python -m repopilot.verification.contextual.replay <trace.json>` for offline contextual decision replay.
- Use `python benchmarks/run_ablation.py compare first/results.json second/results.json` to compare compatible saved profiles. The original ablations used the legacy harness. The v2 presets require full capabilities.

## Published comparisons

The original Kimi reports cover [Django 11099](../../benchmarks/results/reports/v1/django-11099.md), [Flask 4045](../../benchmarks/results/reports/v1/flask-4045.md), [Matplotlib 23299](../../benchmarks/results/reports/v1/matplotlib-23299.md), [pytest 9359](../../benchmarks/results/reports/v1/pytest-9359.md) and [xarray 4094](../../benchmarks/results/reports/v1/xarray-4094.md). See the [experiment index](../README.md#experiments) for v2.

## Private archives

A clone contains reports and task inputs. Raw artifacts can include source and model requests and are ignored by Git. On the original workstation, `benchmarks/results/v1/` contains pilots, Kimi runs and analysis. The `v2.1/` through `v2.6/` directories group historical campaigns by version and purpose. Their internal paths and recorded commands reflect the original layout.

For old references, use the [path map](../../benchmarks/manifests/path-map.json). Replace the longest matching path prefix, matching complete path components. Apply this before checking the original [v1 hashes](../../benchmarks/manifests/v1-checksums.json). The original comparison files stay inside the private archives. The published copies are for readers. Git history at `83834da` preserves the previous tracked layout.

Optional historical tests require the matching private traces and cached Docker task images. With these available, run `python -m pytest -q tests -o "python_files=test_*.py replay_*.py"`. The normal test discovery pattern excludes these replay files.
