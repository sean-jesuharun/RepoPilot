# RepoPilot v2.3 contextual verification

**Release status — opt-in.** The [implementation plan](CONTEXTUAL_VERIFICATION_IMPLEMENTATION_PLAN.md) separates local proof, review advice and official scoring. These checks exercise the implementation using local fixtures, disposable containers, archived public evidence and simulated inference. No new live model calls, official submissions, edits to old predictions or changes to the default policy were made.

## Operating the policy

Use a separate copy of a v2 config with the full profile. Set one mode per fresh attempt. For example, a local proof run can use the following YAML.

```yaml
harness_revision: v2
review:
  mode: proof
```

| Mode | Effect during solving | Additional reviewer calls |
|---|---|---|
| `off` or omitted | Original v2.2 behavior and config serialization. Legacy configs also default to off. | Zero |
| `proof` | Record the findings, suppress a repeated failed verification and allow one independent confirmation of a supported scalar assertion. | Zero |
| `shadow` | Retain the original verdict and retry path. Record read-only evidence for separate evaluation. | Zero |
| `assist` | Add narrowly supported transcript checks, a possible human-review stop, and one chance to strengthen an example. Only harness checks can verify a candidate. | At most one charged request per attempt |

Specify `--profile full` with a config file. All v2 capabilities and network isolation remain required. Set `review.mode` to `off` for subsequent attempts to roll back. Preserve interrupted attempts and use a fresh output directory for any later experiment.

### What happens during verification

1. INIT records the checkout, plan and suite scope. A complete pinned Git listing is needed for a claim that a reported filename is absent. Ambiguous paths, collection hooks, repository test configuration, truncated listings and unreadable inventories rule out that proof.
2. The original verification still runs on the exact checkpoint in a fresh checkout. The harness retains suite acceptance and individual case, lint, syntax, reproduction and failure observations. A protected assertion excerpt can come only from an allowed test path at the pinned revision. A failed cleanup blocks review.
3. The [controller](src/repopilot/orchestrator/review/controller.py) binds evidence to the attempt, example, candidate, baseline and environment. A clean pass needs no reviewer. A protected change, changed failure cause, failed required check, missing scope or circular check cannot be waived. Existing operator exceptions still require the original exact bindings.
4. A local proof currently supports a single imported Python operation on literal inputs, a single assignment and an explicit scalar comparison with an oracle also shown in the issue. Confirmation reruns the frozen script on fresh base and candidate checkouts, checks the failing assertion location, checkout origin, enabled assertions and scalar result, and audits both checkouts. An inferred test ID requires additional evidence including an unambiguous, fenced, standalone example and matching reported output. Configured requirements remain mandatory.
5. In assisted mode the reviewer receives a separate content-only request containing public facts. It may identify a missing observation, an unchanged failure or a possible contract conflict. A conflict requires citations to the issue, example, result, original protected assertion, diff and new failure. A shared operation is an eligibility check. A maintainer still decides whether the old expectation should change. An additional unexplained regression remains a blocker.
6. One evidence repair may use `replace_example`. The solver must preserve the original script and failure and append direct comparisons for the missing inputs. Replacement goes through independent base qualification and clean candidate verification. This shares the one-extra-cycle limit with confirmation. No model answer becomes a command, free-form solver feedback or waiver.
7. The export event identifies the selected checkpoint and its own decision. A fallback cannot inherit success. A post-stop check is diagnostic. Official grading stays separate from the entire process.

### Cost, privacy and interpretation

The reviewer is limited to four findings and 48 facts, 24 KiB of serialized evidence, 8 KiB of inner response, 1,024 requested output tokens, 20,000 projected tokens including overhead and 60 seconds. The config can lower the last three limits. The solver's per-step, context, remaining-token and time limits still apply. Codex admission includes its 10,000-token prompt reserve. Estimates cannot guarantee an upper bound on provider billing. Missing usage incurs a conservative debit and pauses inference. There is no review transport retry.

Use `verification_findings`, `review_admission`, `review_resolution` and `verification_decision` for the local decision. The original `verification` event is preserved even when a confirmed link changes the effective result. Review advice, if any, is in `review_assessment`. Filter canonical `llm_call` events by role for costs. The `REVIEW` phase has separate counts, duration and estimated-usage flags. Total usage includes both roles once. The first-edit step is a solver step.

Offline decision replay accepts a finalized JSON trace.

```powershell
python -m repopilot.orchestrator.review.replay path/to/trace.json
```

Replay checks saved bindings, digests and response citations and reapplies the policy. It does not execute code or certify a historical patch. Redaction, truncation, missing evidence and mismatched records produce `replay_incomplete`. File digests detect accidental corruption. Use trusted local records only.

An optional [detached shadow job](src/repopilot/orchestrator/review/shadow.py) is available as a Python API. It requires the matching sealed shadow trace and config, an explicitly supplied client, an integer token allowance within unused budget and a shared evaluation directory. Reserve one directory per attempt. Keep that directory across invocations, including cancellations. Its `assessment.json` reports original, additional and combined costs. This job can incur real charges. Neither solving nor replay invokes it. Interrupted or exhausted attempts are ineligible.

## Historical evidence

The [offline characterization](tests/replay_review.py) reads the nine prior model-backed runs, checks the linked example, base and exported patch, and recalculates local acceptance. These runs originally used 56 solver calls and 657,246 tokens. The two adjusted setups remain separate from their initial blocked attempts. No evaluator data enters the analysis.

| Archived issue | Original local result | Public findings reconstructed | Original tokens |
|---|---|---|---:|
| Pylint 5859 | Passed | No open finding | 47,034 |
| scikit-learn 13584 | Passed | No open finding | 43,490 |
| Django 11099 | Passed | No open finding | 42,358 |
| SymPy 12481 | Regression | One new failure | 200,500 |
| Flask 4045, adjusted | Regression | Two new failures, tracked separately | 112,748 |
| Flask 4992 | Inconclusive | One missing case in diagnostic text | 44,969 |
| Pytest 9359 | Inconclusive | One inferred test ID missing | 48,183 |
| Xarray 4094, adjusted | Inconclusive | Two missing links in the example | 47,991 |
| Matplotlib 23299 | Inconclusive | Two unchanged failures without an operator exception | 69,973 |

All nine original local verdicts were reproduced. Applying the proof and assisted policies to these observations without new inference yielded **zero retrospective upgrades**. The original traces lack v2.3 confirmation records, full base inventory and protected assertion excerpts. These cases are regression evidence. They cannot measure a live reviewer's accuracy or establish a new resolution rate.

## Matched controls and limitations

| Controlled case | Expected and observed outcome |
|---|---|
| Same synthetic pasted test and scalar example in four modes | Off, shadow and proof retained the missing test. Assist confirmed the standalone example on two fresh checkouts and cleared only the inferred obligation. No reviewer request. |
| Checked intermediate value without a transcript obligation | Proof mode completed after confirmation. No reviewer or extra solver retry. |
| Missing independent input | One simulated reviewer request, a stronger append-only example and full re-verification completed. A weak replacement stopped. |
| Contradictory protected assertion | One simulated reviewer request. Stop for a maintainer with the failure retained. Unrelated assertions cannot support the same action. |
| Unchanged failed patch or A → B → A | No identical retry cycle. A different example invalidates the old advice. |
| Partial repairs and faulty printer comparison | Both missing-input directions and the circular comparison remain unverified. |
| Malformed or sensitive responses, provider failure, cancellation and budget denial | No model-derived approval. Recorded usage or a flagged conservative reservation for dispatched requests. |

The active proof language is deliberately small. Arbitrary helpers, aliases, branched restoration code, diagnostics without independent evidence, complex transcripts, and dynamic test collection can remain inconclusive. An unchanged baseline failure still needs an operator exception. A generated explanation cannot establish equivalence of arbitrary Python code. The human review requirement for a changed public contract remains in place.

## Validation record

The pre-change source, test and config snapshot covered 101 files with SHA-256 `a078a05bfcff23afcf59cce57459137e23e3827c0237d332b68369767c3e7720`. The separate local preflight inventory at `benchmarks/results/v23_validation/before.json` contains the original benchmark file hashes. The inventory itself has SHA-256 `24833f8e0596ab667f0c4634f1b750aca4224140d532e33bd84bf06bd7f6f6c4`.

All **485 pre-existing benchmark files** matched their original hashes after the final run. The frozen implementation covered 119 source, test and configuration files with SHA-256 `ce1c82ea7531883b85ab9837cad06dce3e4f3acc8d5dc392131fddcf00f3e23d`. For each snapshot the input is the ordered list of Python source files under `src/repopilot`, Python tests under `tests`, then top-level YAML configs under `configs`, sorted within each group. Hash each relative POSIX path followed by a zero byte and its binary SHA-256 file digest as one continuous stream.

| Check | Result on the final source |
|---|---|
| Ruff lint and format, Git whitespace check | Passed |
| Non-integration | 756 passed, 133 integration cases deselected |
| Full suite including Docker and local artifact replays | **906 passed, 0 skipped, 0 failed, 0 errors** in 20 min 6 s on Windows with Python 3.11.1 |
| Statement coverage | 93.75% overall against the 80% gate. The new review package covered 684 of 741 statements (92.31%). |
| Warnings | 195 warnings in the full run, the same count as the v2.2 reference. The run suppressed individual warning text. |

The [local JUnit record](benchmarks/results/v23_validation/final.xml) is stored outside the historical campaigns. Its SHA-256 is `b3a4b68202f74266224573646967254d86fac9a250ad0cfffa47c1313b273dd9`. Both the local inventory and JUnit file are ignored by Git. The final coverage result supersedes an in-progress run during development. Coverage is 0.16 percentage points below the v2.2 reference. The largest unexecuted areas in the new package are defensive proof rejection and cleanup branches and the standalone replay entry point. The pure decision policy and record definitions reached 100% statement coverage.

```powershell
python -m ruff check src tests
python -m ruff format --check src tests
git diff --check
python -m pytest -q tests -m "not integration" --tb=short -rs
python -m pytest -q tests -o "python_files=test_*.py replay_*.py" --cov=src/repopilot --cov-fail-under=80 --cov-report=term-missing --tb=short -rs
```

## Release decision

Keep the default off. The next evidence needed is a separately approved, capped, paired pilot with fresh issues, blinded human judgments, identical environments, fixed budgets and predeclared latency and cost limits. Compare off against proof, then proof against assist. Stop on any false verification, protected change, leaked evidence, identity mismatch or unauthorized spend. Real provider latency, cost per additional correct decision and generalization to unseen issues remain unknown.
