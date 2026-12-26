# RepoPilot v2.2 live GPT benchmark

**Seven of nine distinct issues passed official grading after two separately authorized setup retries.** The first nine launches had six official passes, one graded failure and two setup blocks. No issue received more than one live solve. The two retries each provided the first model call for a previously blocked issue.

| Group | Official passes | Local completions | GPT calls | Reported tokens |
|---|---:|---:|---:|---:|
| Four new issues | 3/4 | 2 | 28 | 335,993 |
| Five original issues on standard images | 3/3 graded, 2 blocked | 1 | 14 | 160,514 |
| Two adjusted retries of blocked tasks | 1/2 | 0 | 14 | 160,739 |
| All distinct issues after retries | 7/9 | 3 | 56 | 657,246 |

The main reliability gap is local verification. All three local completions passed official grading. Four additional patches passed grading despite RepoPilot withholding completion. This sample is too small to estimate a general success rate.

## Protocol

We ran four issues with no previous local solve trace, then the original five issues. The four new issues were selected from SWE-bench Lite for distinct Python behaviors and runnable test commands. They were new to this workspace’s solve history, not necessarily to model training. Django 10914 from the previous pilot is excluded.

Each task used the [unchanged Codex configuration](configs/codex.yaml), full profile, one worker, ChatGPT login and `gpt-6.3-astra` at low effort. Each solve had 16 steps, 250,000 total tokens and 1,800 seconds. Reported tokens include Codex overhead. Source, tests and configuration matched [the v2.2 snapshot](FULL_PROFILE_V2_2_VALIDATION.md). No implementation files were edited.

The solve inputs contained the issue, base, image, version, setup and test command. They excluded reference solutions, grading test changes and hints. The historical issue texts and commits matched all five originals. Xarray and Matplotlib’s old local rows lacked evaluation scripts, so this run used the official SWE-bench Lite activation and test commands. The official Docker scorer used its original task definitions throughout. RepoPilot’s local verdict and the official grade are separate measurements.

## Four fresh issues

| Task | Behavior | GPT calls | Tokens | RepoPilot | SWE-bench | Required fixes | Preserved tests |
|---|---|---:|---:|---|---|---:|---:|
| Pylint 5859 | Recognize punctuation-only note tags | 4 | 47,034 | Passed | Resolved | 1/1 | 10/10 |
| SymPy 12481 | Accept overlapping permutation cycles | 16 | 200,500 | Regression | Resolved | 1/1 | 7/7 |
| scikit-learn 13584 | Print estimators with array parameters | 4 | 43,490 | Passed | Resolved | 6/6 | 3/3 |
| Flask 4992 | Load binary configuration files | 4 | 44,969 | Inconclusive | Failed | 0/1 | 18/18 |

The last two columns count the official `FAIL_TO_PASS` and `PASS_TO_PASS` checks. SymPy’s original suite expected an exception for overlapping cycles. The official test change removes that expectation. The final patch was checked four times with the same failure before retries ran out. One stale search was blocked.

Flask 4992 illustrates two distinct problems. The local case checker treated `open('foo.toml', 'rb')` in an error message as a separate requirement. The evaluator expected `text=False` while the issue’s example used `mode="b"`. An [independent probe](benchmarks/results/v22_gpt_campaign_01/flask_4992_tomllib.json) on Python 3.11 confirmed that the frozen patch loads real TOML via `mode="b"`, preserves ordinary JSON loading, and rejects `text=False`. The official grade stands.

## Five historical issues on standard images

| Task | GPT calls | Tokens | RepoPilot | SWE-bench | Required fixes | Preserved tests |
|---|---:|---:|---|---|---:|---:|
| Flask 4045 | 0 | 0 | Setup blocked | Ungraded | — | — |
| Django 11099 | 4 | 42,358 | Passed | Resolved | 3/3 | 19/19 |
| Pytest 9359 | 4 | 48,183 | Inconclusive | Resolved | 1/1 | 54/54 |
| Xarray 4094 | 0 | 0 | Setup blocked | Ungraded | — | — |
| Matplotlib 23299 | 6 | 69,973 | Inconclusive | Resolved | 1/1 | 192/192 |

- **Pytest** passed its example and all 54 local tests. The verifier required `test_statement.py::test_right_statement` from the issue’s sample output as though it were a repository test.
- **Matplotlib** corrected a failed intermediate edit. Both the untouched checkout and final candidate had the same two missing-warning failures in `test_rcparams_init` and `test_rcparams_update`. Without reviewed exceptions, local verification withheld acceptance.
- **Flask** had 118 failures and 11 errors before any model call. The original image combined old Flask code with Werkzeug 2.3.7 and setuptools 70.0.0. Problems included a removed `as_tuple` argument and warnings treated as errors.
- **Xarray** selected the testbed interpreter. Four categorical tests failed because pandas required newer Xarray, and an unexpected pass in `test_copy_coords` made the suite inconclusive. The baseline collected 889 tests.

The initial nine launches yielded seven official grades, six resolutions, one graded failure and two empty submissions. These runs used 496,507 reported tokens. The two blocked attempts remain in this count.

## Separate environment and scope retries

The user authorized one adjusted live run per blocked task after automatic approval review flagged the changed conditions and additional allowance. Both used the same full profile and model limits. The unmodified official grading scope still applies to these predictions.

- **Flask 4045** used a separate offline image based on the original with Werkzeug 2.0.3 and setuptools 65.5.1. All 179 tests passed on that baseline. The parser initially rejected six captured application logs starting with `ERROR`. Removing only those lines from the saved log changed its classification to passed. The live retry used `--show-capture=no` and the same two test files.
- **Xarray 4094** used the original image and a focused local scope, `pytest -rA xarray/tests/test_dataset.py xarray/tests/test_dataarray.py -k stack`. This scope checks stacking behavior and omits unrelated baseline problems. It cannot establish that the full local suite passed.

| Adjusted task | GPT calls | Tokens | RepoPilot | SWE-bench | Required fixes | Preserved tests |
|---|---:|---:|---|---|---:|---:|
| Flask 4045 | 10 | 112,748 | Regression, stalled | Failed | 1/2 | 50/50 |
| Xarray 4094 | 4 | 47,991 | Inconclusive | Resolved | 1/1 | 862/862 |

Flask passed `test_dotted_name_not_allowed`. Two local tests still exercised dotted blueprint names. Official grading also required a dotted custom endpoint to raise `ValueError`, while the existing endpoint check raised `AssertionError`. The submitted patch only changed blueprint name validation.

Xarray passed all 18 selected local tests, the reproduction and the official target. RepoPilot reported two missing observations. The model used an intermediate assignment inside a `try` block and `xr.testing.assert_identical(unstacked, data)`. The static case checker missed the round trip in that form.

## Comparison with the prior full-profile experiments

| Issue | Earlier Kimi official result | Earlier calls | GPT v2.2 official result | GPT calls |
|---|---|---:|---|---:|
| Flask 4045 | Failed | 56 | Failed, adjusted environment | 10 |
| Django 11099 | Resolved | 14 | Resolved | 4 |
| Pytest 9359 | Failed | 74 | Resolved | 4 |
| Xarray 4094 | Resolved | 62 | Resolved, focused local tests | 4 |
| Matplotlib 23299 | Failed | 80 | Resolved | 6 |

The observed count increased from two to four resolutions on the original five tasks. The model, inference transport, budgets and harness changed, and two GPT runs used adjusted conditions. This is a descriptive comparison. It cannot establish which change caused the difference or whether full beats the other profiles.

## Evidence and preservation

- [Fresh results](benchmarks/results/v22_gpt_campaign_01/fresh/v2/af2037bc1ac44810a5f4eff97a0c9afd/full/results.json), [historical results](benchmarks/results/v22_gpt_campaign_01/historical/v2/daf5a9229c64452baae369c348b74cce/full/results.json) and [adjusted results](benchmarks/results/v22_gpt_campaign_01/diagnostics/v2/42f6d012d3644408b2c822d910b4c64a/full/results.json) include the per-task grades. Each directory also contains the individual traces, patch files, predictions and official evaluation logs.
- [Integrity record](benchmarks/results/v22_gpt_campaign_01/integrity.json) covers all eleven launches. Every live run recorded ChatGPT authentication. All nine first-request hashes recomputed successfully, and each graded patch matched its exported and scored bytes. No protected-file changes were reported. The 56 calls used 649,438 input and 7,808 output tokens.
- All 490 entries in the [pre-run inventory](benchmarks/results/v22_gpt_campaign_01/before.json) matched after testing, including 365 files under the previous results directory. All 102 entries in the older [v1 reference manifest](benchmarks/V1_REFERENCE_MANIFEST.json) also matched.
- Automatic approval review initially blocked the two additional live runs because of their changed context and additional allowance. They were launched only after explicit approval. The standard results, [Flask environment instructions](benchmarks/results/v22_gpt_campaign_01/flask_environment/build.txt) and [adjusted task inputs](benchmarks/results/v22_gpt_campaign_01/diagnostics.jsonl) remain separate.
- Local evidence under `benchmarks/results` is ignored by Git. No patches were pushed upstream. No RepoPilot source, test or configuration changes were made.
