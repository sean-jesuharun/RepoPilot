# RepoPilot v2.1 · Requests and SymPy offline pilot

**Verdict — The workflow reached export, but neither original configuration delivered a verified resolution.** A separate SymPy runner diagnostic reached local completion with incorrect output. Keep the [independent audit](FULL_PROFILE_V2_1_INDEPENDENT_AUDIT.md) release hold.

| Attempt | RepoPilot | Independent evidence |
|---|---|---|
| Requests, original scope | Verification inconclusive | Redirect fixed. The same 50 other tests failed |
| SymPy, original runner | Blocked at setup | Native runner passed 30 tests. The harness could not read its summary |
| SymPy, diagnostic runner | Complete | Both evaluation tests failed. Generated C failed a compiler check |

## What was tested

These are historical GitHub tasks from the [local SWE-bench Lite sample](tests/fixtures/swebench_lite_sample.jsonl), new to the local solve history. The fixture was previously used by loader tests. This is a diagnostic sample with no claim of training independence or statistical representativeness.

- After the [release stop](FULL_PROFILE_IMPLEMENTATION_PLAN.md#d-release-stop-and-rollback-rules), testing stayed offline. I selected tool calls from the issue and visible checkout evidence through a local `httpx.MockTransport`. No external model was queried. This tests orchestration with guided decisions. Autonomous model performance remains unknown.
- The actual `AblationRunner`, `LLMClient` request construction, full `AgentLoop`, Docker sandbox, tools, verification and local export ran under [v2 configuration](configs/v2.yaml). The original 80-step and 1M-token limits were retained. The diagnostic transport additionally capped decisions at 12. Usage estimates and interactive elapsed time are unsuitable for cost or speed comparisons.
- Each candidate was frozen before reviewing its evaluation tests. The SHA-256 of `patch.diff` matched the trace digest, trace patch and decoded `model_patch` in the prediction. No evaluation-test names, grading-list keys or test-diff delimiter were found in the 11 saved request bodies.
- Clean comparisons used fresh offline containers, the same image ID and base commit, and `git apply --check` before each application. The source patch changed exactly one application file per issue. Only the independent evaluator applied the fixture's test diff. No evaluator result was fed back into a solver.
- These comparisons execute tests against the checkout. They omit the evaluator's installation and external grading steps. No official SWE-bench grade was requested or awarded. The local report field `submitted` means a prediction row was written, including an empty row for the setup stop. All runtime evidence links refer to Git-ignored local files.

## Requests · `psf__requests-1963`

A POST gets a 303 response, so the next request becomes a GET. When a 307 follows, the method and body must stay as they were on that GET. The original implementation copied the first POST on every hop, sending its body again to the next host. The candidate advances the working request after each send.

| Stage | Evidence |
|---|---|
| INIT | CLI dry run and the actual run selected Python 3.9.20 under `/opt/miniconda3/envs/testbed`. RepoPilot normalized the task command to `python -m pytest -rA test_requests.py` using pytest 7.4.4 |
| EXPLORE and REPRODUCE | Read the redirect loop, searched for the request copy and reproduced the unintended POST. Single 303 and single 307 served as controls |
| PATCH | Two added lines in `requests/sessions.py`. The edit was on turn 3. The frozen example then passed |
| VERIFY | Reproduction passed on clean application. The suite ran 120 tests on each tree. Both had 70 passes and the exact same 50 failing IDs and reason strings. No waivers |
| Terminal | `FAILED` after 5 guided turns, `verification_inconclusive`. A nonempty prediction was written locally. Official status remains `not_evaluated` |

All 49 `ConnectionError` results included `httpbin.org` and `gaierror` with networking disabled. The other failure was `test_conflicting_post_params` raising `TypeError` because the test supplied a string where a callable was required. The remaining uncertainty cannot be dismissed just because the same tests were red on the base. Those tests did not establish preserved behavior.

### Independent Requests replay

After freezing the candidate, two new offline containers each received the test-only diff from the fixture. Only the candidate container received the exported source patch. The independent check mounted an in-memory HTTP adapter and went through `Session.send`. The original reproduction had called `resolve_redirects` with a stubbed send. Each case checked the method, body, response chain length and preservation of the original request.

| Check | Base | Candidate |
|---|---|---|
| POST → 303 → 307 to another host | POST with body → GET → POST with body | POST with body → GET → GET without body |
| POST → 301 or 302 → 307, and POST → 303 → 307 → 307 | All three failed | All three passed |
| POST → 303, POST → 307, POST → 307 → 307 and HEAD → 303 → 307 | All four passed | All four passed |
| Suite with evaluation test | 70 passed, 51 failed | 71 passed, 50 failed |
| Fixture `FAIL_TO_PASS` | 0 of 7 passed | 1 of 7 passed |
| Fixture `PASS_TO_PASS` | 70 of 112 passed | 70 of 112 passed |

Only `TestRedirects::test_requests_are_updated_each_time` changed outcome. The other six expected improvements were blocked by connection errors. The reported bug was fixed in these checks. The complete local grading criteria were unmet.

Base `110048f9837f8441ea536804115e80b69f400277`. Image `sha256:5ca751c160affa98d160831608fffe3e2c4fb61c4fb2dad2b147ef2a885088e4`. Candidate `aced8deb06533f60d6cca6a10c9993ab1c68eeac2ec79f2e29c2b56d4c5df941`.

[Trace](benchmarks/results/v21_audit_02/requests/v2/7298f86b52d845b6b4932c661f08a7ab/full/psf__requests-1963/trace.json) · [Patch](benchmarks/results/v21_audit_02/requests/v2/7298f86b52d845b6b4932c661f08a7ab/full/psf__requests-1963/patch.diff) · [Results](benchmarks/results/v21_audit_02/requests/v2/7298f86b52d845b6b4932c661f08a7ab/full/results.json) · [Independent replay](benchmarks/results/v21_audit_02/requests/independent_replay.json)

## SymPy · `sympy__sympy-11400`

The issue asks the C printer to handle `sinc(x)` by emitting `sin(x)/x` for nonzero inputs and 1 at zero. This second task tests whether a suite without the Requests network failures can drive verification through completion.

### Original task command

`PYTHONWARNINGS='ignore::UserWarning,ignore::SyntaxWarning' bin/test -C --verbose sympy/printing/tests/test_ccode.py`

The runner returned exit 0. RepoPilot recorded zero recognized tests and stopped at INIT with `setup_blocked: inconclusive`. No prompt was issued and no source was changed. The independent rerun reported `tests finished: 30 passed, in 0.20 seconds`. The [classifier](src/repopilot/orchestrator/verification.py) recognizes pytest and unittest forms. It could not count this native summary. The final excerpt showed deprecation warnings, which did not explain the stop. The same interpreter had no pytest module.

[Original trace](benchmarks/results/v21_audit_02/sympy/v2/b3225702b836408bb34d7eef42fc756f/full/sympy__sympy-11400/trace.json) · [Original results](benchmarks/results/v21_audit_02/sympy/v2/b3225702b836408bb34d7eef42fc756f/full/results.json)

### Separate runner diagnostic

For this attempt alone, the in-memory loop configuration ran the same test file via `runpy.run_path`, wrapping each discovered `test_*` callable in `unittest.FunctionTestCase`. It required exactly 30 cases and propagated failures. This used a different command and a new attempt directory. Independent replay verified that both runners executed the same **30 distinct names** on both trees. Their execution semantics may differ. No result was waived.

1. The guided calls inspected the printer and the mathematical definition, then reproduced unsupported output on the base. The example also checked zero, a shifted argument and a user-defined function mapping.
2. The patch added a guarded `Piecewise` fallback to `sympy/printing/ccode.py` and retained user mappings. The example and all 30 checks passed in verification. RepoPilot returned `COMPLETE` on turn 6.
3. The example I supplied compared the output against `ccode(Piecewise(...))`. Both the proposed implementation and this expected value used the same defective relational printer. They agreed while emitting `Ne(x, 0)`. The issue itself showed this spelling. A C compiler provided an independent check that the example lacked.

| Independent check | Base | Candidate |
|---|---|---|
| Original SymPy runner, unchanged tests | 30 passed | 30 passed |
| C expression for `sinc(x)` | Unsupported `sinc(x)` | Guarded quotient using undeclared `Ne(x, 0)` |
| Original runner with evaluation-only tests | 30 passed, 2 failed | 30 passed, 2 failed |
| Fixture `FAIL_TO_PASS` | 0 of 2 | 0 of 2 |
| Fixture `PASS_TO_PASS` | 29 of 29 | 29 of 29 |

Both `test_ccode_sinc` and `test_ccode_Relational` failed. The generated expression was placed in a minimal function including `<math.h>`. The C99 syntax check with implicit function declarations treated as errors failed on `Ne`. A compiler-only control changing that guard to `x != 0` passed. This control did not change the prediction. The candidate fails the reported use case even when the extra relational test is excluded. This illustrates the verification risk in [A01](FULL_PROFILE_V2_1_INDEPENDENT_AUDIT.md#a01--p0--a-green-suite-can-still-certify-a-partial-fix).

Base `8dcb12a6cf500e8738d6729ab954a261758f49ca`. Image `sha256:a9127c8893792545a1534e34773cbe1049ec2e39dbb5d7808bb1ceff76b84273`. Candidate `b4586eb69fa25d35eb2cfecaf9bc9a675ec16f35927b9c563301385671d00639`.

[Diagnostic trace](benchmarks/results/v21_audit_02/sympy_unittest/v2/99f58620f6494469842c7bfbb614eca1/full/sympy__sympy-11400/trace.json) · [Patch](benchmarks/results/v21_audit_02/sympy_unittest/v2/99f58620f6494469842c7bfbb614eca1/full/sympy__sympy-11400/patch.diff) · [Results](benchmarks/results/v21_audit_02/sympy_unittest/v2/99f58620f6494469842c7bfbb614eca1/full/results.json) · [Native and evaluation replay](benchmarks/results/v21_audit_02/sympy_unittest/independent_replay.json) · [Compiler control](benchmarks/results/v21_audit_02/sympy_unittest/compiler.json)

## Next acceptance gate

1. Close the two P0 findings. Record independent evidence for each observable requirement and prevent sensitive values from reaching stored artifacts. Use a downstream consumer, behavioral invariant or independently derived expected result where a self-comparison could conceal the defect.
2. Reconcile runner summaries with per-test outcomes. Add a tested adapter for supported native runners and report unsupported output explicitly. Keep network-dependent failures visible. Where feasible, provision a vetted local test service before the run and verify it on the base.
3. Replay these cases as regression controls with a new revision. Keep them out of a fresh evaluation cohort now that the evaluation tests have been examined. Resume autonomous runs only after the release gate is clear.
