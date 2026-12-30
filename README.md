# RepoPilot

RepoPilot takes a Python repository and an issue description, investigates the problem in Docker, and produces a proposed patch with a record of how it was checked. You review the diff before applying it.

**v2.6** uses the full workflow and offers two verification modes. Pass a [v2 configuration](configs/v2) explicitly. Omitting the config selects the legacy harness.

**V3 guided investigation** is an [opt-in pilot](docx/guides/guided-investigation.md) for the full profile with simple verification. It adds investigation notes, activity summaries and recovery guidance. Existing configurations keep their current behaviour.

[Codex setup](docx/guides/codex-cli.md) · [Benchmarks and results](docx/guides/benchmarks.md) · [Documentation index](docx/README.md)

## First run

Use Python 3.11 or newer, Git and a running Docker engine with Linux containers. From the repository root, activate a virtual environment and run these commands.

```sh
python -m pip install -e ".[dev]"
docker build -t repopilot-sandbox:latest docker/sandbox
python -m repopilot --help
```

The [sandbox](docker/sandbox/Dockerfile) includes Git, Make, pytest and Ruff. For projects with other dependencies, prepare an image with those dependencies installed and set `sandbox.docker_image` in your config. The target container runs offline.

### Check setup without using model credits

Replace the example path and issue with your own. Use a trusted local checkout. A dry run can execute repository setup and tests.

```sh
python -m repopilot solve --repo ./my-project --issue "Reject empty names in the parser" --config configs/v2/codex-cli.yaml --profile full --dry-run
```

Check the baseline test command and environment before continuing. If imports fail, fix the image or test command first.

### Choose a provider and solve

| Configuration | Authentication | Default limits per task |
| --- | --- | --- |
| [Codex CLI](configs/v2/codex-cli.yaml) | Install the CLI, sign in with ChatGPT and check `codex login status` | 16 steps, 250,000 tokens, 30 minutes |
| [MiniMax M2.5 via Vercel](configs/v2/vercel-minimax-m2.5.yaml) | Set `AI_GATEWAY_API_KEY` in your environment or local `.env` | 80 steps, 1,000,000 tokens, 60 minutes |
| [Kimi K2.7 Code via Vercel](configs/v2/vercel-kimi.yaml) | Set `AI_GATEWAY_API_KEY` in your environment or local `.env` | 16 steps, 250,000 tokens, 30 minutes |
| [OpenRouter](configs/v2/openrouter.yaml) | Set `REPOPILOT_API_KEY` in your environment | 80 steps, 1,000,000 tokens |

Review the configured model and select one available to your account with `--model`. Live runs consume provider allowance and send model-visible repository content and tool outputs to the provider. Keep credentials out of YAML and only use repositories you are authorized to share.

```sh
python -m repopilot solve --repo ./my-project --issue "Reject empty names in the parser" --config configs/v2/codex-cli.yaml --profile full
```

The issue can also be a file path or `-` for standard input. Open `repopilot_runs/v2/<run-id>/` and review `patch.diff`, `pr_description.md` and `trace.json`. A stopped run can have a partial or empty patch. Treat traces as private.

## Verification in v2.6

The full workflow sets up the environment, explores the code, reproduces the issue, edits a sandbox copy and verifies the candidate in a clean environment. Verification rechecks the reproduction, syntax, configured lint and repository tests, compares the results with the original checkout and checks patch integrity.

| Mode | When to use it |
| --- | --- |
| `simple` (default) | Check the selected tests and reproduction without a reviewer. Identical existing failures may pass with warnings. New failures and failed required tests block approval. |
| `contextual` | Also check issue-specific requirements and ambiguous failures. A bounded reviewer can request more evidence. This can consume additional model allowance. |

To switch, copy a v2 preset and edit its existing `verification` section. Keep `--profile full`.

```yaml
harness_revision: v2
verification:
  mode: contextual
```

Optional contextual limits under `verification` are `timeout_seconds` (60), `max_tokens` (20,000) and `output_tokens` (1,024). These defaults are also the maxima. A local pass covers the selected checks. SWE-bench evaluates patches independently.

For older configs, remove `review`, `verification_policy` and top-level `verification_mode`. Use `simple` for the old simple policy or `contextual` for assisted review. Use the `repopilot-v2.5` tag to reproduce standalone strict, proof or shadow runs.

## Repository guide

| Location | Contents |
| --- | --- |
| [src/repopilot](src/repopilot) | CLI, agent workflow, model adapters, sandbox, verification and reporting |
| [configs/v2](configs/v2) | Current provider presets |
| [configs/legacy](configs/legacy) | Original defaults, ablation profiles and historical Vercel presets |
| [docker](docker) | Separate build contexts for the project sandbox and SWE-bench scorer |
| [benchmarks/tasks](benchmarks/tasks) | Six single-issue SWE-bench task files named `project_issue.jsonl` |
| [benchmarks/results/reports](benchmarks/results/reports) | Published historical comparisons. Raw runs stay local. |
| [docx](docx/README.md) | Markdown guides, architecture and experiment reports |
| [tests](tests) | Unit tests, Docker integration tests and optional historical replays |

## Development

```sh
python -m pytest -q -m "not integration and not docker"
python -m ruff check src tests
python -m ruff format --check src tests
```

Run `python -m pytest -q` with Docker and the sandbox image for the standard suite. Historical `replay_*.py` checks have additional local prerequisites described in the [benchmark guide](docx/guides/benchmarks.md). See the [v2.6 validation record](docx/architecture/verification-validation.md) for the scope of testing.
