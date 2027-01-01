# RepoPilot

RepoPilot investigates a Python issue in a Docker sandbox and proposes a Git patch. It reproduces the problem, edits a copy of the source and checks the result in a clean environment. You decide whether to apply the patch to your checkout.

**V2.6 is the stable release on `main`** (tag `repopilot-v2.6`). Start with the full profile and simple verification. Always pass a [V2 preset](configs/v2) using `--config`. Omitting it selects the legacy harness. [V3.1](https://github.com/sean-jesuharun/RepoPilot/tree/codex/repopilot-v3) is experimental.

**[Explore the interactive V2.6 architecture guide](docx/architecture/repopilot-v2.6.html)** to follow an issue from the first prompt to patch verification. Hover over a step or select it to inspect the data, tool parameters and limits. On GitHub, download the HTML file and open it in your browser. The guide works offline.

[First run](#first-run) · [Providers](#choose-a-provider) · [Your own project](#solve-an-issue-in-your-project) · [Review a patch](#review-and-apply-a-patch) · [Benchmarks](#run-a-swe-bench-task) · [Troubleshooting](#troubleshooting)

## First run

The first four steps work **without a model account or inference credits**. They use a small calculator project included in this repository. A live solve requires one provider.

### 1. Check the prerequisites

Install [Git](https://git-scm.com/downloads), [Python 3.11 or newer](https://www.python.org/downloads/) with pip and venv, and [Docker](https://docs.docker.com/get-started/get-docker/). Start Docker Desktop on Windows or macOS, or Docker Engine on Linux. Use Linux containers. The initial package install and image build need internet access.

Run these checks in a terminal with access to Docker.

```sh
git --version
docker version
docker info --format "{{.OSType}}"
```

Expect both a Docker **Client** and **Server**, and `linux` for the last command. Check Python with `py -3 --version` on Windows or `python3 --version` on macOS and Linux.

### 2. Clone the repository and create a virtual environment

```sh
git clone https://github.com/sean-jesuharun/RepoPilot.git
cd RepoPilot
```

If you already have a checkout, open a terminal at its root. Choose one activation method.

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS or Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
```

Run the remaining commands from the RepoPilot root with this environment active. In a new terminal, repeat only the activation command. If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` in place of `python` in the commands below.

### 3. Install RepoPilot and build the sandbox

```sh
python -m pip install -e ".[dev]"
python -m repopilot --help
docker build -t repopilot-sandbox:latest docker/sandbox
docker image inspect repopilot-sandbox:latest --format "{{.Id}}"
```

The CLI should list `solve` and `benchmark`. The final command should print an image ID. The editable installation includes development tools. For CLI use alone, `python -m pip install -e .` is sufficient.

The host virtual environment runs RepoPilot. The [sandbox image](docker/sandbox/Dockerfile) runs the target project with Python 3.11, Git, Make, pytest and Ruff. Installing a dependency on the host does not install it inside Docker.

### 4. Verify setup on the bundled calculator

```sh
python -m repopilot solve --repo tests/integration/fixtures/sample_repo --issue "When the divisor is zero, divide should raise DivisionByZeroError as documented. Keep ordinary division unchanged." --config configs/v2/codex-cli.yaml --profile full --dry-run
```

A dry run creates the sandbox, probes Python, discovers protected files and runs baseline tests. It can execute project code, so use a trusted checkout. It makes no model calls and saves no solve artifacts. The Codex preset works here even before you install Codex.

**One failing test is expected.** The [calculator](tests/integration/fixtures/sample_repo/src/calculator/math_ops.py) currently raises Python's built-in exception instead of its documented exception. Look for these values in the setup table.

| Field | Expected result |
| --- | --- |
| Test command | `python -m pytest` |
| Baseline classification | `failures` |
| Baseline tests | Exit 1 with `test_divide_by_zero_raises_documented_error` |
| Authentication | Codex login was not contacted |

If you see an import error, collection failure or timeout, [fix setup](#troubleshooting) before using credits.

## Choose a provider

Choose **one** route. Live solves send the issue, prompts, source excerpts and tool output to the provider and consume its allowance. The project container stays offline. Use only code you have permission to share. Keep credentials out of YAML, issue text and commits.

### Codex CLI with ChatGPT

Install [Codex CLI](https://developers.openai.com/codex/cli/) on the host and ensure it is on your PATH. Windows requires a discoverable `codex.exe`. A batch shim alone is insufficient.

```sh
codex --version
codex login
codex login status
```

Choose ChatGPT login and look for `Logged in using ChatGPT`. No RepoPilot API key is needed. The [Codex preset](configs/v2/codex-cli.yaml) requests `gpt-6.3-astra` at low effort. If your workspace uses another model, append `--model MODEL_ID` with an available ID. See the [Codex adapter guide](docx/guides/codex-cli.md) for permissions and limits.

### Vercel AI Gateway or OpenRouter

Create a key in your [Vercel AI Gateway](https://vercel.com/ai-gateway) or [OpenRouter](https://openrouter.ai/keys) account. Set the corresponding environment variable or add **only the line you need** to a local `.env` in the RepoPilot root. Replace the placeholder. An existing environment variable takes precedence.

```dotenv
AI_GATEWAY_API_KEY=replace_with_your_vercel_key
REPOPILOT_API_KEY=replace_with_your_openrouter_key
```

Check model availability and pricing before running. The presets contain model IDs used in earlier experiments. A provider may no longer offer a particular ID. Use `--model` to override it.

| Preset | Steps per task | Total tokens per task |
| --- | ---: | ---: |
| [Codex CLI](configs/v2/codex-cli.yaml) | 16 | 250,000 |
| [MiniMax M2.5 via Vercel](configs/v2/vercel-minimax-m2.5.yaml) | 80 | 1,000,000 |
| [Kimi via Vercel](configs/v2/vercel-kimi.yaml) | 16 | 250,000 |
| [OpenRouter](configs/v2/openrouter.yaml) | 80 | 1,000,000 |

To lower limits, copy the chosen preset and edit its existing `budget` section. Pass the copy to `--config`. Token limits do not cap spending in dollars.

```yaml
budget:
  max_steps: 16
  max_total_tokens: 250000
  max_step_tokens: 40000
  max_elapsed_seconds: 1800
```

### Run your first live solve

Run this once with your chosen preset. For example, replace `configs/v2/codex-cli.yaml` with `configs/v2/vercel-minimax-m2.5.yaml` for MiniMax.

```sh
python -m repopilot solve --repo tests/integration/fixtures/sample_repo --issue "When the divisor is zero, divide should raise DivisionByZeroError as documented. Keep ordinary division unchanged." --config configs/v2/codex-cli.yaml --profile full --verbose
```

Watch for reproduction, an edit and verification. A successful fix should preserve ordinary division and make the failing test pass. Inspect the [saved output](#review-and-apply-a-patch). Leave the bundled fixture unchanged so you can repeat the setup check.

## Solve an issue in your project

1. Clone the target repository separately, for example into `../my-project`. For a Git checkout RepoPilot starts from committed `HEAD`. Uncommitted changes and untracked files are excluded. Use `--base-sha COMMIT` to select a different available commit. A plain folder is copied into a temporary repository, so inspect its contents for secrets first.
2. Write the issue in `../issue.txt`. Include the observed behavior, expected behavior and a small reproduction if available. You can also pass quoted text or `--issue -` to read standard input.
3. Run the preflight below. Replace the paths and preset with yours. Check the selected Python interpreter, test command and any existing failures.

```sh
python -m repopilot solve --repo ../my-project --issue ../issue.txt --config configs/v2/codex-cli.yaml --profile full --dry-run
```

### If the project needs extra packages

The sandbox uses `network_mode: none`. Prepare dependencies **before** the solve. For example, if your target has a trusted, self-contained `requirements-dev.txt`, save this as `../my-project/Dockerfile.repopilot`. Adapt the filename, Python version and system dependencies to the project. Requirements that reference local source need a project-specific build.

```dockerfile
FROM repopilot-sandbox:latest
COPY requirements-dev.txt /tmp/requirements-dev.txt
RUN python -m pip install --no-cache-dir -r /tmp/requirements-dev.txt
```

```sh
docker build -t my-project-repopilot:local -f ../my-project/Dockerfile.repopilot ../my-project
```

Keep secrets out of the build context with a suitable `.dockerignore`. Copy your provider preset to `my-project.yaml` in the RepoPilot root. Merge these settings into it, keeping the model, budget and verification sections. Use a test path that exists in the target. Omit `test_command` to use discovery.

```yaml
sandbox:
  docker_image: my-project-repopilot:local
  network_mode: none
  timeout_seconds: 300
test_command: python -m pytest tests
```

Repeat the dry run using `--config my-project.yaml`. Use that same config for the live run.

### Start the live run

Once setup looks right, remove `--dry-run`. This example uses the standard image and the Codex preset.

```sh
python -m repopilot solve --repo ../my-project --issue ../issue.txt --config configs/v2/codex-cli.yaml --profile full --verbose
```

## Review and apply a patch

Open the run directory printed by the CLI. V2 saves each attempt under `repopilot_runs/v2/<run-id>/`. With `--output-dir PATH`, the directory is `PATH/v2/<run-id>/`.

| File | What to inspect |
| --- | --- |
| `pr_description.md` | Summary of the proposed change and checks |
| `patch.diff` | Exact edits to review before applying |
| `trace.json` | Final state, stop reason, model calls, tool results and verification evidence. Treat it as private. |

A stopped run can contain an empty or partial patch. Check the final state and test evidence even when a diff exists. A local pass covers only the selected checks.

To read the timeline, replace `RUN_ID` with the directory name from your run. The second command shows just verification events.

```sh
python -m repopilot inspect-trace repopilot_runs/v2/RUN_ID/trace.json
python -m repopilot inspect-trace repopilot_runs/v2/RUN_ID/trace.json --filter-state verify
```

For a **Git target**, start from a clean checkout of the same base commit. Substitute the absolute patch path for your run. The first two commands only inspect the checkout and patch.

```sh
git -C ../my-project status --short
git -C ../my-project apply --check "/absolute/path/to/patch.diff"
```

After reviewing the patch and confirming the check succeeded, apply it on a new branch. Run the target project's tests in its own environment before committing.

```sh
git -C ../my-project switch -c review/repopilot-fix
git -C ../my-project apply "/absolute/path/to/patch.diff"
git -C ../my-project diff
```

## Verification in v2.6

The full workflow prepares a baseline, investigates the issue, confirms a reproduction, edits the sandbox copy and verifies the patch in a clean environment. Checks include replaying the reproduction, syntax, configured lint, repository tests and patch integrity.

- **Simple** is the default. Identical existing failures can pass with warnings. New failures and failed required tests block approval.
- **Contextual** adds issue-specific checks and can use a bounded model reviewer for ambiguous results. This can consume extra allowance.

To enable contextual verification, change the existing `verification` section in a copy of your preset and keep `--profile full`.

```yaml
harness_revision: v2
verification:
  mode: contextual
```

Optional reviewer limits are `timeout_seconds` (60), `max_tokens` (20,000) and `output_tokens` (1,024). These defaults are also the maxima. For older configs remove `review`, `verification_policy` and top-level `verification_mode`. Use tag `repopilot-v2.5` to reproduce retired strict, proof or shadow runs.

## Run a SWE-bench task

This optional workflow uses a dedicated image per issue. The following example uses the bundled [Django 11099 task](benchmarks/tasks/django_11099.jsonl). Check that your Docker host supports the image's x86-64 architecture.

```sh
docker pull swebench/sweb.eval.x86_64.django_1776_django-11099:latest
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --config configs/v2/codex-cli.yaml --profile full --limit 1 --dry-run
```

For independent grading, build the [scorer](docker/scorer/Dockerfile) and run the following **live** command. Only use trusted inputs and scoring images because the scorer accesses the host Docker socket.

```sh
docker build -t repopilot-swebench-scorer:5.0.2 docker/scorer
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --config configs/v2/codex-cli.yaml --profile full --limit 1 --evaluate --scorer docker
```

Look under `benchmarks/results/runs/v2/<run-id>/full/` for `results.json`, predictions, traces and grading logs. RepoPilot's local decision and the official SWE-bench result can differ. See the [benchmark guide](docx/guides/benchmarks.md) for interpreting results.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| `No module named repopilot` | Activate the correct environment and rerun the editable install from the RepoPilot root. |
| Docker connection or permission error | Check that `docker version` shows a server and your current user can access the selected Docker engine. |
| Sandbox image missing | Rebuild the exact tag named by `sandbox.docker_image`. Benchmark tasks require their own images. |
| Import error, no tests collected or inconclusive baseline | Check the dry-run interpreter, install dependencies in the image and verify the test path. |
| Codex executable or authentication error | Check `codex --version` and `codex login status` in the same terminal. On Windows check `Get-Command codex.exe`. |
| Missing API key or unavailable model | Verify the preset, current working directory, environment variable and model access. A dry run does not validate live credentials. |
| Budget exhausted or repeated attempts | Read the stop reason and last tool errors in `trace.json` before spending credits on a retry. |
| Patch will not apply | Check the target checkout, base commit and local changes. Use the absolute path to the patch from the matching run. |

## Development

Run these checks in the RepoPilot environment. The full suite needs Docker and the sandbox image. The first command selects the smaller suite without integration tests.

```sh
python -m pytest -q -m "not integration and not docker"
python -m ruff check src tests
python -m ruff format --check src tests
python -m pytest -q
```

Explore the [source](src/repopilot), [tests](tests), [provider presets](configs/v2), [Docker builds](docker) and [documentation index](docx/README.md). The [V2.6 validation record](docx/architecture/verification-validation.md) covers release testing. Historical replay scripts have additional prerequisites described in the [benchmark guide](docx/guides/benchmarks.md).
