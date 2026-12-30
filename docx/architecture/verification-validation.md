# RepoPilot v2.6 cleanup validation

The [implementation plan](verification-plan.md) covers the migration from `repopilot-v2.5` at `7df5244405cb909abbc5be37fef45755035ed7d0`. [Configuration and migration instructions](../../README.md#verification-in-v26) cover new runs. The original tag remains the reference for reproducing retired modes.

## Architecture verified

- The v2 factory constructs one verifier per run. The agent loop receives complete, retry, repair or stop decisions. Shared execution and recovery live in [engine.py](../../src/repopilot/verification/engine.py).
- [Simple](../../src/repopilot/verification/simple.py) needs no contextual imports or reviewer. [Contextual](../../src/repopilot/verification/contextual/verifier.py) owns the additional evidence checks and reviewer limits. Its internal checks cannot be selected as a third mode.
- The legacy harness remains available. Retired verification selectors fail validation before execution. Archived shadow decisions remain inspectable offline. For the old model-backed shadow workflow, use the original tag in a separate checkout.
- New v2 manifests identify the mode and policy revision. Contextual manifests also record the reviewer limits. Reports continue to distinguish local checks from official grading.

## Test results

| Check | Result |
| --- | --- |
| Full suite including Docker and historical replays, Python 3.11.1 on Windows | 967 passed, 195 warnings, 93.85% line coverage against an 80% threshold |
| Both acceptance functions against the frozen tag | 13,226 controlled inputs per mode, no differences in verdicts or details |
| Saved baseline and candidate comparisons | 33 pairs per mode, no differences |
| Contextual decision replay | 9 v2.3 and 6 v2.4 decisions matched |
| Final offline suite after reporting changes | 831 passed, 137 Docker or integration cases deselected |
| Final Docker verification tests for both modes | 9 passed |
| Ruff lint, formatting and Git whitespace checks | Passed |
| Archive preservation | All 844 prior files under `benchmarks/results` matched the original paths and SHA-256 hashes |

The full suite ran before the final telemetry changes to preserve reviewer limits and tolerate missing revision labels. Only telemetry and one configuration test file changed afterward. The final two test runs above cover those changes. The counts overlap.

## What the comparisons establish

The reference was the tagged `orchestrator/verification.py`. For each mode, compare the returned verdict and the entire details dictionary. The grid uses four test IDs, each passing or failing with one of two reasons. Cross all 81 baseline states with all 81 candidate states, with and without one required test. Another 104 checks exercise changes in scope, plan, runner, timeouts, errors, missing IDs, skips, frames, stages, unexpected passes, collection and deselection.

The archived comparison uses saved `base_check` and `check.result` data with identical inputs to each implementation, including the same default test requirements. There were 9 pairs from v2.3, 6 from v2.4 and 18 from 23 v2.5 traces. Only traces with comparable event pairs contribute. Separately, offline contextual replay checks the recorded decision against its saved evidence and identity.

These are regression checks on the verifier. Docker tests use scripted solver responses. There was no fresh provider inference or official SWE-bench regrading. The results do not measure any change in issue resolution rate.

## Reproduction

Run from the project root with the development dependencies, Docker, local images and historical fixtures available. Use a fresh output directory for any additional reports. The validation run used an isolated, ignored `benchmarks/results/v26_cleanup_01` directory.

```powershell
python -m pytest -q tests -o "python_files=test_*.py replay_*.py" --cov=src/repopilot --cov-fail-under=80 --cov-report=term-missing --disable-warnings --tb=short -rs
python -m pytest -q tests -o "python_files=test_*.py replay_*.py" -m "not integration and not docker"
python -m pytest -q tests/integration/test_contextual_verification.py
python -m ruff check src tests
python -m ruff format --check src tests
git diff --check
```
