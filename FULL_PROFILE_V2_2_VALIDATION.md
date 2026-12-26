# Full profile v2.2 verification record

This document covers the fixes for [the v2.1 independent audit](FULL_PROFILE_V2_1_INDEPENDENT_AUDIT.md) on `codex/repopilot-v2`. The [v2.1 validation notes](FULL_PROFILE_V2_VALIDATION.md) and historical experiments remain separate. Select `harness_revision: v2` with the full profile. The manifest records `policy_revision: v2.2`. Legacy remains the default.

## Validation result

**806 tests passed with no failures or skips.** The final Windows run on Python 3.11.1 took 24 minutes 5 seconds and reported 93.91% statement coverage against the 80% gate. It emitted 195 warnings. The isolated SymPy replay also emitted 195 deprecation warnings. The non-integration run passed 676 tests with 122 deselected. The full run includes those 798 tests plus eight optional replays.

The two earlier runs, both started before the round-trip change, each failed only the Xarray replay. They recorded 782 and 798 passes respectively. The final run includes seven additional round-trip controls and a stronger assertion on the Xarray trace. No expectation was relaxed.

Ruff lint and format checks passed for all 95 Python files. Git whitespace checks passed. All 102 entries in the [original reference inventory](benchmarks/V1_REFERENCE_MANIFEST.json) retained their SHA-256 values. The 101-file source, test and configuration digest is `a078a05bfcff23afcf59cce57459137e23e3827c0237d332b68369767c3e7720` using the [audit procedure](FULL_PROFILE_V2_AUDIT.md#scope-and-reproducibility). It includes uncommitted files.

## Audit findings

| Finding | Change | Regression evidence |
|---|---|---|
| A01 · A partial fix received local completion | [Clean verification](src/repopilot/orchestrator/candidates.py) requires [evidence for each recognized case](src/repopilot/orchestrator/obligations.py). Repeating one input cannot cover another. A comparison using the same producer for actual and expected can block completion. | [Calculator](tests/integration/test_v2.py) rejects both partial fixes, accepts the full repair and permits the independently reviewed unrelated baseline failure. [Case tests](tests/orchestrator/test_obligations.py) cover explicit exception types, unexecuted assertions, round trips and configured test IDs. |
| A02 · Sensitive structured headers reached disk | [The shared output policy](src/repopilot/telemetry/storage.py) masks whole sensitive values, including collections. It checks a temporary copy for escaped, encoded, folded and nested header forms. Sensitive or masked patch bytes block export. | [Synthetic sentinels](tests/telemetry/test_structured_privacy.py) exercise model payload construction, journal, initial request, trace, checkpoint, patch and report boundaries. Benign text and token counters stay readable. |
| A03 · Contradictory runner results passed | [Verdicts](src/repopilot/orchestrator/verification.py) reconcile per-test outcomes, collection totals, skips, phase, failure details and process status. [Supported chains](src/repopilot/orchestrator/stages.py) retain each executed command and exit status and stop on the first nonzero exit. | [Conflict controls](tests/orchestrator/test_reconciliation.py) reject conflicting body and summary, duplicate identities, mixed formats, a masked stage failure, missing results and changed IDs. |
| A04 · A malformed scorer field could award a pass | [The importer](src/repopilot/benchmark.py) validates identifier lists and counts, rejects duplicate JSON keys and validates detail shapes. It uses exact membership. Invalid evidence yields `evaluator_error` for eligible rows. | [Scorer controls](tests/test_scorer_validation.py) include the original substring case, stale grades, malformed objects, repeated IDs and paused or unlaunched rows. Twenty historical score reports passed the format checks. |
| A05 · Timestamp variation hid repeated work | [Progress tracking](src/repopilot/orchestrator/progress.py) normalizes recognized diagnostic time prefixes, duration contexts and structured log metadata only in its comparison key. | [Stall controls](tests/orchestrator/test_diagnostic_progress.py) reach the first checkpoint on observation four and stop on seven. Changes to assertion values reset the counter. The original observations remain available. |
| A06 · A supported native runner looked broken | [The SymPy reader](src/repopilot/orchestrator/native.py) checks verbose `bin/test` names, file counts, terminal markers, skips, expected failures, errors, traceback identities, totals and exit code. Unknown successful formats produce `unsupported_runner`. | [Captured output tests](tests/orchestrator/test_native_runner.py) and a [clean SymPy replay](tests/replay_sympy.py) cover successful, mixed, partial and inconsistent results. |

The audit also noted repeated selectors with options. [Selector handling](src/repopilot/orchestrator/runners.py) preserves recognized option arguments when removing duplicate pytest targets. [Tests](tests/orchestrator/test_runners.py) cover quoted expressions, identical option values and paths, incomplete options, unknown flags and wildcards.

## Reading the outcome

Use the candidate and case hashes to join `acceptance` (suite), `case_evidence` (input coverage and circular assertions) and `verification` (combined verdict). A suite may pass while verification remains `inconclusive`. Official SWE-bench scoring remains a separate observation.

* **Calculator** — The reversed partial repair passed the protected test and repeated example before the fix. Its candidate digest was `d120de1c4235573c773b6385d49fe9dde53e1c737315921e09d1b4e2149f6643`. The new trace identifies `divide(0, 0)` as missing. The full repair covers both cases.
* **SymPy** — The original native command yields 30 matching IDs on the base and the candidate. The previously faulty patch `b4586eb69fa25d35eb2cfecaf9bc9a675ec16f35927b9c563301385671d00639` remains unverified because both sides of the example use the same printer. The replay requires a circular assertion on line 6. It uses scripted decisions.
* **Xarray** — A first pass through the stricter case checker missed the existing round-trip assertion. The checker now follows the input construction and the two operations back to the compared original. [The replay](tests/replay_xarray.py) requires both calls to link to line 7 and keeps its historical focused `-k stack` scope. A discarded transformation cannot supply evidence.

## Configuring requirements

The automatic check recognizes distinct named calls with simple scalar positional literals. It scans for up to 32 cases with up to 16 arguments each. It does not execute issue text. Exception requirements like `must raise InvalidInputError` are scoped to the same sentence. Evidence may come from a passing frozen example or a passing protected test. Automatic test inspection is bounded to 32 protected files, 512,000 characters per file and simple undecorated top-level test functions.

For behavior that needs operator review, map a canonical call or a descriptive requirement to a trusted test ID. Only include IDs in the configured test scope. These example keys are illustrative.

```yaml
harness_revision: v2
case_tests:
  "parse(0)": "tests/test_parse.py::test_zero"
  "Preserve Unicode on round trip": "tests/test_parse.py::test_unicode_round_trip"
```

A configured mapping takes precedence over inferred evidence for that case. The named test must execute and pass on the candidate. Review the assertion in the mapped test before relying on it. A waiver for an unrelated baseline failure cannot waive a required test.

## Limits

- Static matching cannot infer every requirement from prose or prove independence for arbitrary Python. Helpers, aliases, decorators, multiple requirements in one sentence and dynamic inputs may need reviewed mappings. The same-producer check is conservative and can flag legitimate comparisons.
- Supported independent test commands can be joined by `&&`. Opaque shell compounds and incomplete or conflicting evidence withhold acceptance. A recognized single nonverbose summary may supply counts alone. It cannot satisfy a required test ID without evidence of that ID.
- The secret filters cover known patterns and configured values. They can mask an entire text field. Continue using isolated checkouts without credentials.
- The [release policy](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L311) still requires fresh paired evidence before a default change. These are offline regression checks. They do not measure autonomous success rate or savings. No live model inference or new official benchmark scoring was used for these fixes.

## Reproduction

Use the repository's development dependencies, running Docker, cached evaluation images and original local historical artifacts for the optional replay files. Executing the following suite includes those files explicitly.

```powershell
python -m ruff check src tests
python -m ruff format --check src tests
git diff --check
python -m pytest -q tests -m "not integration" --tb=short -rs
python -m pytest -q tests -o "python_files=test_*.py replay_*.py" --cov=src/repopilot --cov-fail-under=80 --tb=short --disable-warnings -rfs
```
