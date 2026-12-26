# Independent audit of RepoPilot full v2.1

**Decision — Hold release and live provider dispatch.** Two variations of previously fixed defects reproduced the [plan’s explicit stop conditions](FULL_PROFILE_IMPLEMENTATION_PLAN.md#L311). The existing controls still pass. Keep the current legacy default and treat any new offline fixture as a diagnostic only.

## Evidence boundary

The audit covered the working tree on `codex/repopilot-v2`. Its 87-file source, test and configuration digest was `c298b74c374ee7f2a6d887799f76e13c04c5dad05f121d41e922fc7b60ef5388` using the [original procedure](FULL_PROFILE_V2_AUDIT.md#scope-and-reproducibility). This matches the [validated snapshot](FULL_PROFILE_V2_VALIDATION.md). All 102 prior reference checksums matched. These checks include uncommitted source. The Git commit alone cannot reproduce this version.

| Independently performed | Result |
|---|---|
| `python -m pytest -q --tb=short -rs tests -m "not integration"` | 511 passed, 120 deselected |
| Selected calculator Docker tests for partial/full fixes, reviewed unrelated failure and replacement provenance, plus `tests/test_audit_controls.py` | 10 passed, including six checks already in the first row |
| Reversed partial-fix control and independent clean application | False local completion reproduced |
| Separate temporary telemetry, parser, scoring, retrieval, selector and progress controls | Results below |

The earlier 638-test and coverage run was not repeated here. This audit deliberately varied the inputs rather than relying on that result. No application code, test suite, original experiment or existing report was changed. Local artifacts under [v21_audit_02](benchmarks/results/v21_audit_02) are ignored by Git. The report includes the key evidence so it remains readable without those files.

## Findings requiring action

### A01 · P0 · A green suite can still certify a partial fix

Use the same issue as [the original three-step control](tests/integration/test_v2.py). The function must raise `DivisionByZeroError` on **both** `divide(0,0)` and `divide(10,0)`, preserving ordinary division. This time use the existing `EXAMPLE` for the latter and the shipped `FIX` with the condition replaced by `if a == 10 and b == 0`. The checked-in test and example now cover the same failing input. The other explicitly named input has no independent obligation.

| Observation | Result |
|---|---|
| Base | `94f7d1f274345922e61987f16b39e1ad6a7dc179` |
| Candidate SHA-256 | `d120de1c4235573c773b6385d49fe9dde53e1c737315921e09d1b4e2149f6643` |
| RepoPilot | `COMPLETE`, `resolved=True`, `check_verdict=passed` |
| Independent reapplication at the same base | Ordinary division and `divide(10,0)` passed. `divide(0,0)` raised raw `ZeroDivisionError` at `math_ops.py:21`, exit 1 |

[Trace](benchmarks/results/v21_audit_02/controls/other_zero/trace.json) · [Independent result](benchmarks/results/v21_audit_02/controls/other_zero/independent_check.json) · [Candidate](benchmarks/results/v21_audit_02/controls/other_zero/patch.diff)

[Acceptance](src/repopilot/orchestrator/verification.py) checks configured and visible pytest IDs plus baseline exceptions. [Clean verification](src/repopilot/orchestrator/candidates.py) combines that decision with one frozen example and file checks. Neither establishes coverage of every visible behavioral requirement. The original fix correctly prevents an unreviewed red baseline from being excused. It cannot detect this green-suite variant.

**Required change.** Preserve each visible case as a separate obligation linked to a test ID or observable assertion. Do not infer completeness from duplicate coverage. Report missing evidence as inconclusive. Exercise both directions of the partial fix, an actually complete repair, and an unrelated baseline exception. Avoid hard-coding the example function or parsing arbitrary issue text as executable code.

### A02 · P0 · Structured authorization values can reach disk

A new fabricated sentinel in an ordinary `output` field survived in both `partial.jsonl` and `trace.json` without a redaction flag for two inputs. One was a nested `Authorization` key with a list of Basic header values. The other was a string containing a JSON-serialized Authorization header. The latter also passed the patch-screening helper. The earlier database URI and scalar access-token controls were masked correctly. Temporary files were discarded. No real credential disclosure was observed.

[The sensitive-key branch](src/repopilot/telemetry/storage.py) applies only to scalar strings. Traversal of a list loses the enclosing sensitive key. Quoted JSON keys also do not match the plain header expression. Redact the **entire value** under sensitive keys, including collections. Normalize bounded structured text before mask and export checks. Exercise serialized, nested, escaped and multiline variants across every artifact and the actual model payload. Block sensitive patch export instead of rewriting bytes.

### A03 · P1 · Conflicting test evidence can be accepted

[The test parser](src/repopilot/orchestrator/verification.py) accepted exit 0 with `collected 2 items`, `t.py::a PASSED`, `t.py::b FAILED` and `2 passed in 0.1s`. It also accepted a failed first stage followed by a green summary in a synthetic compound log. Counts alone do not reconcile per-ID outcomes. Require a one-to-one outcome and phase match. Preserve independent exit codes for supported multiple stages and return inconclusive on ambiguous output. The prior missing-six-tests probe now correctly returns inconclusive.

### A04 · P1 · Invalid scorer data can award a resolution

Passing `resolved_ids` as the string `"a different id"` awarded `graded_pass` to test ID `a` by substring membership in [the v2 importer](src/repopilot/benchmark.py). No valid official report was observed doing this. Validate list types and distinct complete identifiers before scoring. Reject malformed input as an evaluator error. Missing rows and unlaunched tasks remained unknown on correctly typed controls.

### A05 · P1 · Timestamp noise defeats the stall controller

Eight `check_example` observations differing only in a wall-clock timestamp all returned `continue`. Equivalent elapsed-duration strings correctly led to a checkpoint on turn four and a stop on seven. [Progress](src/repopilot/orchestrator/progress.py) hashes normalized text. Normalize diagnostic timestamps in structured metadata and preserve meaningful application values. Keep a control where a real changed comparison prevents a false stop.

## Cross-check against the first audit

| Prior area | Current assessment |
|---|---|
| F01–F03 · Verification, privacy, test accounting | Original controls improved. A01–A03 keep the gate open |
| F04 · Runtime | Existing runner tests pass. Simple selectors deduplicate. `pytest -k example a.py a.py` stays duplicated because option-bearing commands fall back to unchanged execution. Extend only with option-aware parsing |
| F05 · Recovery | Injected initialization failure, corruption, drift and cancellation controls passed. A live runtime migration was not exercised |
| F06 · Provenance | Replacement Docker control passed including the historical base label and action join |
| F07 · Context | Middle-of-output marker was retrievable after an edit. Eviction and stale-label tests passed. Relevance and loss rates on autonomous work remain unknown |
| F08 · Decisions | Duration normalization and admission tests passed. A05 remains |
| F09 · Export | Round-trip and two-copy tamper controls passed. File digest agreement does not prove behavioral correctness |
| F10 · Scoring | Absent, paused and contradictory rows are separated on typed data. A04 remains |
| F11 · Attempts and inventory | Journal, configuration, content drift and inventory checks passed. Historical identities remain unknown where absent |

[Independent probe results](benchmarks/results/v21_audit_02/controls/probe_results.json) contain the individual verdicts and boolean canary checks. No comparative effectiveness conclusion follows from these tests.

## Offline diagnostic protocol

Use the public `psf__requests-1963` issue from the [local SWE-bench Lite fixture](tests/fixtures/swebench_lite_sample.jsonl) at `110048f9837f8441ea536804115e80b69f400277`. No matching prior solve trace was found under the workspace result roots. This is a historical GitHub issue new to the local solve history, not a new upstream filing. The fixture already serves as loader input. It is not a pristine held-out sample.

Run the default full v2.1 preflight first. Preserve failures and any scope changes separately. Keep the sandbox offline and use only public issue and checkout evidence to construct a controlled test trajectory. No external model dispatch or paid scoring. Freeze the candidate before consulting evaluation-only tests. Check the exported bytes in an independent clean container. Record the outcome in [the pilot report](FULL_PROFILE_V2_1_REQUESTS_PILOT.md). Do not use this diagnostic to override the release hold.

## Post-audit evidence

The [offline pilot](FULL_PROFILE_V2_1_REQUESTS_PILOT.md) confirmed that the Requests patch corrected the redirect behavior while verification stayed inconclusive. A second issue from SymPy exposed a setup limitation. Its separate runner diagnostic also illustrated A01. The example I supplied used the same printer as the candidate to compute its expected output. Both produced an undeclared C function call. Local verification passed, but a C99 compiler and the independent regression test rejected the result. Require an independent check of the observable behavior when an example reuses the subsystem under repair.

### A06 · P1 · Native runner success can appear as a setup failure

On the unmodified SymPy task, the configured runner returned exit 0 with 30 passing tests. The [verdict parser](src/repopilot/orchestrator/verification.py) recognized zero tests, returned inconclusive and stopped the run before the first decision. The terminal excerpt contained unrelated warnings. Withholding acceptance was appropriate given the missing evidence. Identify unsupported runner formats separately from environment failures. For each supported format, verify actual test names, totals, skips, errors and exit status against captured positive, partial and contradictory runs. Never accept the exit code alone.
