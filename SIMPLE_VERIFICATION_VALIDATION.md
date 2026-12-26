# Simple verification v2.5 · Validation and operating notes

**Use the simple policy for full v2 experiments.** The standard path does not invoke a reviewer. Local completion means the frozen example works, the selected checks show no new failures and the patch passed integrity checks. It does not establish that every interpretation of the issue is satisfied. Use official SWE-bench resolution as the primary outcome for ablations.

## How to run it

The existing [Codex configuration](configs/codex.yaml) and [v2 configuration](configs/v2.yaml) select this policy with the full profile. No migration of old files is needed.

```yaml
harness_revision: v2
verification_policy: simple
```

With review off, omitting `verification_policy` selects simple for v2. Use `verification_policy: strict` for the old v2.2 checks. Older explicit review configurations still use the contextual workflow. Combining simple with an active reviewer is rejected. The legacy profile path is unchanged.

1. INIT records the base checkout, environment and selected test results. REPRODUCE confirms the frozen example on the original code.
2. VERIFY uses a fresh copy, applies the candidate, checks the patch bytes, reruns the example, checks changed Python syntax and runs required lint if configured.
3. RepoPilot runs the same selected tests. It compares test identities and failure reasons. Matching pre-existing failures are warnings. No extra requirements are extracted from issue prose. Explicit operator requirements still count.
4. A new failure or a broken reproduction sends the candidate back for correction within budget. Repeating the same unsuccessful submission stops the loop. Missing or unreliable results cannot earn a pass. A patch integrity failure prevents export.
5. RepoPilot rechecks the patch after execution and exports the selected candidate. The PR report lists matching baseline failures. The trace records `verification.comparison` and `check_verdict`. A local `known` verdict means completion with warnings when `agent_verified` is true.

See the [implementation plan](SIMPLE_VERIFICATION_IMPLEMENTATION_PLAN.md), [comparison rules](src/repopilot/orchestrator/verification.py), [clean execution](src/repopilot/orchestrator/candidates.py), [retry handling](src/repopilot/orchestrator/agent_loop.py) and [focused tests](tests/orchestrator/test_simple_verification.py).

## Real GPT cases

The six affected issues used the same public task rows, initial request hashes, pinned images, test plans and limits as the [v2.4 study](CONTEXTUAL_VERIFICATION_V2_4_VALIDATION.md). Full v2 ran through Codex CLI with ChatGPT authentication and `gpt-6.3-astra` at low effort. Each attempt allowed 16 steps, 250,000 tokens and 1,800 seconds. Flask 4045 retained its compatible offline dependencies. Xarray retained the focused stack tests. Official Docker grading ran separately.

| Trace | Local v2.4 | Local v2.5 | Official | Target | Preservation | Calls | Tokens |
|---|---|---|---|---:|---:|---:|---:|
| [Pytest 9359](benchmarks/results/v25_simple_01/v2/fbf0af450b4e48f0ba2fbfb7170653e7/full/pytest-dev__pytest-9359/trace.json) | Review | Passed | Resolved | 1/1 | 54/54 | 4 | 48,260 |
| [Xarray 4094](benchmarks/results/v25_simple_01/v2/fbf0af450b4e48f0ba2fbfb7170653e7/full/pydata__xarray-4094/trace.json) | Passed | Passed | Resolved | 1/1 | 862/862 | 5 | 59,581 |
| [Matplotlib 23299](benchmarks/results/v25_simple_01/matplotlib_retry/v2/562ae43b628c4b608b2478d53de9c289/full/matplotlib__matplotlib-23299/trace.json) | Review | Passed with warnings | Resolved | 1/1 | 192/192 | 7 | 81,137 |
| [SymPy 12481](benchmarks/results/v25_simple_01/v2/fbf0af450b4e48f0ba2fbfb7170653e7/full/sympy__sympy-12481/trace.json) | Review | Inconclusive | Resolved | 1/1 | 7/7 | 9 | 115,597 |
| [Flask 4045](benchmarks/results/v25_simple_01/v2/fbf0af450b4e48f0ba2fbfb7170653e7/full/pallets__flask-4045/trace.json) | Review | Regression | Failed | 1/2 | 50/50 | 13 | 149,256 |
| [Flask 4992](benchmarks/results/v25_simple_01/v2/fbf0af450b4e48f0ba2fbfb7170653e7/full/pallets__flask-4992/trace.json) | Review | Passed | Failed | 0/1 | 18/18 | 4 | 44,776 |

**Four passed locally and four resolved officially. Only three passed both.** Local approvals increased from one to four. Official resolutions stayed at four. The new policy also approved one officially failing patch. Only Xarray and Flask 4045 produced byte-identical patches across these two campaigns.

- Pytest passed all 54 selected tests. The test ID in example console output did not impose an extra requirement.
- Xarray passed its example and 18 selected tests in one clean verification, without another independent proof cycle.
- Matplotlib's first attempted edit raised `KeyError` during the solver's own check. The corrected patch passed the example. Two out of 206 local checks had the same warning failures before and after. Both are identified in the [generated report](benchmarks/results/v25_simple_01/matplotlib_retry/v2/562ae43b628c4b608b2478d53de9c289/full/matplotlib__matplotlib-23299/pr_description.md).
- SymPy newly failed `test_args` because it previously expected overlapping cycles to raise an error. The solver resubmitted the same patch and example. RepoPilot stopped before repeating the same verification. The official target passed. This is a local false negative relative to grading.
- Flask 4045 submitted two candidates with the same two new local failures in tests that used dotted names. The stagnation guard stopped the loop. The [official output](benchmarks/results/v25_simple_01/grading/v2/0af93ca4e125422ea54d3f48a2fbd821/full/logs/run_evaluation/repopilot-v25-simple-01/v2-repopilot-full__gpt-6.3-astra/pallets__flask-4045/test_output.txt) shows the blueprint fix passed but the custom endpoint still raised `AssertionError` where `ValueError` was expected.
- Flask 4992 is a local false positive relative to grading. The example and 18 tests accepted `mode="b"`. The [official test](benchmarks/results/v25_simple_01/grading/v2/0af93ca4e125422ea54d3f48a2fbd821/full/logs/run_evaluation/repopilot-v25-simple-01/v2-repopilot-full__gpt-6.3-astra/pallets__flask-4992/test_output.txt) expected `text=False`. The simpler verifier has no way to detect a contract absent from its checks. Do not use local completion alone for automatic merging.

### Cost and interruptions

VERIFY made **zero model calls**. The six completed attempts used 42 solver calls and 498,607 reported tokens. The previous six used 36 calls including review and 414,375 tokens. In particular, the solver spent additional calls on SymPy and Flask 4045 after receiving failures. The samples provide no evidence of a net cost saving. Concurrent Docker tests and solver variability limit timing comparisons.

The first [Matplotlib attempt](benchmarks/results/v25_simple_01/v2/fbf0af450b4e48f0ba2fbfb7170653e7/full/matplotlib__matplotlib-23299/trace.json) reached the Codex subscription limit after one successful call and 11,947 reported tokens. The CLI stopped before grading. The [first five grades](benchmarks/results/v25_simple_01/grading/v2/0af93ca4e125422ea54d3f48a2fbd821/full/results.json) came from copies of the original predictions and patches without further inference. Only Matplotlib was retried in a new directory with the same settings. Its [retry report](benchmarks/results/v25_simple_01/matplotlib_retry/v2/562ae43b628c4b608b2478d53de9c289/full/results.json) supplies the sixth grade. Including the interrupted attempt gives 510,554 reported tokens. No earlier run was overwritten.

## Validation evidence

- [Comparison CSV](benchmarks/results/v25_simple_01/comparison.csv) and [integrity checks](benchmarks/results/v25_simple_01/integrity.json) reconcile all six final patch hashes across trace, exported file, prediction and scorer copy. Each submitted patch applied. The [inventory](benchmarks/results/v25_simple_01/before.json) covers 656 previous benchmark files, root Markdown documents and configurations. All retained their original bytes.
- [Historical comparison](benchmarks/results/v25_simple_01/historical.csv) reapplies the test decision to stored results from nine v2.3 and six v2.4 runs. These are offline checks of the policy, not fresh solves. A [decision matrix](benchmarks/results/v25_simple_01/decisions.json) checked all 13,122 combinations of four tests with three outcomes each before and after, with and without one required test.
- The first full suite had 954 passes and one failure. A historical control used the old implicit default. The control now requests strict mode explicitly. A separate test exercises the same example under the new default. [Both passed with Docker](benchmarks/results/v25_simple_01/docker-controls.xml). Only that test file changed after the benchmark launched.
- [Final regression suite](benchmarks/results/v25_simple_01/suite-final.xml) passed all 956 tests with 195 warnings and 93.71% statement coverage. Ruff lint, Ruff format and Git whitespace checks passed. Experiment links depend on the local result archives.
