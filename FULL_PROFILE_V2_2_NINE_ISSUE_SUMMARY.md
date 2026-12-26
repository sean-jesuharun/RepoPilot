# What happened on the nine RepoPilot v2.2 issues

**SWE-bench accepted seven patches. RepoPilot marked three complete.** All three local completions passed official grading. The other four accepted patches show where local verification withheld approval. Both official failures involved Flask, for different reasons.

RepoPilot checks a patch against the original checkout and its own reproduction. SWE-bench grades the exported patch using evaluation tests that can add or change expectations. Flask 4045 and Xarray 4094 needed adjusted runs after the original setups stopped before any GPT call. Those two runs are included in the nine outcomes below.

## Four fresh issues

### 1. Pylint 5859 — Both passed

Pylint noticed comments tagged with words such as `YES:` but missed punctuation-only tags such as `???:`. Its matching rule expected a word boundary after the tag. RepoPilot changed the rule to recognize a colon, whitespace or the end of the line. The example and all 10 existing tests passed, along with the official regression test.

### 2. SymPy 12481 — Official pass, local regression

SymPy rejected a sequence of operations when two cycles used the same element. Applying the same swap twice, for example, should return to the starting position. RepoPilot allowed overlapping cycles and applied them in order.

The original test still required an exception. RepoPilot checked the same final patch four times and exhausted its retries. The evaluator removed the old expectation and checked that overlapping cycles produced the right result. The patch passed.

### 3. Scikit-learn 13584 — Both passed

Printing a model could crash when a setting was an array. Comparing arrays produced several answers where the printing code expected one yes or no. RepoPilot compared the printed representations of the settings instead. All nine local tests and all nine official checks passed.

### 4. Flask 4992 — Official failure, locally inconclusive

Flask opened configuration files as text, but Python’s TOML reader needs binary input. RepoPilot implemented the issue’s example, `mode="b"`. An independent check confirmed that real TOML loaded and ordinary JSON still worked. The official test used `text=False`, which the patch did not support.

The local checker stopped for a different reason. It treated an example of opening a file in the error message as a separate requirement. The official score remains a failure even though the suggested usage worked.

## Five historical issues

### 5. Flask 4045 — Official failure, local regression

The original environment failed before inference. With compatible dependencies and captured logs hidden, all 179 baseline tests passed. RepoPilot then made Flask reject blueprint names containing dots, as requested. Two existing tests relied on dotted names, and repeated verification stopped the run.

The official blueprint-name test passed. A second test expected a dotted route endpoint to raise `ValueError`. The unchanged endpoint code raised `AssertionError`. The patch addressed the named bug but met only one of the two official requirements.

### 6. Django 11099 — Both passed

Django accepted usernames ending in a newline because the validation pattern could match just before the final newline. RepoPilot made both username validators match the entire input. Existing valid names remained accepted, and all 22 official checks passed.

### 7. Pytest 9359 — Official pass, locally inconclusive

A failed assertion could display an extra line from the following decorated function. RepoPilot included decorator lines when calculating where a statement ends. The reproduction and all 54 existing tests passed.

The verifier saw `test_statement.py::test_right_statement` in the reporter’s example output and expected that exact test in the repository suite. Its absence blocked completion. The official regression test passed.

### 8. Xarray 4094 — Official pass, locally inconclusive

Combining and then separating one-dimensional variables could fail because a temporary coordinate remained. RepoPilot dropped that coordinate when selecting each variable.

Dependency conflicts and an unexpected pass blocked the original baseline. A focused retry passed 18 stacking tests. The model stored the result in a variable and checked it with `xr.testing.assert_identical`. RepoPilot’s checker missed that form of evidence. The official fix test and all 862 preservation checks passed.

### 9. Matplotlib 23299 — Official pass, locally inconclusive

Asking Matplotlib which drawing backend was active could make figures disappear. Restoring a previous setting caused Matplotlib to select a backend again. RepoPilot kept the selected backend when leaving the temporary settings block. Its first attempt failed the example, and the revised patch passed.

Two tests expected warnings that were absent both before and after the patch. RepoPilot had no approved exception for those failures, so it withheld completion. The official regression test and all 192 preservation checks passed.

## What the results tell us

The four local disagreements had three causes. SymPy changed behavior that an existing test required. Pytest and Xarray exposed mistakes in how RepoPilot interprets evidence. Matplotlib had pre-existing failures. These cases need different handling. Simply allowing failed tests would also risk approving incomplete patches.

The [campaign report](FULL_PROFILE_V2_2_GPT_CAMPAIGN_01.md) contains the original and adjusted results, budgets and links to traces and grading evidence.
