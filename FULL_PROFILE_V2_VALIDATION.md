# RepoPilot v2 full profile

The current opt-in configuration selects `harness_revision: v2` and records policy revision `v2.1` in the run manifest. [The audit](FULL_PROFILE_V2_AUDIT.md) describes the earlier working tree. The [historical reference inventory](benchmarks/V1_REFERENCE_MANIFEST.json) identifies local files from the five original experiments. Its commit is the baseline comparison point. Original runtime identities and dependency versions remain unknown where evidence was missing.

V2 is an opt-in implementation for offline Python checkouts. The historical default remains `legacy`. Selecting a different revision starts a separate experiment. Never combine its measurements with an existing profile run.

## Preflight without inference

The required Docker image must be installed locally. Use a disposable copy of the checkout for local development. The harness copies the repository into Docker and runs project commands without networking.

```powershell
python -m repopilot solve --repo tests/integration/fixtures/sample_repo --issue "divide should raise the documented exception" --config configs/v2.yaml --profile full --dry-run
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --config configs/v2.yaml --profile full --dry-run
```

The dry run builds a checkout, resolves a Python runtime, inspects the repository and runs the baseline. It does not contact the model. A nonzero baseline with identifiable test failures is allowed. A missing launcher, an ambiguous environment, zero execution, a timeout after recovery or uninterpretable output blocks inference. Set `sandbox.shell_init` to pin activation and `test_command` to select a known scope for local work. Trusted benchmark directives take priority.

The supplied v2 configuration sets a budget and offline execution. It does not configure the Codex CLI as a provider. Removing `--dry-run` selects the usual RepoPilot model client and can incur provider costs.

## Runtime behavior

- INIT records the runtime, image, checkout, baseline and rejected probes. The execution plan is shared across tools, examples, hooks and verification.
- EXPLORE provides inspection and evidence retrieval. A Python example enters REPRODUCE immediately. The model specifies an exact expected failure and should include a preservation assertion. The harness checks for an imported checkout module and repeats a matching failure in a fresh sandbox. A successful replay unlocks PATCH. A replacement after editing suspends source edits and must requalify on fresh bases.
- PATCH uses governed source operations. A move or deletion requires the digest from a file read. Hooks provide feedback. The harness freezes intentional changes with an alternate Git index. A focused return to exploration carries a question and a resume state. At most two returns and three inspection turns per return are allowed.
- VERIFY applies the frozen diff to a fresh checkout, checks the fingerprint, replays the example, checks changed Python syntax, runs the selected suite and audits the candidate again. A normal verified completion and an official benchmark resolution remain separate.
- The controller admits requests against step, context, elapsed-time and token limits. An estimate cannot guarantee a provider bill. Missing usage is conservatively charged and further inference stops. A payment-required response pauses the campaign. No automatic paid rerun is scheduled.

## Audit controls

| Finding | Behavior in v2.1 | Regression evidence |
|---|---|---|
| F01 | Unclassified baseline failures block completion. A reviewed exception is limited to the same base, test identity and cause. Explicitly required tests must execute and pass. | [Partial, complete and unrelated controls](tests/integration/test_v2.py) |
| F02 | Shared masking protects messages and saved evidence. Recognized credentials in a diff block export. | [Synthetic credential and artifact controls](tests/test_v2.py) |
| F03 | Compare counts, skipped IDs, phases, signatures and available traceback locations within one scope and runtime. A hook without a comparable baseline reports that limitation. | [Verification](tests/orchestrator/test_verification.py) and [required lint](tests/test_audit_controls.py) |
| F04 | Preserve task activation separately from exports. Consider Python constraints and collection under competing pytest environments. Bind ordinary pytest invocations to the selected Python. | [Runner selection](tests/orchestrator/test_runners.py) and [Xarray](tests/replay_xarray.py) |
| F05 | Infrastructure errors preserve the safe diagnostic candidate. Integrity errors prevent export. One bounded recovery checks the untouched base and requalifies the example. | [Injected replica, drift and recovery faults](tests/orchestrator/test_candidates.py) |
| F06 | Observations identify the executing revision, plan and case. Provider IDs link to router correlation IDs and checkpoint origins. | [Replacement trajectory](tests/integration/test_v2.py) |
| F07 | Keep bounded sanitized observations separately from the short prompt. Show stale revisions as history. Discard previous dialogue and omit the old map after edits. Track unavailable evidence and evictions. | [Notebook controls](tests/context/test_notes.py) |
| F08 | Ignore timing noise for progress. Reserve the remaining cycle using recent cost and time. Estimate, record and send the final capped request. Limit replacement qualification returns to two. | [Admission and transport controls](tests/orchestrator/test_progress.py) |
| F09 | Reject duplicate task IDs. Bind reports to selected checkpoints. Compare decoded predictions with the saved patch and authorized digest at export and again before scoring. | [Artifact checks](tests/test_v2.py) and [tamper controls](tests/test_audit_controls.py) |
| F10 | Track launches, interruptions, prediction inclusion, explicit official grades and disagreements separately. Exclude unlaunched rows from launch averages. | [Scoring and pause scenarios](tests/test_v2.py) |
| F11 | Validate contradictions before profile substitution. Store dependency versions, stage content hashes and attempt number. Bound the journal and inspect it as an incomplete run. | [Configuration and journal checks](tests/test_v2.py) and [drift controls](tests/test_audit_controls.py) |

### Verification policy

Most runs need no extra configuration. For a known task, the operator can add these optional keys to the v2 YAML. The IDs, hash and explanation below are illustrative. Never derive these inputs from the hidden evaluation patch or scorer tests.

```yaml
attempt: 1
require_lint: true
required_tests:
  - tests/test_api.py::test_boundary
unrelated_failures:
  tests/test_calendar.py::test_holiday:
    base: "exact-base-commit-from-preflight"
    signature: "FAILED ValueError: invalid calendar entry"
    justification: "Independently reproduced in the unrelated calendar subsystem"
```

Use exact node IDs and normalized signatures from the base check. Reserve exceptions for independently reviewed, unrelated failures. A changed failure, missing test, lost coverage or conflicting requirement still blocks acceptance. Fully qualified pytest nodes named in the visible issue are also checked. A skipped required linter blocks verification. A passing script cannot establish that every natural-language requirement was understood. Review the example and obligations when interpreting a local pass.

Use `attempt` to label an explicit repeat. Each new launch gets its own output directory. An HTTP 402 pauses the running campaign, writes a pause marker for affected benchmark work and leaves queued tasks unlaunched. Resume by deliberately starting a new campaign once quota is available. Never replace prior attempts.

## Inspecting a run

Local artifacts are under `<output>/v2/<run_id>`. Benchmark artifacts use `<output>/v2/<experiment_id>/<profile>/<instance_id>`. During execution, `partial.jsonl` marks an incomplete attempt and `checkpoint.diff` holds the latest frozen patch where available. A completed write produces `trace.json`, `patch.diff` and `pr_description.md`. Treat all artifacts as private. Pattern-based redaction cannot reliably recognize arbitrary secrets in source code.

Check the stop reason, check verdict and candidate digest together. A post-budget check can pass while the overall run remains failed. The benchmark summary distinguishes local verification from grading. A missing official evaluation is unknown. Historical traces have no inferred v2 metadata.

Open an interrupted attempt with `python -m repopilot inspect-trace <run-directory>/partial.jsonl`. Its verdict stays failed and incomplete. A surviving checkpoint digest is diagnostic evidence only. For benchmark results, compare `graded_count` with `launched_count` and `total_tasks`. The grade rate uses only explicit pass and failure outcomes. Missing, contradictory, skipped and interrupted rows remain visible. A campaign can have known grades while `evaluated` remains false because other tasks lack a grade.

For an independently matched cohort, `repopilot.benchmark.paired_outcomes(before, after)` reports wins and losses for the second group, shared outcomes, excluded IDs and efficiency on joint solves. Match the model, limits, images, tasks and scoring policy before calling it. Exclude historical records whose grade or launch status cannot be established.

## Test procedure

```powershell
python -m ruff check src tests
python -m ruff format --check src tests
python -m pytest -q tests -o "python_files=test_*.py replay_*.py" --cov=src/repopilot --cov-fail-under=80 -rfs
```

Use the collection override to include both the regular tests and optional replays. On this installation, listing the test directory and specific replay files together collected only the explicitly named files. On a machine without the private inputs, omit the override for routine tests and keep the release gate open.

Historical replays require the local first-round artifacts. The Xarray, Pytest and Matplotlib image checks also require their cached SWE-bench images. They are opt-in to keep a fresh clone independent of private experiment data. The tests do not execute commands extracted from historical traces.

## Audit remediation validation

The combined command above passed **638 tests in 775.96 seconds** on Windows with Python 3.11.1. No tests failed or were skipped. Line coverage was **94.30%** against the 80% requirement. Ruff lint and formatting checks passed. This count includes the 13 v2 Docker integration tests and all seven optional replay checks. The targeted runs overlap this set.

The calculator partial fix returned inconclusive, the complete fix passed and the reviewed unrelated failure remained eligible. A replacement qualified on the base appeared as historical in the candidate prompt. Synthetic secrets were masked in the journal and final artifacts. A missing official grade stayed unknown. Simultaneous corruption of a saved patch and prediction was rejected before scorer invocation.

The tested source, tests and YAML configuration comprised 87 files with combined SHA-256 `c298b74c374ee7f2a6d887799f76e13c04c5dad05f121d41e922fc7b60ef5388` using the [audit fingerprint procedure](FULL_PROFILE_V2_AUDIT.md#scope-and-reproducibility). These results apply to the working tree. No paid provider, fresh official evaluation or autonomous model comparison was involved.

## Earlier engineering checks

The combined regression and historical run passed 588 tests in 722.86 seconds with 94.20% line coverage. The configured minimum is 80%. This was the coverage run before the final CLI display fix. The two boundary tests were added separately. The updated cache policy was checked with the Pytest preflight, the v2 Docker scenarios and the Xarray replay. After correcting Rich's handling of bracketed test IDs, all 52 CLI, benchmark and artifact checks passed. The test groups overlap and should not be added together. Ruff passed lint and formatting checks.

The standalone local preflight recognized the documented calculator failure on a non-Git input. The Flask preflight printed 129 preexisting failures, matching the historical count. A usable baseline may contain failures. It is not a resolution claim.

## Evidence and limits

- Flask's historical grader passed the dotted blueprint name case and failed the custom endpoint case. It remains officially unresolved. The replay checks the recorded disagreement.
- Django's preflight passed with Python 3.6.13 and the original `auth_tests.test_validators` scope. The Pytest launcher also passed preflight on Python 3.9.20 with its cache redirected to disposable storage.
- Xarray's reviewed source edit was replayed with the round-trip check and `python -m pytest xarray/tests/test_dataarray.py -k stack`. Six tests passed on the candidate. The diagnostic file was excluded. This exercises environment discovery and clean application within an explicit test scope.
- Pytest's recorded usage crosses the reserve before call 62, after 810,792 tokens. Matplotlib's recorded PATCH activity produces a checkpoint after call 73. These are projected interventions. No model decisions were regenerated.
- The Pytest boundary fixture checks the exclusive end of the assertion and the start of the following decorated definition. In zero-based line numbers the unmodified helper returned `[4, 1]`, the historical full edit returned `[2, 1]` and the context-only edit returned `[3, 3]`. The full edit removed the extra decorator from the previous assertion but still misidentified the decorator's own statement. These observations apply to this fixture.
- In the Matplotlib image, calling `get_backend()` changed figure IDs from `[1]` to `[]`. Setting the backend to Agg first left `[1]` unchanged. V2 assigns different example identities to those scripts.
- A one-response synthetic calculator test used a ChatGPT-authenticated Codex CLI. The reproduction and edit were replayed through scripted tool calls with a harness-selected investigation and resume sequence. This checks integration with model-produced code. It does not measure an autonomous model run, a paired comparison or equivalence to Kimi.

## Review before changing defaults

| Area | What remains |
|---|---|
| Runtime | Multiple plausible runtimes can block setup. Pytest collection is probed when multiple candidates compete. Other launchers rely on baseline execution. A changed fingerprint requires a fresh base and example before another clean check. Editing cannot resume on a superseded runtime. |
| Verification | Pytest and unittest use text adapters. Some launchers, localized output and failures with truncated summaries remain inconclusive. The harness does not infer every nearby preservation case. |
| Execution | The checkout is sealed. Temp and pytest cache writes are external. Projects requiring generated artifacts inside their source tree need a separate writable build adapter. |
| Context and decisions | Evidence relevance and estimated token counts are heuristics. Measure false stalls, missed evidence and cost in a fresh paired cohort. |
| Evaluation | No new official scores, provider equivalence claim or superiority claim. A fresh paired study needs its own frozen budget, cohort and stopping rules. |

## Release status

Keep v2 opt-in. No fresh paired cohort has been scored. Runtime ranking uses executable and module provenance plus runner availability. The chosen baseline validates the scope. Projects requiring generated files inside a writable checkout, opaque or localized runner output, and CLI-only reproductions without an imported project module need additional adapters. Verification compares observed identities and normalized failure summaries where available. It cannot prove that a model-written assertion captures every issue requirement. Review the example and the selected scope before interpreting local success.

Rollback uses the default legacy configuration for a new attempt. Preserve completed v2 directories and any interrupted journals.
