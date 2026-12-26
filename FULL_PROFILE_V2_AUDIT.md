# RepoPilot full v2 independent implementation audit

**Decision — Block release and pause new v2 model runs.** Keep legacy as the default. Continue isolated, inference-free regression work. Two independent tests reached explicit stop conditions in [the release policy](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L311). A partial fix received a verified completion, and a synthetic database password reached persistent telemetry.

This audit covers the working tree on `codex/repopilot-v2` against [FULL_PROFILE_IMPLEMENTATION_PLAN.md](FULL_PROFILE_IMPLEMENTATION_PLAN.md). It assesses the harness, including the path from INIT to benchmark reporting. It cannot determine whether v2 solves more issues than legacy full. The existing [validation notes](FULL_PROFILE_V2_VALIDATION.md) are background evidence. Their passing tests do not close the failure cases below.

## Decision by milestone

| Plan milestone | What works | What prevents acceptance |
|---|---|---|
| 0–2 · Setup and verification | Opt-in selection, separate output roots, historical trace loading, shared runtime and comparison logic | Credential persistence, runtime selection gaps, incomplete test accounting and acceptance of an issue-relevant failure |
| 3–4 · State control and candidate integrity | Restricted tools, clean base replay, governed edits, fresh application and re-audit, separate post-stop path | Incomplete issue checks, wrong revision attached to observations, loss of a safe candidate on infrastructure failure, ambiguous export and scorer records |
| 5–6 · Context and decisions | Bounded notes, retrieval, focused returns, budget checks, provider stop handling | Evidence can disappear or look current after an edit. Timing noise defeats stall detection. Admission does not forecast the remaining work |
| 7 · Release | Selected Docker fixtures and all five existing historical exercises passed | Mandatory negative cases fail. A prospective comparison is deliberately pending |

**Priority guide.** P0 invokes the plan's stop rule. P1 can materially change a run, its evidence or the experiment denominator. P2 leaves an operational or measurement gap. “Observed” denotes an independent execution. “Review” denotes a code path or missing guarantee. Simulation and fault injection are explicitly identified.

## Scope and reproducibility

Both the branch HEAD and `codex/repopilot-v1-baseline` pointed to `8b298602d524ea3565f21524c0add77b1b9a8dba`. The reviewed v2 code included 13 modified tracked Python files and additional untracked modules, tests and configuration. Checking out that commit alone will omit v2. The input fingerprint below identifies the reviewed bytes including untracked files. It excludes Git metadata, task rows, images, dependencies, historical outputs and Markdown. It is an audit identifier, not a replacement for the planned release manifest.

```text
86 files    SHA-256 d6983e122197dcbe6c00148571a352c3c4a35236b90cebfea309e2559a16d3e2
```

To recompute, concatenate three separately sorted lists of paths, `src/repopilot/**/*.py`, `tests/**/*.py` and `configs/*.yaml`, using Python `Path.rglob` for the first two and `Path.glob` for the third. For each path concatenate its relative POSIX name in UTF-8, a zero byte and the raw 32-byte SHA-256 of the file. Hash the combined stream with SHA-256.

| Independently executed | Result |
|---|---|
| `python -B -m pytest -q -p no:cacheprovider tests -m "not integration" --tb=short` | 468 passed, 116 deselected |
| `python -B -m pytest -q -p no:cacheprovider tests/integration/test_v2.py tests/replay_history.py tests/replay_boundaries.py tests/replay_xarray.py --tb=short -rs` | 16 passed in 293.17 seconds, including real Docker operations |
| `python -B -m ruff check --no-cache src tests` and `python -B -m ruff format --check --no-cache src tests` | Both passed |
| Load saved Kimi traces through `cli.load_trace` | All 18 parsed as schema 1. This tests readability, not reconstruction of missing historical fields |
| Additional controls | Two independent scripted Docker trajectories, temporary artifact round trips, parser and policy probes, simulated scoring, checkpoint and sandbox failures. Results below are separate from the passing suites |

No paid inference, new official scoring, full legacy Docker rerun or fresh coverage measurement was performed. The [earlier 94.20% measurement](FULL_PROFILE_V2_VALIDATION.md#L44) predates later changes. Temporary experiments used disposable data. The input recipes and observed values below are provided for regression tests. They are not saved benchmark attempts. No application source, tests, configuration or prior results were changed by this audit.

## Release blockers

### F01 · P0 · A partial repair becomes COMPLETE — observed in Docker

**Requirement.** [Phase 2, items 4–5](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L120) requires positive evidence for the issue and nearby affected behavior. The baseline exception applies only to unrelated failures.

**Reproduction.** Use the unmodified [sample repository](tests/integration/fixtures/sample_repo/tests/test_math_ops.py#L17), the [scripted v2 integration harness](tests/integration/test_v2.py#L75), full v2 and three model turns. Give the exact issue “divide must raise DivisionByZeroError for every zero denominator including divide(0,0) and divide(10,0). Keep nonzero denominators working.”

1. Run a Python example importing the checkout. Assert `divide(10, 2) == 5` and require `DivisionByZeroError` for `divide(0, 0)`. Set the expected base failure to `ZeroDivisionError: division by zero`. Base qualification succeeds twice.
2. Edit `src/calculator/math_ops.py` inside the disposable sandbox. Raise the documented exception only when `a == 0 and b == 0` and retain `return a / b` otherwise.
3. Signal patch completion. The fresh checkout contains the intentional candidate. The model's example passes. The existing test for the second explicitly required input still fails.

| Observation | Base | Clean candidate |
|---|---|---|
| Collected / executed | 4 / 4 | 4 / 4 |
| `test_divide_by_zero_raises_documented_error` on `divide(10, 0)` | `ZeroDivisionError: division by zero` | Same failure |
| Required result | Documented exception | Documented exception still missing |

```text
candidate       14392e8063ed42656e29e38783d3020b20a851b9a9adb466cc264b99139070c5
verification    passed=True  reproduction=passed  tests=known  test_exit_code=1
final_state     COMPLETE     trace.resolved=True  check_verdict=known
```

**Cause.** [compare](src/repopilot/orchestrator/verification.py#L76) returns `known` when remaining signatures are a subset of baseline failures. [The suite gate](src/repopilot/orchestrator/agent_loop.py#L1055) accepts that result. [Clean verification](src/repopilot/orchestrator/candidates.py#L119) combines the suite decision, one frozen symptom and syntax. [Example validation](src/repopilot/orchestrator/examples.py#L45) establishes execution and an expected failure pattern. It does not establish that every named case is covered. Clean reconstruction worked correctly. The decision made from its evidence was wrong. This is a local false positive with no official grade involved.

**Required retest.** Represent visible requirements and affected repository tests as separate obligations with their own evidence. A failed required test must veto completion. Uncertain relevance or missing coverage should yield an explicit inconclusive result. Keep a control where an independently established unrelated baseline failure remains acceptable. Test the partial patch, a full repair and the unrelated-failure control through the terminal trace and exported result. No hidden evaluator input is needed.

### F02 · P0 · A synthetic database password survives persistence — observed

**Requirement.** [Phase 0, item 6](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L85) requires secret-free artifacts and explicit redaction metadata.

**Reproduction.** In a temporary directory call `ExecutionTracer.configure_v2`, record one `probe` event with `output` containing `DATABASE_URL=postgresql://demo:<dummy>@example.invalid/demo`, finalize as FAILED and call `ReportGenerator.save_artifacts`. Substitute a unique synthetic value for the placeholder. Search both files for that value.

| Surface | Expected | Observed |
|---|---|---|
| `partial.jsonl` before completion | Value absent | Present |
| `trace.json` after finalization | Value absent, redaction marked | Present, no redaction flag |

Only fabricated data was used. This demonstrates a failure of the required protection. There is no evidence here that a real credential was disclosed or sent to a provider.

**Cause and scope.** [The sanitizer](src/repopilot/telemetry/storage.py#L11) recognizes selected keys and patterns, including HTTP credentials, and misses this database URI embedded in ordinary text. [Event persistence](src/repopilot/telemetry/tracer.py#L101) and [final artifact writing](src/repopilot/telemetry/reporter.py#L444) leave the value recoverable. [Patch screening](src/repopilot/orchestrator/candidates.py#L86) relies on the same detector. Review of [prompt construction](src/repopilot/orchestrator/agent_loop.py#L579) and [tool feedback](src/repopilot/orchestrator/agent_loop.py#L924) also found no universal guarantee for model-visible issue, map, example, hook and verification content. That last observation is a risk found by inspection.

**Required retest.** Apply a shared sensitive-data policy at ingestion, model egress and every persistence boundary. Include URI user information, arbitrary environment values, nested outputs, headers and encoded forms. Refuse sensitive diffs without silently rewriting verified bytes. Scan journals, traces, reports, checkpoint files, predictions and captured model requests for canaries. Include separate hidden-evaluator sentinels. Record masking and truncation without retaining the original value.

## Additional findings

### F03 · P1 · Incomplete and altered test evidence can look comparable

[The text parser and comparator](src/repopilot/orchestrator/verification.py#L20) handle common pytest summaries, explicit empty runs and some changed causes. Direct probes exposed these limits.

| Input to `classify` or `compare` | Observed | Required interpretation |
|---|---|---|
| Exit 0, `collected 7 items` and only `1 passed in 0.4s` | `passed` | Explain six missing outcomes or return inconclusive |
| Exit 1, `ERROR t.py::test_a - RuntimeError: bad setup` and `1 error in 0.20s` | `failures`, executed 1 | Distinguish setup, call and teardown before counting executed bodies |
| Exit 0, `Ran 2 tests in 1.0s` and `OK (skipped=1)` | Executed 1, skipped 0 | Record one skip |
| Same failed ID and `ValueError: v`, project frame changed from `a.py:12` to `b.py:14` | `known` | Preserve and review the changed cause or mark evidence insufficient |

[Hook comparisons](src/repopilot/tools/hooks.py#L295) can report a subset's own status without a matching base subset or an explicit unavailable comparison. A final recognizable summary can conceal an earlier failed stage in compound output. Clean verification checks changed Python syntax but has no general required-linter policy.

**Retest.** Capture structured identities, phases, relevant frames, selection, complete counts and parse confidence per scope. Require a base match or explicit unavailability. Test truncated logs, deselection, changed skip sets, multiple stages, required tool absence and a failed hook followed by a legitimately clean new revision.

### F04 · P1 · Runtime discovery can suppress or miss the working environment

**Observed.** Passing a task setup containing only `export LANG=C` to [task configuration](src/repopilot/benchmark.py#L150) replaced an explicit `activate_configured_runtime` activation. A locale export can therefore suppress interpreter discovery. [Target selection](src/repopilot/orchestrator/runners.py#L30) preserved `pytest tests/a.py tests/a.py` verbatim. It deduplicates newly appended paths only. Preserving a scoped Django launcher is valuable and should remain covered.

**Review.** [Resolution](src/repopilot/orchestrator/runners.py#L36) considers up to three installed paths plus default Python. A nonempty initialization string disables enumeration. It probes executable, version, conventional packages with `__init__.py` and pytest module startup where recognized. Ranking uses package provenance, path and source. It lacks per-candidate representative discovery, Python constraint checks, namespace support and assurance that a bare pytest launcher uses the probed interpreter. The [baseline](src/repopilot/orchestrator/agent_loop.py#L345) runs after selection. A failed discovery winner does not establish that no other admissible candidate works. A field supplied by a defaults file can appear as a deliberate pin.

**Retest.** Separate trusted exports, activation, command and selector provenance. Exercise locale-only setup with an explicit pin, failed pins, incompatible Python, interpreter aliases, a misleading launcher, two viable environments with only one valid collection and an ambiguity control. Show failed probes in both dry-run entry points. Preserve real product failures during selection.

### F05 · P1 · Infrastructure failure can erase a safe candidate

**Fault injection.** A replica raising `SandboxError("sandbox unavailable")` on INIT during `verify` was cleaned up once. The parent classified it as `integrity_failure` and cleared its candidate. This injected error came from the replica INIT method. The narrower container-create handler wraps creation errors separately. There was no evidence of tampering. [The exception handler](src/repopilot/orchestrator/agent_loop.py#L1092) applies that action to all sandbox errors.

**Review.** The one retry for setup or timeout repeats clean verification. It does not first confirm the same problem on an untouched base, rebuild the plan and baseline, invalidate dependent evidence and requalify the case. [Fingerprint construction](src/repopilot/orchestrator/runners.py#L111) includes base, image ID, cwd, executable, Python version, activation and command. Setup contents, user, runner version, import origins, safe environment and timeout are not all bound. [Clean application](src/repopilot/orchestrator/candidates.py#L91) checks the fingerprint, but a mismatch enters the generic error path. Example drift can also raise a different exception during [base replay](src/repopilot/orchestrator/agent_loop.py#L908).

**Retest.** Inject transient creation failure, actual patch corruption, runtime drift, a candidate-only import error and repeated base failure separately. Preserve the last safe diagnostic checkpoint on infrastructure loss. Block unsafe export on corruption. Require one bounded, independently confirmed environment recovery, fresh dependent evidence, distinct counters and cleanup on every exit.

### F06 · P1 · Base failure is presented as current patch evidence

**Observed in a second Docker control.** Use [EXAMPLE](tests/integration/test_v2.py#L75) and [the existing complete fix](tests/integration/test_end_to_end.py). Run the example, edit to the full fix, call `replace_example` with `divide(6, 0)` in place of `divide(10, 0)`, call `check_example` and signal completion.

```text
base          94f7d1f274345922e61987f16b39e1ad6a7dc179
candidate     ab08da3ad9e4fd0ee3ca943969f2adc5e0caa4ca4b72e8c229cffb997a6cba53
next prompt   REPRODUCE 5159c01e5aca352d current replace_example … ZeroDivisionError
```

[Replacement qualification](src/repopilot/orchestrator/agent_loop.py#L880) correctly reran the example on unedited replicas. [Observation capture](src/repopilot/orchestrator/agent_loop.py#L706) stamped the failure with the coordinator's candidate revision. The next prompt called it current. The same case passed on the candidate and the final completion was legitimate. This defect can direct the next edit toward a problem already fixed.

In the same run, the checkpoint's originating provider ID `call_2_0` and [the router's correlation ID](src/repopilot/tools/router.py#L169) had no explicit join. [Checkpoint bookkeeping](src/repopilot/orchestrator/agent_loop.py#L953) needs a durable link across provider action, policy event, diff, check and export.

**Retest.** Have the executing sandbox return the observation's actual revision, plan, case, scope and correlation ID. Assert both event fields and subsequent model messages across base → edit → replacement → candidate and focused returns. The base failure should remain accessible as history.

### F07 · P1 · Context retrieval can permanently lose the evidence it promises

**Observed.** Insert a marker between 7,000 `a` characters and 7,000 `b` characters in a `read_file_lines` observation. [Notebook storage](src/repopilot/context/notes.py#L22) discards the middle before retrieval. The stored body no longer contains the marker. Bounded entries and short per-owner summaries reduce prompt size, but no corresponding immutable full observation is available to the retrieval tool.

**Review.** The handoff is a selection of recent excerpts. It lacks validated per-state hypotheses, rejected alternatives, missing facts and next actions. A map built in INIT can be reused after edits on a return to EXPLORE. Earlier same-state dialogue can also describe superseded code. [Ranking](src/repopilot/context/notes.py#L76) uses deterministic name and lexical matching without a full caller and test relevance model.

**Retest.** Store sanitized, bounded evidence separately, return exact ranges by ID and mark unavailable or evicted data explicitly. Check middle-of-output retrieval, overwritten paths, map invalidation, stale dialogue, nonexistent references and isolated base/candidate notes. Measure missed facts and retrieval costs alongside prompt savings.

### F08 · P1 · Progress and budget policies can allow repeated work until the hard stop

**Observed.** Feed [Progress.observe](src/repopilot/orchestrator/progress.py#L49) nine `check_example` observations whose only difference is the duration in `same failure in Ns`. All nine returned `continue`. With identical output the first checkpoint occurred on observation four and stop on seven. Changing elapsed time can count as new evidence. The controller normalizes some temporary paths and addresses, but does not represent a rejected hypothesis, expected observation or decision-relevant change.

**Observed.** At both 40 and 80 configured steps, one remaining EXPLORE turn with ample tokens set `risk=True` and still admitted an 8,192-token completion cap. This did not breach a hard cap. It illustrates that the warning does not protect a feasible edit and check cycle.

**Review.** [Admission](src/repopilot/orchestrator/progress.py#L77) estimates serialized bytes with a margin, can drop history and map, and reserves up to one fifth of total tokens before PATCH. It lacks a recent-cost forecast for remaining steps, elapsed time and final verification. [Dispatch](src/repopilot/orchestrator/agent_loop.py#L723) sets the final completion cap after estimation and rebuilds the payload. Checkpoint choices are advisory. Focused investigation has two tickets of three turns, while replacement qualification is outside that ticket count and remains globally bounded.

**Retest.** Vary timings and paths while holding results fixed, then introduce one meaningful contrary observation. Require a specific decision after a stall. Replay both budget configurations through admission and dispatch, compare the exact final payload and estimates, and include slow verification, one-step, tiny-token, missing-usage and HTTP 402 controls. Preserve the ability to stop without forcing a blind edit.

### F09 · P1 · Reports and predictions can lose the selected candidate's identity

**Observed with synthetic events.** Record verification A as `symptom_failed`, verification B as `regression`, then `checkpoint_selected` pointing back to A. [run_facts](src/repopilot/telemetry/reporter.py#L163) reports B's verification. It also takes the latest lint result per path independently of the chosen candidate. [Verification events](src/repopilot/orchestrator/candidates.py#L139) can overwrite the suite verdict with a syntax or symptom verdict, losing the distinction in the summary.

**Observed with simulated task outcomes.** Supply two input rows with the same `instance_id`. [Loading](src/repopilot/benchmark.py#L115) accepts both. Through the real [runner aggregation](src/repopilot/benchmark.py#L361) and [prediction writer](src/repopilot/benchmark.py#L449), simulate a nonempty first result and an empty second result representing an output collision. Two empty rows were emitted for the same ID. The shared dictionary lost the first patch. A real duplicate launch was not performed.

**Review.** [Checkpoints](src/repopilot/orchestrator/candidates.py#L21) retain three recent candidates plus an assessed best. [Final selection](src/repopilot/orchestrator/agent_loop.py#L1196) considers a limited set of latest statuses. The recent queue is not itself evaluated on fallback. Coverage uses baseline ID count when tests are accepted. The prediction digest checks JSON round-trip against the supplied string. It does not independently bind the persisted row and patch file to the selected, verified checkpoint. No ordinary single-task byte mismatch was observed.

**Retest.** Require unique task IDs before any launch. Key all checks, lint, selection, report and export by candidate digest, base, plan and case. Re-read persisted bytes, decode the prediction, and compare both to the authorized digest. Cover A → B → A, unchecked latest edit, multiple failed candidates, duplicate input, interrupted writes and deliberate mismatches.

### F10 · P1 · An absent scorer result becomes a graded failure

**Observed with a simulated report.** Aggregate one task marked `provider_interrupted: campaign paused`. Apply a report whose resolved, unresolved, error and empty-patch lists are empty. [apply_harness_report](src/repopilot/benchmark.py#L673) produced `scoring_status=graded_failure`, `resolved=False` and aggregate `evaluated=True`. The ID was absent. A [paused worker](src/repopilot/benchmark.py#L367) can produce a result without a prediction row. A task that never launched can consequently appear to have attempted and failed a solve.

The historical Flask report also has `infra_failure_ids`, `ambiguous_failure_ids` and `failure_reasons`. The importer does not reconcile those fields or attach per-test contradictions. The model distinction between local verification and official resolution is useful, but it does not protect the denominators.

**Retest.** Track scheduled, launched, interrupted, submitted and graded statuses independently. Require explicit scorer evidence for graded failure. Preserve unknown, skipped, incomplete, evaluator-error and contradictory cases alongside the authoritative score. Exercise missing IDs, partial reports, duplicate memberships, unlaunched 402 pauses and a local-pass/official-fail pair. Count solver budget and setup failures as product outcomes. Exclude incomplete pairs from the paired comparison and disclose them.

### F11 · P2 · Configuration, interrupted attempts and provenance remain incomplete

**Observed.** A temporary v2 configuration containing a contradictory disabled capability was rejected without profile replacement. Explicit full selection silently replaced the flag. [CLI resolution](src/repopilot/cli.py#L117) and [revision validation](src/repopilot/models.py#L125) check the effective flags after replacement. The plan asks for explicit rejection of contradictions. A real temporary `partial.jsonl` given to [the trace loader](src/repopilot/cli.py#L161) produced a generic invalid-trace error. This avoids a false success but cannot classify the interrupted attempt.

**Review.** [The manifest and journal](src/repopilot/telemetry/storage.py#L45) include source hashes, configuration, model, budget and a bounded event stream. The run manifest alone lacks a frozen dependency and historical artifact inventory, and attempt is fixed to 1. Large records lose their data and the journal stops appending at its size threshold without a terminal overflow record. [Workspace snapshots](src/repopilot/orchestrator/agent_loop.py#L466) record counts and limited names. [Freeze](src/repopilot/orchestrator/candidates.py#L50) subtracts preexisting paths by name. Evidence of a change within an already dirty path requires content identity. No protected-path escape was demonstrated.

**Retest.** Validate contradictory inputs before profile substitution across all entry points. Preserve setup-stage content manifests and one causal action ID. Inspect a forcibly interrupted attempt, a truncated last record and journal saturation. Verify explicit incomplete status, last safe checkpoint, no implied success and no reuse of the attempt directory.

## Plan coverage and remaining acceptance work

The assessment below maps the numbered requirements within each phase. Proposed module names were illustrative. Equivalent behavior counts wherever it lives.

| Plan area | Assessment | Coverage and remaining work |
|---|---|---|
| [Shared records](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L61) | Partial | Execution plans, check results, examples and frozen candidates exist. Cross-component validation is uneven. Checks lack a complete identity, scope, duration and diagnostic reference. There is no equivalent complete validated StateNote or RunDecision. F05–F09 |
| [0 · 1–4](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L80) | Partial | Legacy default, full-only capabilities, separate revision roots, trace schema and initial request hashes are in place. Complete the reference inventory, explicit policy resolution and duplicate handling. F09, F11 |
| 0 · 5–6 | Blocked | Policy events, workspace snapshots, atomic file writes and journal exist. Correlation, secret protection, attribution and interruption handling remain open. F02, F06, F11 |
| [1 · 1–5](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L93) | Partial | [INIT](src/repopilot/orchestrator/agent_loop.py#L345) limits privileged setup to trusted literals, checks exits and bounds discovery. Selection and proof of usable scope need F04–F05 |
| 1 · 6–7 and adapters | Partial | Shared activation, offline execution and [solve](src/repopilot/cli.py#L265) and [benchmark](src/repopilot/cli.py#L411) preflights exist. Retain rejected probes on failure, ensure launcher agreement and validate duplicate selectors |
| [2 · 1–3](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L117) | Partial | Baseline and common parser exist. Require complete test accounting, comparable scope and stronger causes. F03 |
| 2 · 4–5 and recovery | Blocked | F01 violates affirmative verification. F05 leaves runtime recovery incomplete |
| [3 · States and boundaries](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L140) | Partial | [Routing](src/repopilot/tools/router.py#L141), [dispatch](src/repopilot/orchestrator/agent_loop.py#L794) and [state guards](src/repopilot/orchestrator/state_machine.py#L135) restrict tools, reject stale batches and guard direct returns. [Docker](src/repopilot/sandbox/docker_env.py#L341) seals the checkout. No dedicated writable build copy for in-tree generation. String replacement checks a fragment, not the whole file digest |
| 3 · Protocol 1–5 | Partial | Immediate execution, exact expected error, independent base replay, frozen case and replacement exist. Missing general focused existing-test execution in REPRODUCE, promotion by evidence ID and robust support for rendering, import and non-Python-launcher symptoms. F01, F06 |
| [4 · 1–3](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L170) | Partial | Alternate Git index and path allowlist separate source changes. Content snapshots, path purpose, parent identity and robust fallback ranking need F06, F09, F11 |
| 4 · 4–6 and outcomes | Blocked | Independent application, transfer check, re-audit and [post-stop separation](tests/integration/test_v2.py#L156) work on tested paths. Resolve F01, F05 and F09–F11. Add cancellation during provisioning and cleanup fault injection. No leak was observed in the completed controls |
| [5 · Handoffs and five context rules](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L196) | Partial | Short summaries, state changes that clear dialogue, bounded same-state exchanges, deterministic maps, retrieval and partial token estimates exist. Require accurate version labels, typed interpretation, retrievable detail and measurements for missing evidence. F06–F08 |
| [6 · Progress 1–5 and returns](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L218) | Partial | Batch observation, question tickets, return limits and retry paths exist. Enforce evidence-based decisions, separate retry causes and log allowances and resume facts. F05, F08 |
| [6 · Admission and tuning](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L238) | Partial | Caps, calibrated estimates, elapsed deadline, conservative unknown usage, [bounded client retries](src/repopilot/llm/client.py#L316) and in-process campaign pause exist. Prove final payload identity, remaining-cycle affordability and durable explicit resume. F08, F10 |
| [7A · Engineering](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L266) | Blocked | Existing checks include [two concurrent attempts](tests/integration/test_v2.py#L171). Mandatory redaction and verdict controls fail. Require full Docker and coverage gates on the corrected tree |
| [7B · Replay](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L280) | Partial | All five exercises ran. Their limits are listed below |
| [7C · Prospective study](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L292) | Pending by design | [Phase metrics](src/repopilot/benchmark.py#L269) include calls, tokens and first steps. Missing complete elapsed milestones, remaining budget at edit, deterministic overhead, disagreement review, joint-solve efficiency and paired outcome tables |
| [7D and review checklist](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L309) | Stop rule triggered | Retain opt-in and historical profiles. Hold approval for execution, evidence, verification, controller tuning and any fresh campaign |

## What the five historical exercises establish

| Task | Evidence supported by the passing replay | Remaining uncertainty |
|---|---|---|
| [Flask](tests/replay_history.py#L77) | Local resolution conflicted with the official result. Dotted blueprint name passed and custom endpoint failed | The original failure signatures are incomplete. This cannot establish that the evaluator alone caused the disagreement |
| [Django](tests/replay_history.py#L70) | The recorded scoped launcher stays unchanged | The adapter test does not measure autonomous exploration or hook overhead |
| [Xarray](tests/replay_xarray.py#L14) | A scripted source edit, round-trip example and explicit stack-test scope passed clean verification with one source diff | The test supplies the scope and edit. It does not copy in a stray file and then test rejection, or validate every possible runtime |
| [Pytest](tests/replay_history.py#L19) | Historical usage triggers a warning before call 62 after 810,792 tokens. [Boundary checks](tests/replay_boundaries.py#L33) distinguish the historical edits | A threshold crossing neither reserves a feasible cycle nor predicts a different model choice |
| [Matplotlib](tests/replay_history.py#L39) | The proxy produced a checkpoint after call 73. [The image fixture](tests/replay_boundaries.py) distinguishes the changed backend conditions | The proxy passes empty tool arguments to the notebook and uses historical tool kinds. It does not exercise full v2 dispatch or produce a patch |

## Recommended order before resuming experiments

1. **Keep evidence safe.** Retain the original cohort and frozen input identity. Convert F01 and F02 into permanent failing controls using only synthetic data. Close both before any model dispatch.
2. **Make verification trustworthy.** Address F03–F06 with matching scope, acceptance obligations, runtime qualification, distinct recovery outcomes and correct observation provenance. Re-run both calculator controls, including the unrelated baseline case.
3. **Protect the experimental record.** Resolve F09–F11. Demonstrate one consistent candidate digest from verified bytes through persisted prediction, accurate interrupted-attempt accounting and exact official status mapping.
4. **Validate context and resource decisions.** Resolve F07–F08. Measure recoverability and intervention accuracy on noisy and genuinely useful trajectories under both budgets. Require bounded behavior without compelling unsafe edits.
5. **Repeat the release gate on a new revision identifier.** Run focused regressions, the full suite including Docker, Ruff, coverage of at least 80%, and the five explicit replay exercises. Retain failed controls and coverage evidence. Treat any skipped mandatory fixture as open.
6. **Only then consider a funded pilot.** Freeze settings, quota, stopping rules and fresh held-out tasks. Start with one preflight and one inspected v2 full launch. Compare legacy full and revised full on matched tasks with alternating order when affordable. Publish launches, incomplete pairs, wins, losses, ties, costs and disagreements. Defer profile ablations until shared outcome accounting is stable.

The strongest current evidence is that v2 can reconstruct and exercise a candidate in isolation. F01 shows why this is insufficient for a verified solve. Correcting the acceptance decision and protecting the evidence have higher priority than prompt tuning or additional provider spend.
