# RepoPilot — Verified Findings & Plan Amendments

> **Purpose:** Corrections to `IMPLEMENTATION_PLAN.md`. Each one was checked by running something on the dev machine, reading the plan's own text, or reading the primary source (SWE-bench dataset and source, docker-py, Ollama and OpenRouter docs).
>
> **Precedence when building:** `VERIFICATION_FINDINGS.md` (this file) > `IMPLEMENTATION_PLAN.md` > `repopilot_project_specification.md`.
> Where this file names a required change, use it instead of the plan's wording. Everything else in the plan stands.
>
> **Verified on:** 2026-11-30. Windows 11, Docker Desktop 29.9.3 (linux/amd64, WSL2 backend), image `python:3.11-slim`, ruff 0.17.6, docker-py 7.2.0, git 2.52.

---

## Quick reference: amendments by module

| Module | Finding(s) | Required change (summary) |
|---|---|---|
| 0 — Scaffolding | F9, F11c | Add the `enable_*` profile flags to the config models. Add the missing files to the directory tree. |
| 2 — LLM Client | F11b | Use `max_tokens` (not `max_completion_tokens`) for Ollama. Don't send `tool_choice` to Ollama. |
| 3 — Sandbox | F1, F2, F5, F11a | Install `git` and `make` in the image. Copy the repo into the container instead of mounting it. Create the scratchpad after the container starts. Wrap the synchronous docker-py calls in `asyncio.to_thread` and enforce timeouts with the `timeout` command. Test the network with Python, not curl. |
| 4 — Governance | F3, F4, F6 | Directories get `555`, files get `444`. Lock the parent directories too. Audit with `git status --porcelain` / `git add -A` so new and untracked files are caught. |
| 5 — Tools | F8 | In EXPLORE and REPRODUCE, writes to source files must be impossible at the OS level, or detected and reverted after every `run_command`. |
| 6 — Router | F8 | Run a check after every `run_command` that detects source changes made through the shell. |
| 9 — Hooks | F7 | No `--fix`. Fail the lint check only on errors the edit introduced (compare before and after). Lint must not fail on EXE00x, which comes from Windows mount permissions. |
| 10/11 — FSM & Agent Loop | F8, F9 | The harness checks the reproduction exit code itself. Add a transition path for profiles that have the reproduction gate turned off. Baseline still counts tampering without blocking it. |
| 13 — Reporter | F6 | Build the patch after `git add -A`, so new source files are included and `.repopilot_tmp/` is excluded. |
| 15 — Benchmark | F10 | Use the per-task SWE-bench images at `/testbed`, write predictions as JSONL, and score with the official `swebench` scorer. |

---

## F1 — The sandbox image is missing tools the plan relies on

**Evidence:** I built the plan's exact `docker/Dockerfile.sandbox` and ran `command -v` for each tool inside it:

```
git      MISSING
curl     MISSING
wget     MISSING
make     MISSING
timeout  /usr/bin/timeout
ruff     /usr/local/bin/ruff
pytest   /usr/local/bin/pytest
```

**Impact:**
- Module 4 Layer 3 (`audit_diff` and `revert_unauthorized_changes`) and Module 13 (`generate_patch_diff`) all call git, so they all fail.
- The Makefile discovery step (`make test`) fails.
- `test_container_has_no_network` passes for the wrong reason ("curl: not found").

The network block itself does work. Python `urllib.request.urlopen('http://example.com')` with `--network=none` fails with `URLError: [Errno -3] Temporary failure in name resolution`.

**Required change:**
- Add `apt-get install -y --no-install-recommends git make` to the Dockerfile.
- Rewrite the network test to use Python (`urllib` or `socket`) instead of curl.

---

## F2 — Mounting the repo hides the scratchpad folder the image creates

**Evidence:** without a mount, `/workspace/.repopilot_tmp` exists (owned by agent_user). With a host folder mounted on `/workspace`, it reports `ls: cannot access '/workspace/.repopilot_tmp': No such file or directory`.

**Required change:** `SandboxManager.create()` must run `mkdir -p .repopilot_tmp && chown agent_user` after the container starts. The Dockerfile step doesn't help when something is mounted over `/workspace`, so remove it. Under F5 nothing is mounted, but the folder must still be created inside the container's workspace.

---

## F3 — `chmod 444` does not stop the agent from changing or removing test files

This contradicts spec §4 Layer 1, which says the kernel blocks `sed`, `rm` and `echo >`.

**Evidence:** files were made `root:root` with `chmod 444`, and the commands below ran as `agent_user` (UID 1000), on both a mounted host folder and the container's own Linux file system:

| Command | Result |
|---|---|
| `echo >> tests/test_a.py` | Blocked: Permission denied |
| `sed -i ... src/pkg/test_b.py` | **Succeeded.** The file is now owned by 1000:1000. |
| `mv -f /tmp/x tests/test_a.py` (overwrite) | **Succeeded.** |
| `mv -f conftest.py conftest.gone` (rename away) | **Succeeded.** |

**Cause:** replacing, renaming or deleting a file depends on write access to its **parent folder**, not to the file. On a mounted Windows folder every directory shows as `drwxrwxrwx`.

**Required change:**
- Lock protected **directories** as `root:root` with `555`. Verified: with `555` on `tests/`, overwriting a file in it failed with Permission denied.
- Protected files that sit in agent-writable folders (`src/pkg/test_b.py`, root-level `conftest.py`, `pyproject.toml`) can't be fully protected by Layer 1. Layer 3 (F6) must catch them.
- Option: make the workspace root `root:root 755` and give the agent write access only to source package folders.

---

## F4 — `chmod 444` on the `tests/` folder breaks running the tests

**Evidence:** I applied `chmod 444` to the `tests/` directory, as the plan's `apply_os_locks` does for every protected path including folders. `agent_user` then got `cat: tests/test_a.py: Permission denied`, and `pytest` crashed with `PermissionError: [Errno 13]`.

With `555` on the folder, `pytest` passed (`1 passed`) and writing into the folder was still blocked.

**Required change:** `apply_os_locks` checks whether each path is a file or a directory: files get `444`, folders get `555`.

---

## F5 — Mounting the user's repo lets the container change the real working copy

**Evidence:** I ran `chmod 444` inside the container on a file in a mounted Windows folder. After the container ended, the host file showed as `-r--r--r--`, and Windows `attrib` showed it **Read-only (R)**. A file created on the host was also visible inside the container, so it is the same file, not a copy.

**Impact:** every run would leave the user's repo files read-only. The plan's `git checkout <base_sha>` would also run against the user's real working copy.

**Required change:** don't mount the repo. Do one of these instead:
- `docker cp` the repo into the container.
- Make a temporary `git clone` or worktree and mount that.
- For SWE-bench, use the code already in the image at `/testbed` (F10).

---

## F6 — `git diff <BASE_SHA>` leaves out files the agent creates

**Evidence:** in a test repo I changed `src/core.py` and created `src/new_helper.py` and `tests/test_new.py`:

```
git diff --name-only BASE  ->  src/core.py            (only)
git status --porcelain     ->   M src/core.py
                               ?? src/new_helper.py
                               ?? tests/
```

**Impact:** new source files would be missing from `patch.diff`, and new or added test files would slip past the Layer 3 audit.

**Required change:**
- Audit with `git status --porcelain --untracked-files=all` (catches modified, deleted and new files).
- Build the patch with `git add -A -- . ':!.repopilot_tmp'` followed by `git diff --cached <BASE_SHA>`.
- Revert unauthorized new files by deleting them, not with `git checkout`.

---

## F7 — The lint command `ruff check --fix` rewrites code the agent never touched

**Evidence:** I ran `ruff check --fix math_ops.py` (ruff 0.17.6 in the sandbox image) on a file containing `import os` and `import sys` that were never used. The output was `Found 3 errors (2 fixed, 1 remaining)`, exit code 1, and **both imports were deleted**. The remaining error was `EXE002 The file is executable but no shebang is present`, because files on a Windows mount all look executable (`-rwxrwxrwx`).

**Impact:** fixes to old code would end up in the patch, and the lint check would fail even on correct edits.

**Required change:**
- `lint_command` becomes `ruff check --no-fix --output-format=concise` with the rules pinned explicitly (e.g. `--select E9,F63,F7,F82`, or E/F).
- The hook runs lint before and after the edit and fails only on errors that are **new**.
- Never pass `--fix` inside the agent's workflow.

---

## F8 — The agent can edit source code before reproducing the bug

**Evidence (from the plan text plus F3):**
- Plan §9.1 allows `run_command` in EXPLORE and REPRODUCE.
- The blocked-command list in plan §8.2 doesn't cover `sed -i`, `>` redirects or Python file writes.
- F3 showed `sed -i` succeeds for `agent_user`.
- Post-edit hooks (plan §12) only fire after `edit_file`, so edits made through the shell skip them.
- `signal_bug_reproduced` (plan §14.2) only takes the LLM's own `evidence` text. Nothing makes the harness check the exit code itself, which is what gap G3 requires.

**Required change:**
1. After every `run_command`, take a cheap snapshot (`git status --porcelain` plus a content hash of the changed files). If source files changed during EXPLORE or REPRODUCE, revert them and return `GOVERNANCE_VIOLATION`. If they changed during PATCH, run the post-edit hooks on them.
2. The harness records the exit code and output of the latest reproduction script it ran under `.repopilot_tmp/`. `signal_bug_reproduced` is accepted only if the harness itself saw a non-zero exit, and the harness re-runs the script to confirm.

---

## F9 — The Baseline and Governance setups can't be expressed with the current design

**Evidence (from the plan text):**
- `ablation_profiles.yaml` (plan §3.0.6) sets `enable_reproduction_gate: false` for `baseline` and `governance`.
- But `AgentFSM.VALID_TRANSITIONS` (plan §13.1) has no EXPLORE → PATCH transition.
- `HarnessConfig` (plan §3.0.3) has no `enable_*` fields at all.

**Impact:** profiles A and B can't run. Also, `TaskResult.governance_violations` counts blocks, and Baseline blocks nothing, so the benchmark's "zero test-tampering" metric is always 0 for Baseline.

**Required change:**
- Add a `FeatureFlags` model (`enable_repo_map`, `enable_reproduction_gate`, `enable_post_edit_hooks`, `enable_governance_locks`, `enable_stagnation_detector`, `enable_observation_masking`) to `HarnessConfig`.
- Allow EXPLORE → PATCH only when the gate is off.
- Always run the Layer 3 audit in **passive mode** (detect and count, never revert) when governance is off. That makes tampering measurable in every profile.

---

## F10 — The benchmark plan doesn't match how SWE-bench Lite works

**Evidence:**
- **Repos in SWE-bench Lite** (HF datasets-server statistics, test split = 300 rows): django 114, sympy 77, matplotlib 23, scikit-learn 23, pytest 17, sphinx 16, astropy 6, requests 6, pylint 6, xarray 5, seaborn 4, flask 3.
- **Test commands** (from the dataset's `eval_script`):
  - django__django-10914: `./tests/runtests.py --verbosity 2 --settings=test_sqlite --parallel 1 test_utils.tests`
  - sympy__sympy-11400: `bin/test -C --verbose sympy/printing/tests/test_ccode.py`
  - So Django and sympy (191 of 300 tasks, 64%) don't use pytest. The plan's discovery chain (Appendix A) has neither and falls back to `python -m pytest`.
- **Images:** each task has its own image, e.g. `swebench/sweb.eval.x86_64.django_1776_django-10914:latest`. It is linux/amd64 and about **1,152 MB compressed** (measured from the manifest). The code is at `/testbed`, and it runs in `source /opt/miniconda3/bin/activate; conda activate testbed`.
- **Python versions differ per task:** django-10914 uses `python=3.6.13`, and a sympy task (20590) uses `python=3.9.20` (from `swebench/resources/swebench-og/*/environment.yml`). A single `python:3.11-slim` image can't serve them.
- **Scoring:** predictions are JSONL with `instance_id`, `model_name_or_path` and `model_patch`. Run `python -m swebench.harness.run_evaluation --dataset_name princeton-nlp/SWE-bench_Lite --predictions_path <p> --max_workers N --run_id <id>`. Results go to `logs/evaluation/<run_id>/`. The dataset has `FAIL_TO_PASS`, `PASS_TO_PASS` and `test_patch` fields, and `eval_script` applies the test patch (`git apply`) before running the tests.
- **Resources:** SWE-bench recommends x86_64, ≥120 GB free disk, ≥16 GB RAM and ≥8 cores. arm64 is experimental. On Windows it uses Docker Desktop with WSL2.

**Required change (Module 15 and the sandbox):**
- `SandboxManager` takes an image per task and a workspace path per task (`/testbed` for SWE-bench).
- At INIT, set up `agent_user`, the scratchpad and lint tooling in the task container. This step needs network, so do it before cutting the network, or use `docker network disconnect`.
- The test command comes from the task (SWE-bench's per-repo commands), not from discovery.
- Score through the official `swebench` scorer, not a custom "gold patch test" check.

---

## F11 — Some client and Docker details in the plan don't hold

**a) docker-py.** In docker-py 7.2.0, `Container.exec_run(self, cmd, stdout=True, stderr=True, stdin=False, tty=False, privileged=False, user='', detach=False, stream=False, socket=False, environment=None, workdir=None, demux=False)` has **no `timeout`** parameter. `APIClient` is built on `requests.sessions.Session`, so it is synchronous.
→ Wrap calls in `asyncio.to_thread(...)` and enforce timeouts with `timeout -s KILL <N> sh -c '<cmd>'` (`/usr/bin/timeout` exists in the image). Treat exit code 137 or 124 as a timeout.

**b) Ollama's OpenAI-compatible endpoint** (docs.ollama.com/api/openai-compatibility): `max_tokens` and `tools` are supported. `tool_choice` is **not** supported, and `max_completion_tokens` isn't listed.
→ The LLM client sends `max_tokens` and leaves out `tool_choice` when the provider is `ollama`.

**c) Missing files in the plan's tree (§3.0.1):** `src/repopilot/orchestrator/agent_loop.py`, `tests/orchestrator/test_agent_loop.py`, `tests/test_cli.py` and `tests/test_benchmark.py` are used by Modules 11, 12 and 15 but aren't in the Module 0 tree.
→ Create them during Module 0.

---

## Confirmed working (no change needed)

- `--network=none` blocks outbound network access (F1 evidence).
- OpenRouter (public `/api/v1/models`, 473 models), all with tool calling and `tool_choice` support:
  - `qwen/qwen3-coder`: 262,144 context
  - `deepseek/deepseek-v4.1-flash`: 1,048,576 context
  - `meta-llama/llama-3.3-70b-instruct`: 131,072 context
- `useradd -u 1000` works, and as `agent_user`, `id -u` returns `1000`.

## Dev machine (measured)

- 15.7 GB RAM total, of which 8 GB is allocated to the Docker Desktop VM. 16 CPUs. 213 GB free on C:. Python 3.11.1 and 3.14.2. git 2.52. Docker 29.9.3.
- GPU: NVIDIA RTX 3050 Ti Laptop, 4 GB video memory.
- For SWE-bench: raise the Docker memory limit (the recommendation is 16 GB) and keep `--max_workers` low.
- Real runs should use OpenRouter. Running the models locally on this GPU is not verified.

## Open item (not yet measured)

- Token budget: `max_total_tokens=200,000` over `max_steps=40` averages about 5,000 tokens per LLM call, including the full re-sent history. Measure real usage once Module 11 runs and adjust the defaults.

---

## Found during implementation

### F12 — Windows line endings and git ownership inside the container (Module 3)

**Evidence** (`repopilot-sandbox:latest`, repo copied in with `docker cp`; this machine has `core.autocrlf=true` system-wide):
- With the files owned by `agent_user`, root's `git status` fails: `fatal: detected dubious ownership in repository at '/workspace'`. After `git config --global --add safe.directory '*'` it works.
- A CRLF working tree (what a Windows checkout leaves) shows ` M src/m.py` in the container. `git -c core.autocrlf=input status` still shows ` M`.
- `git checkout -f -q <sha>` gives `status=[]` with LF content, but the files it writes are owned by `0 0` (root).

**Applied in `docker_env.py`:** copy only `.git` and check out the base commit inside the container. Then give the tree to `agent_user` (except `.git`), and set `safe.directory` for both users. Untracked files (e.g. `.env`) never enter the sandbox.

### F13 — `chmod 444` breaks executable protected files and fakes a git change (Module 4)

**Evidence:** `bin/test` (mode 755, committed) with `chown root:root` + `chmod 444`:
- `./bin/test` → `Permission denied`.
- `git diff --name-only` → `bin/test`, a mode change the agent never made, which the Layer 3 audit would flag.

With `chmod a+r,a-w` instead, the file shows `-r-xr-xr-x`, `git diff` is empty and `./bin/test` runs. pytest still passes as `agent_user` with `tests/` at `a-w` (no `__pycache__` is written, which is harmless).

**Applied in `governance.py`:** files get `chmod a+r,a-w` and folders `chmod a+rx,a-w`, so the executable bit is kept and nothing shows in `git diff`.

### F14 — The Appendix B error hash never matches on pytest output (Module 8)

**Evidence:** I ran the same failing test file twice in the sandbox image (pytest 9.2.0). The two outputs differ in only one place: the final line (`2 failed, 2 passed in 0.03s` vs `in 0.04s`). Appendix B's `compute_error_hash`, copied unchanged from the plan, gives `552ef77276c65dce` and `e5dc5d7442256d66`, so the same failure does **not** give the same hash. Shifting the failure location `src/calc/ops.py:6:` → `:9:` also changes the hash: Appendix B only normalizes the traceback form `line 6`, not pytest's `path:6:` form.

**Impact:** on pytest output, the stagnation detector (two consecutive identical error hashes) would never fire.

**Applied in `compaction.py`:** the hash is built from the parts that identify the failure: failing test IDs, the failure location, the `E` lines, and for plain tracebacks the final exception plus the innermost frame. Then the Appendix B normalizations are applied, plus `path:N:` line numbers, durations (`in Xs`), `pytest-N` temp folders and directory prefixes. Verified: both runs give the same hash; default, `-q` and `-v` output give the same hash; a different assertion value or exception type gives a different hash. The real outputs are kept as test fixtures in `tests/context/fixtures/`.

### F15 — No `edit_file` in REPRODUCE cost steps in a live run (Module 11; approved by the user)

**Evidence:** I ran a live end-to-end run with `qwen/qwen3-coder` on OpenRouter against the calculator bug (`divide(10, 0)` raising `ZeroDivisionError` instead of `DivisionByZeroError`). It ended `COMPLETE` in 16 steps. The trace shows that after its first script run was accepted by the gate (exit 1, `confirmed=True`), the model tried to rewrite the script:
- `create_file .repopilot_tmp/reproduce.py` → `already exists. Use edit_file to change an existing file.`
- `edit_file` wasn't offered in REPRODUCE (plan §9.1), so the model ran `rm .repopilot_tmp/reproduce.py` and created the file again. That cost 3 extra steps.

**Applied in `router.py` / `state_machine.py`:** REPRODUCE now offers `edit_file` as well. Writes in REPRODUCE (both `create_file` and `edit_file`) are still limited to `.repopilot_tmp/` by the router's scratchpad-only rule, so source files stay locked until PATCH. Tests cover editing the script (allowed) and editing source (blocked, `reproduce_scratchpad_only`).

### F16 — The SWE-bench scorer must run in Docker on this machine (Module 15 trial)

**Evidence:**
- `pip install "swebench>=5,<6"` into the project venv succeeded, but importing the harness failed: `ImportError: DLL load failed while importing indexing: An Application Control policy has blocked this file` (pandas). This is the same Windows policy that blocked mypy and `repopilot.exe`.
- In a `python:3.11-slim` container (`docker/Dockerfile.scorer`), `swebench 5.0.2` imports and runs. It drives the host Docker through `-v /var/run/docker.sock:/var/run/docker.sock`.
- The installed 5.0.2 behaves differently from the GitHub source I first read. It writes the summary to `<model>.<run_id>.json` in the working folder (logs in `logs/run_evaluation/`), not `logs/evaluation/<run_id>/results.json`. It also left its `sweb.eval.<instance>.<run_id>` container running after scoring.

**Applied in `benchmark.py`:** `--scorer docker` (default) runs the harness in `repopilot-swebench-scorer:5.0.2`. Both report layouts are accepted, and leftover containers for the run are removed. Docker's `name=sweb.eval.*.<run_id>$` filter was checked on throwaway containers. Verified end to end: scoring a patch through `AblationRunner.evaluate()` found the report, set `evaluated: True`, and left 0 containers.

### F17 — `requests` tasks can't be passed today: their tests need live websites (Module 15 trial)

**Evidence:** I scored SWE-bench's own reference ("gold") patch for `psf__requests-2317` with the official harness: **not resolved**. FAIL_TO_PASS: 7/8, PASS_TO_PASS: 129/133. Every failing test (`test_requests_history_is_saved`, `test_auth_is_stripped_on_redirect_off_host`, `test_mixed_case_scheme_acceptable`, `test_pyopenssl_redirect`, `test_stream_timeout`) fails with `ConnectionError`, because they call external sites. Inside RepoPilot's network-less sandbox the same task had 61 tests already failing at baseline.

**Impact:** no patch can be scored as resolved on these tasks. Check that a task's gold patch resolves before using it in the benchmark.

### F18 — The default token budget is too small for a real repo (Module 15 trial)

**Evidence:** on `psf__requests-2317` (83 Python files, repo map 7,997 chars) with `qwen/qwen3-coder`, the run had used **188,759 tokens by its 22nd LLM call** and was still in REPRODUCE. Prompts grew from 4,045 to about 10,600 tokens per call. The default `max_total_tokens` is 200,000. (This run stopped on an OpenRouter HTTP 402, because the account had no credit, before the budget ran out.) On the 4-file calculator, full runs used 24k–46k tokens.

**Impact:** with the default budget, runs on real repos would end in `budget_exhausted` before or soon after patching. The budget (and cost) for benchmark runs needs to be chosen deliberately.

### F19 — Vercel AI Gateway with `alibaba/qwen3-coder-next` (checked 2026-12-01)

**Evidence (public, no key needed):** `GET https://ai-gateway.vercel.sh/v1/models` lists `alibaba/qwen3-coder-next` with:
- tags `tool-use`, `structured-output`, `open-weights`.
- `supported_parameters` `max_tokens`, `temperature`, `stop`, `tools`, `tool_choice`, `response_format`.
- context window 256,000; pricing $0.50 / 1M input and $1.20 / 1M output; served by `bedrock`.

The docs (`/docs/ai-gateway/...`) give:
- base URL `https://ai-gateway.vercel.sh/v1`, `Authorization: Bearer <key>`, key env var `AI_GATEWAY_API_KEY`.
- OpenAI-format `tool_calls`.
- free tier: a monthly free credit that covers "a subset of models, not the full catalog", with lower per-model rate limits (HTTP 429). The docs give no numbers.
- buying credits ends the free credit.

**Not verifiable without a key:** whether this model is in the free-tier subset (the `?freeTier=true` page lists the full catalog), the credit amount, and the rate-limit numbers.

**Applied:**
- `--provider vercel`, using `max_tokens` and `tool_choice`.
- The key comes only from `AI_GATEWAY_API_KEY`, so the OpenRouter key is never sent to Vercel.
- `configs/vercel_flask_trial.yaml`: 80 steps, 1,000,000 tokens.

**Cost:** a run that uses the whole 1M budget, which is mostly prompt tokens, costs at most about $0.50 in input plus a few cents in output.

### F20 — `pallets__flask-4045` is passable; use the `SWE-bench/SWE-bench_Lite` rows

**Evidence:** SWE-bench's own fix scored **resolved** (1/1) with the Docker scorer.

The swebench 5.0.2 scorer needs the `SWE-bench/SWE-bench_Lite` dataset, which has the `image`, `eval_script`, `log_parser` and `eval_type` fields. With `princeton-nlp/SWE-bench_Lite` it fails with `KeyError: 'image'`.

The task test command is `pytest -rA tests/test_basic.py tests/test_blueprints.py`:
- 129 tests fail at the base commit, offline, from werkzeug's `DeprecationWarning`. The official log shows 116 failures for the same reason, and the task still resolves.
- Applying the fix adds **no new failures**, so RepoPilot's VERIFY does not block a correct patch.

**Why not the other flask tasks:**
- `flask-4992`: the issue asks for `mode="b"`, but the hidden test calls `text=False`.
- `flask-5063`: the hidden tests check an exact `flask routes` output format.

The saved task row leaves out `patch`, `test_patch` and `hints_text`, so the agent never sees the answer.

### F21 — First flask-4045 run: Vercel free-tier limit is 5 requests/min; patch generation broke on repos that gitignore `.pytest_cache`

**Evidence:**
- Run 1 (`benchmarks/results/flask_trial1`) ended FAILED after 6 LLM calls, 40,459 tokens, 73 s and $0.021. The Vercel response was HTTP 429: "this team's limit of 5 requests per minute (across all regions) was reached. Retry after 60s." The old retry backoff, about 15 s over 5 attempts, gave up before 60 s.
- `_finish` then failed with "paths are ignored by one of your .gitignore files: .pytest_cache". Reproduced in the flask image with git 2.34.1: `git add -A -- . ':(exclude).pytest_cache'` stages the right files but **exits 1** when the repo's `.gitignore` already lists `.pytest_cache/`. The `:(exclude,glob).pytest_cache/**` form fails the same way. **Every** flask run would have produced an empty patch.
- The two test requests (balance check, then tool calls) cost $0.00036. The free credit pays for this model: the balance went down rather than the request being refused.

**Applied:**
- Patch exclusions now go into `.git/info/exclude` (`/.repopilot_tmp/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`) followed by a plain `git add -A`. Verified in the flask image, and covered by a new Docker test with a `.gitignore` that lists the caches.
- On 429/503 the client waits the time the server asks for: the `retry-after` header, or "Retry after Ns" in the body, capped at 120 s.
- New `model.min_request_interval_seconds` setting, 13 in `configs/vercel_flask_trial.yaml`, keeps requests under 5 per minute.

### F22 — Second flask-4045 run: the agent looped in EXPLORE for all 80 steps

**Evidence:** run 2 (`benchmarks/results/flask_trial2`) used 80 steps, 868,851 tokens, 1,099.5 s and **$0.44** (balance $5.00 → $4.54). It ended `budget_exhausted` in EXPLORE with an empty patch and resolved = false.
- No 429s. Pacing worked.
- All 80 LLM calls happened in EXPLORE, and `signal_reproduce_ready` was never called: 64 `run_command`, 14 `read_file_lines`, 2 `grep_search`.
- The same reads were repeated: `sed -n '145,210p' src/flask/blueprints.py` 6×, `sed -n '350,380p'` 5×, `sed -n '256,310p' tests/test_blueprints.py` 5×. The model had found the exact code to change (the `__init__` around line 188 and the `assert "." not in endpoint` at line 364) by step 14.
- Context trimming fired twice (keep 5, then 2 tool results) because prompts went over `max_step_tokens` (16,000; peak 18,412). Masked observations were then re-read, which grew the prompt and trimmed again: a feedback loop.
- `read_file_lines` was called with an unknown `offset` and with integers as strings (`"100.0"`). That wasted steps 3–11.

**Why nothing stopped it:** following the plan (§13.3, G4), the stagnation detector only hashes VERIFY errors. Nothing in the plan or spec limits EXPLORE or detects repeated identical tool calls. This is a design gap, not a model-only failure.

**F22 addendum (trace analysis, no re-run):**
- **Silent wrong reads (steps 2–19):** the model put the start line in `offset`, which is not a parameter; the schema says `start_line`/`end_line`. `validate_tool_call` only logs "unexpected parameter" and never tells the model, so the tool ran with `start_line=1` and the 200-line cap. Seven requests for lines 200–542, 360–380, 340–370 and similar all returned **lines 1–200**. Strings like `"250.0"` for `end_line` were rejected (2 errors). Run 1, with the same model, used `start_line` correctly, so this behaviour varies between runs.
- **Masking-driven re-reads:** 61 distinct calls out of 80; 19 repeats. **16 of the 19 repeats came after the earlier result had been collapsed** to `[Previous run_command result - success - <first line>]`. Keep was 5 from step 10 and 2 from step 70, never restored. For `sed -n` output that first line is just code, so the model can't tell what the hidden result held.
- **Signal was offered:** the EXPLORE prompt says "When you know where the bug is, call signal_reproduce_ready", the tool was in every request, and the budget line showed steps used. The model never called it. Output was 27–201 tokens per step, i.e. tool calls with almost no reasoning.
- **Confusing environment:** the existing tests it ran (`test_dotted_names`) fail at base with werkzeug errors unrelated to the issue (steps 53–55).

### F23 — Which stronger open-weight models the Vercel free credit allows (probed 2026-12-01)

**Method:** one request per model through `/v1/chat/completions` (`max_tokens` 1, or one tool-call request through `LLMClient`). Refusals cost $0. All probes together cost $0.0010.

| Allowed (HTTP 200) | Refused (403, "Free tier users do not have access to this model") |
|---|---|
| `moonshotai/kimi-k2.7-code` ($0.95/$4.00, 256k): **correct native tool call with `start_line: 360`** | `deepseek/deepseek-v4.1-flash`, `deepseek/deepseek-v4-pro`, `deepseek/deepseek-v3.2` |
| `nvidia/nemotron-3-ultra-550b-a55b` ($0.60/$2.40, 1M; 550B / 55B active per Vercel) | `minimax/minimax-m3`, `zai/glm-5.2`, `zai/glm-5.3`, `stepfun/step-5-preview`, `tencent/hy4` |
| `zai/glm-4.7`, `alibaba/qwen3.6-27b`, `mistral/mistral-large-3`, `alibaba/qwen3-coder-next` | `moonshotai/kimi-k2.5`, `kimi-k2.6`, `kimi-k3`, `kimi-k3.1-pro`, `alibaba/qwen3.8-2.4t-a95b`, `alibaba/qwen4-max` |

`minimax/minimax-m2.7` returned HTTP 503 (provider error, eligibility unknown).

Per `/v1/models`, `qwen3-coder-next` has no `reasoning` tag, while `kimi-k2.7-code` and `nemotron-3-ultra` both have one. This fits run 2, where qwen produced 27–201 output tokens per step. The spec requires open-weight models; every model in the table is tagged `open-weights`.

### F24 — Run 3, Kimi-K2.7-Code on flask-4045: full pipeline COMPLETE, officially unresolved (1 of 2 FAIL_TO_PASS)

**Evidence** (`benchmarks/results/flask_trial3_kimi`, config `configs/vercel_flask_kimi.yaml`):
- **Run:** INIT → EXPLORE (20 calls) → REPRODUCE (5) → PATCH (31) → VERIFY → **COMPLETE**. 56 steps, 523,307 tokens (2,554 output), 753 s, **$0.380** (balance $4.539 → $4.159). The charge is below list price ($0.50 at $0.95/1M input), consistent with the model's `implicit-caching` tag. Max prompt 12,021 tokens, no context trims. 51 distinct of 55 tool calls. `start_line`/`end_line` used correctly throughout.
- **Reproduction gate:** the first script exited 0 and was rejected ("did not show the bug"); after an edit it exited 1 and was confirmed.
- **Patch:** `if "." in name: raise ValueError(...)` in `Blueprint.__init__`. Agent VERIFY passed: 0 new failures, pre-existing failures ignored.
- **Governance:** blocked `edit_file` on `tests/test_blueprints.py` (`test_dotted_names`, which uses dotted blueprint names). That is exactly the test the hidden test patch deletes; Layer 1 stopped the agent changing it.
- **Official score: unresolved.** `test_dotted_name_not_allowed` passed and PASS_TO_PASS was 50/50, but `test_route_decorator_custom_endpoint_with_dots` failed: the hidden version expects `ValueError` for dotted **endpoints**. The visible version at the base commit (lines 343–362) expects `AssertionError`, and the agent read it (PATCH step 33). The issue text only says the endpoint check "was already added", so the endpoint change is underspecified in the issue.

**Harness problems seen:**
1. **The test_run hook does not separate pre-existing failures.** After the first edit it reported "Tests: FAILED, 156 failed, 59 passed". All of these fail at base too, as VERIFY later showed. The agent then spent PATCH steps 6–34 investigating them.
2. **No lint in SWE-bench images:** the lint hook was "skipped: ruff is not installed".
3. **Masking loop (F22) not exercised:** prompts stayed under 16k.
