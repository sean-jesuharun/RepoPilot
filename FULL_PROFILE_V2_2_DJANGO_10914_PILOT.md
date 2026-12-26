# RepoPilot v2.2 live pilot — Django 10914

**SWE-bench graded the patch as resolved. RepoPilot stopped with an inconclusive local check.** The original Django test required the old default. The benchmark updates that assertion to require the new default. The agent preserved the protected test and exported its source and documentation changes for independent evaluation.

## What happened

Django could save small files uploaded from memory and larger files uploaded through a temporary file with different permissions. The issue requested a default of `0o644`. The agent changed `FILE_UPLOAD_PERMISSIONS` from `None` to `0o644` in `django/conf/global_settings.py` and updated the settings reference and deployment checklist. It changed no tests.

| Decision | Observed action |
|---|---|
| 1 | Inspected storage, wrote a reproduction for both upload paths and checked an explicit override. RepoPilot confirmed the defect on a second base checkout. |
| 2–3 | Located the setting and read the related documentation. |
| 4 | Edited three files and passed the frozen example. |
| 5 | Requested completion. RepoPilot reapplied the candidate and ran Django's original suite. |

The original test at `tests/test_utils/tests.py:1102` used `assertIsNone(default_storage.file_permissions_mode)`. The patch returned 420, the decimal spelling of `0o644`. The original suite therefore went from 99 passes and one skip to 98 passes, one failure and one skip. RepoPilot stopped with `FAILED / verification_inconclusive`. The test suite really failed under its old expectation. Ignoring failures automatically would be unsafe.

## Independent evidence after export

| Check | Original checkout | Exported patch |
|---|---|---|
| Updated Django assertion from the evaluation fixture | Failed | Passed |
| Other required tests | 98/98 | 98/98 |
| Independent default-mode checks | 1/4 | 4/4 |
| Explicit override of `0o640` | 4/4 | 4/4 |
| Saved bytes intact | 8/8 | 8/8 |

Two fresh offline containers ran the same evaluation test change and an independent storage probe. With umask `022` the original produced `0o644` for memory and `0o600` for temporary uploads. With umask `077` both were `0o600`. The candidate produced `0o644` in all four default cases. One existing test remained skipped on both trees.

The official SWE-bench 5.0.2 Docker scorer independently reported `graded_pass`, with 1/1 `FAIL_TO_PASS` and 98/98 `PASS_TO_PASS`. The [graded result](benchmarks/results/v22_django_10914_live_01/official/results.json) retains `agent_verified=false` and `disagreement=true`. The [original results](benchmarks/results/v22_django_10914_live_01/v2/6a260212976a4afdaceb33ec38957deb/full/results.json) remain unmodified. The trace, patch, prediction and scorer patch agree on SHA-256 `b68869bcad61b5ba745f9d3126e3a50768f93be3a528a4164c06dc7a1eb8c181`.

## Scope and cost

- One historical SWE-bench Lite task from the [existing fixture](tests/fixtures/swebench_lite_sample.jsonl), with no previous solve trace found under `benchmarks/results`. This was a new local solve, not a blind held-out study.
- [Validated v2.2 snapshot](FULL_PROFILE_V2_2_VALIDATION.md), full profile, ChatGPT login through Codex CLI 0.179.0, requested `gpt-6.3-astra` with low effort. All five inference events recorded ChatGPT authentication. The first CLI input hash matched the reconstructed initial request. The evaluation assertion was absent from that request and the recorded tool exchanges.
- 5 of 16 steps, 55,516 input and 1,109 output tokens including CLI overhead, 56,625 of 250,000 total. Solve duration 207.7 seconds excluding dry run and independent grading. No governance blocks or protected file changes.
- Base `e7fd69d051eaa67cb17f172a39b57253e9cb831a`, testbed Python 3.6.13, image `sha256:f26f0db931c6c1e785ab8287e1ea4f5f948846267db159deaf90b3fe7adea4e9`. All 102 historical reference checksums remained unchanged.

## Decision

Continue small, independently graded pilots. Record conflicts with pre-existing expectations separately from genuine regressions and infrastructure failures. Keep protected tests intact and keep local completion separate from official scoring. One successful patch cannot establish a solve rate, justify a default change or demonstrate a profile advantage.

## Local artifacts

[Trace](benchmarks/results/v22_django_10914_live_01/v2/6a260212976a4afdaceb33ec38957deb/full/django__django-10914/trace.json) · [Patch](benchmarks/results/v22_django_10914_live_01/v2/6a260212976a4afdaceb33ec38957deb/full/django__django-10914/patch.diff) · [Official summary](benchmarks/results/v22_django_10914_live_01/official/summary.md) · [Official report](benchmarks/results/v22_django_10914_live_01/official/logs/run_evaluation/repov22-10914-6a260212/v2-repopilot-full__gpt-6.3-astra/django__django-10914/report.json) · [Independent results](benchmarks/results/v22_django_10914_live_01/independent_replay.json) · [Storage probe](benchmarks/results/v22_django_10914_live_01/probe.py.txt) · [Replay](benchmarks/results/v22_django_10914_live_01/replay.py.txt) · [Grading invocation](benchmarks/results/v22_django_10914_live_01/grade.py.txt)

The result directory is ignored by Git. The live invocation below consumes account allowance. Preflight used the same command with `--dry-run` appended.

```powershell
python -m repopilot benchmark --tasks tests/fixtures/swebench_lite_sample.jsonl --instance-ids django__django-10914 --config configs/codex.yaml --profile full --max-workers 1 --limit 1 --output-dir benchmarks/results/v22_django_10914_live_01
```
