# Evidence from 18 RepoPilot runs

[Architecture review](../FULL_PROFILE_REVIEW.md) · Kimi K2.7 Code · five SWE-bench tasks

Each table uses the saved comparison cohort. An interrupted launch without a saved trace contributes no measurements. The totals cover recorded calls only. The model provider may bill other attempts separately.

Calls are one-based positions of `llm_call` events. E, R and P mean EXPLORE, REPRODUCE and PATCH. A transition belongs to the call that requested it. INIT and VERIFY use no model calls here. A call may dispatch multiple tools or a signal. A response that crossed the token limit is counted even when its tools never ran. Tokens include prompts and completions. Seconds come from RepoPilot, excluding separate official grading.

First edit counts the first successful `edit_file` or `create_file` outside the scratch directory. The final diff is authoritative for submitted files. The VERIFY column gives call numbers with + for accepted and − for rejected. A dash means the event never occurred. Official “empty” means the evaluator skipped the prediction. The baseline credit interruption is incomplete for profile comparisons.

## Flask · pallets__flask-4045

[Issue and task metadata](tasks/flask_4045.jsonl) · [Original comparison](results/flask_trial3_kimi/comparison.md) · Base `d8c37f43724c`

| Profile and trace | Calls E / R / P | All calls | Tools | First edit | VERIFY | Tokens | Seconds | RepoPilot | Official | Stop |
|---|---|---|---|---|---|---|---|---|---|---|
| [full](results/flask_trial3_kimi/full/pallets__flask-4045/trace.json) | 20 / 5 / 31 | 56 | 55 | 26 | 56+ | 523,307 | 753.3 | [yes](results/flask_trial3_kimi/full/results.json) | [unresolved](results/flask_trial3_kimi/full/logs/run_evaluation/flask3/repopilot-full__moonshotai__kimi-k2.7-code/pallets__flask-4045/report.json) | complete |
| [governance](results/flask_trial3_kimi/governance/pallets__flask-4045/trace.json) | 13 / 0 / 20 | 33 | 36 | 14 | 33+ | 363,535 | 444.1 | [yes](results/flask_trial3_kimi/governance/results.json) | [unresolved](results/flask_trial3_kimi/governance/logs/run_evaluation/repopilot-governance-20261204-130018/repopilot-governance__moonshotai__kimi-k2.7-code/pallets__flask-4045/report.json) | complete |
| [context_only](results/flask_trial3_kimi/context_only/pallets__flask-4045/trace.json) | 54 / 0 / 25 | 79 | 83 | 55 | 79+ | 868,250 | 1055.8 | [yes](results/flask_trial3_kimi/context_only/results.json) | [unresolved](results/flask_trial3_kimi/context_only/logs/run_evaluation/repopilot-context_only-20261204-145857/repopilot-context_only__moonshotai__kimi-k2.7-code/pallets__flask-4045/report.json) | complete |
| [baseline](results/flask_trial3_kimi/baseline/pallets__flask-4045/trace.json) | 63 / 0 / 0 | 63 | 63 | — | — | 1,008,524 | 839.6 | [no](results/flask_trial3_kimi/baseline/results.json) | [empty](results/flask_trial3_kimi/baseline/repopilot-baseline__moonshotai__kimi-k2.7-code.repopilot-baseline-20261204-125156.json) | token cap |

**Full trace** · [2](results/flask_trial3_kimi/full/pallets__flask-4045/trace.json#L277) · [12](results/flask_trial3_kimi/full/pallets__flask-4045/trace.json#L725) · [22](results/flask_trial3_kimi/full/pallets__flask-4045/trace.json#L1121) · [24](results/flask_trial3_kimi/full/pallets__flask-4045/trace.json#L1217) · [26](results/flask_trial3_kimi/full/pallets__flask-4045/trace.json#L1293) · [38](results/flask_trial3_kimi/full/pallets__flask-4045/trace.json#L1828) · [42](results/flask_trial3_kimi/full/pallets__flask-4045/trace.json#L1993) · [51](results/flask_trial3_kimi/full/pallets__flask-4045/trace.json#L2377) · [56](results/flask_trial3_kimi/full/pallets__flask-4045/trace.json#L2582)

**Full artifacts** · [Patch](results/flask_trial3_kimi/full/pallets__flask-4045/patch.diff) · [Submission](results/flask_trial3_kimi/full/predictions.jsonl) · [Scorer log](results/flask_trial3_kimi/full/evaluation.log) · [Test output](results/flask_trial3_kimi/full/logs/run_evaluation/flask3/repopilot-full__moonshotai__kimi-k2.7-code/pallets__flask-4045/test_output.txt)

| Full phase | Prompt | Completion | Total | Shell calls | Read lines | Already seen | Last prompt |
|---|---|---|---|---|---|---|---|
| EXPLORE | 169,470 | 760 | 170,230 | 0 | 974 | 166 | 8,639 |
| REPRODUCE | 40,537 | 274 | 40,811 | 2 | 0 | 0 | 7,768 |
| PATCH | 310,746 | 1,520 | 312,266 | 8 | 731 | 456 | 11,852 |

## Django · django__django-11099

[Issue and task metadata](tasks/django_11099.jsonl) · [Original comparison](results/django_11099_kimi_round1/comparison.md) · Base `d26b2424437d`

| Profile and trace | Calls E / R / P | All calls | Tools | First edit | VERIFY | Tokens | Seconds | RepoPilot | Official | Stop |
|---|---|---|---|---|---|---|---|---|---|---|
| [full](results/django_11099_kimi_round1/full/django__django-11099/trace.json) | 4 / 3 / 7 | 14 | 13 | 8 | 14+ | 76,708 | 191.5 | [yes](results/django_11099_kimi_round1/full/results.json) | [resolved](results/django_11099_kimi_round1/full/logs/run_evaluation/django11099-full-round1/repopilot-full__moonshotai__kimi-k2.7-code/django__django-11099/report.json) | complete |
| [governance](results/django_11099_kimi_round1/governance/django__django-11099/trace.json) | 3 / 0 / 2 | 5 | 5 | 4 | 5+ | 21,839 | 73.7 | [yes](results/django_11099_kimi_round1/governance/results.json) | [resolved](results/django_11099_kimi_round1/governance/logs/run_evaluation/django11099-governance-round1/repopilot-governance__moonshotai__kimi-k2.7-code/django__django-11099/report.json) | complete |
| [context_only](results/django_11099_kimi_round1/context_only/django__django-11099/trace.json) | 6 / 0 / 13 | 19 | 21 | 8 | 19+ | 111,969 | 260.4 | [yes](results/django_11099_kimi_round1/context_only/results.json) | [resolved](results/django_11099_kimi_round1/context_only/logs/run_evaluation/django11099-context-only-round1/repopilot-context_only__moonshotai__kimi-k2.7-code/django__django-11099/report.json) | complete |
| [baseline](results/django_11099_kimi_round1/baseline/django__django-11099/trace.json) | 6 / 0 / 10 | 16 | 14 | 8 | 16+ | 46,904 | 297.5 | [yes](results/django_11099_kimi_round1/baseline/results.json) | [resolved](results/django_11099_kimi_round1/baseline/logs/run_evaluation/django11099-baseline-round1/repopilot-baseline__moonshotai__kimi-k2.7-code/django__django-11099/report.json) | complete |

**Full trace** · [2](results/django_11099_kimi_round1/full/django__django-11099/trace.json#L158) · [6](results/django_11099_kimi_round1/full/django__django-11099/trace.json#L335) · [8](results/django_11099_kimi_round1/full/django__django-11099/trace.json#L411) · [9](results/django_11099_kimi_round1/full/django__django-11099/trace.json#L495) · [12](results/django_11099_kimi_round1/full/django__django-11099/trace.json#L616) · [14](results/django_11099_kimi_round1/full/django__django-11099/trace.json#L697)

**Full artifacts** · [Patch](results/django_11099_kimi_round1/full/django__django-11099/patch.diff) · [Submission](results/django_11099_kimi_round1/full/predictions.jsonl) · [Scorer log](results/django_11099_kimi_round1/full/evaluation.log) · [Test output](results/django_11099_kimi_round1/full/logs/run_evaluation/django11099-full-round1/repopilot-full__moonshotai__kimi-k2.7-code/django__django-11099/test_output.txt)

| Full phase | Prompt | Completion | Total | Shell calls | Read lines | Already seen | Last prompt |
|---|---|---|---|---|---|---|---|
| EXPLORE | 14,996 | 274 | 15,270 | 0 | 67 | 0 | 4,357 |
| REPRODUCE | 14,881 | 541 | 15,422 | 1 | 0 | 0 | 5,167 |
| PATCH | 45,460 | 556 | 46,016 | 5 | 0 | 0 | 6,984 |

## Xarray · pydata__xarray-4094

[Issue and task metadata](tasks/xarray_4094.jsonl) · [Original comparison](results/xarray_4094_kimi_round1/comparison.md) · Base `a64cf2d5476e`

| Profile and trace | Calls E / R / P | All calls | Tools | First edit | VERIFY | Tokens | Seconds | RepoPilot | Official | Stop |
|---|---|---|---|---|---|---|---|---|---|---|
| [full](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json) | 43 / 3 / 16 | 62 | 61 | 47 | 53−, 62− | 681,071 | 815.7 | [no](results/xarray_4094_kimi_round1/full/results.json) | [resolved](results/xarray_4094_kimi_round1/full/logs/run_evaluation/xarray4094-full-round1/repopilot-full__moonshotai__kimi-k2.7-code/pydata__xarray-4094/report.json) | stagnation |
| [governance](results/xarray_4094_kimi_round1/governance/pydata__xarray-4094/trace.json) | 28 / 0 / 10 | 38 | 38 | 30 | 38− | 384,244 | 509.0 | [no](results/xarray_4094_kimi_round1/governance/results.json) | [resolved](results/xarray_4094_kimi_round1/governance/logs/run_evaluation/xarray4094-governance-round1/repopilot-governance__moonshotai__kimi-k2.7-code/pydata__xarray-4094/report.json) | verification |
| [baseline](results/xarray_4094_kimi_round1/baseline/pydata__xarray-4094/trace.json) | 20 / 0 / 8 | 28 | 28 | 21 | 28− | 255,780 | 359.6 | [no](results/xarray_4094_kimi_round1/baseline/results.json) | [resolved](results/xarray_4094_kimi_round1/baseline/logs/run_evaluation/xarray4094-baseline-round1/repopilot-baseline__moonshotai__kimi-k2.7-code/pydata__xarray-4094/report.json) | verification |

**Full trace** · [2](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L250) · [4](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L400) · [9](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L600) · [11](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L680) · [16](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L882) · [43](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L2012) · [45](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L2075) · [47](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L2152) · [48](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L2236) · [49](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L2277) · [51](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L2359) · [53](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L2442) · [58](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L2654) · [62](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/trace.json#L2857)

**Full artifacts** · [Patch](results/xarray_4094_kimi_round1/full/pydata__xarray-4094/patch.diff) · [Submission](results/xarray_4094_kimi_round1/full/predictions.jsonl) · [Scorer log](results/xarray_4094_kimi_round1/full/evaluation.log) · [Test output](results/xarray_4094_kimi_round1/full/logs/run_evaluation/xarray4094-full-round1/repopilot-full__moonshotai__kimi-k2.7-code/pydata__xarray-4094/test_output.txt)

| Full phase | Prompt | Completion | Total | Shell calls | Read lines | Already seen | Last prompt |
|---|---|---|---|---|---|---|---|
| EXPLORE | 409,661 | 4,678 | 414,339 | 31 | 777 | 408 | 11,744 |
| REPRODUCE | 36,309 | 252 | 36,561 | 1 | 0 | 0 | 12,323 |
| PATCH | 226,328 | 3,843 | 230,171 | 12 | 18 | 18 | 13,879 |

## Pytest · pytest-dev__pytest-9359

[Issue and task metadata](tasks/pytest_9359.jsonl) · [Original comparison](results/pytest_9359_kimi_round1/comparison.md) · Base `e2ee3144ed6e`

| Profile and trace | Calls E / R / P | All calls | Tools | First edit | VERIFY | Tokens | Seconds | RepoPilot | Official | Stop |
|---|---|---|---|---|---|---|---|---|---|---|
| [full](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json) | 63 / 8 / 3 | 74 | 75 | 73 | — | 1,015,600 | 964.6 | [no](results/pytest_9359_kimi_round1/full/results.json) | [unresolved](results/pytest_9359_kimi_round1/full/logs/run_evaluation/pytest9359-full-round1/repopilot-full__moonshotai__kimi-k2.7-code/pytest-dev__pytest-9359/report.json) | token cap |
| [governance](results/pytest_9359_kimi_round1/governance/pytest-dev__pytest-9359/trace.json) | 59 / 0 / 19 | 78 | 77 | — | — | 1,002,700 | 1020.7 | [no](results/pytest_9359_kimi_round1/governance/results.json) | [empty](results/pytest_9359_kimi_round1/governance/repopilot-governance__moonshotai__kimi-k2.7-code.pytest9359-governance-round1.json) | token cap |
| [context_only](results/pytest_9359_kimi_round1/context_only/pytest-dev__pytest-9359/trace.json) | 63 / 0 / 15 | 78 | 78 | 64 | 78+ | 994,823 | 1021.9 | [yes](results/pytest_9359_kimi_round1/context_only/results.json) | [resolved](results/pytest_9359_kimi_round1/context_only/logs/run_evaluation/pytest9359-context-only-round1/repopilot-context_only__moonshotai__kimi-k2.7-code/pytest-dev__pytest-9359/report.json) | complete |
| [baseline](results/pytest_9359_kimi_round1/baseline/pytest-dev__pytest-9359/trace.json) | 41 / 0 / 9 | 50 | 48 | 43 | — | 1,006,865 | 668.9 | [no](results/pytest_9359_kimi_round1/baseline/results.json) | [unresolved](results/pytest_9359_kimi_round1/baseline/logs/run_evaluation/pytest9359-baseline-round1/repopilot-baseline__moonshotai__kimi-k2.7-code/pytest-dev__pytest-9359/report.json) | token cap |

**Full trace** · [7](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L584) · [17](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L994) · [38](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L1843) · [40](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L1925) · [53](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L2460) · [63](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L2874) · [65](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L2937) · [67](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L3033) · [69](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L3128) · [70](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L3170) · [71](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L3225) · [73](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L3289) · [74](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/trace.json#L3373)

**Full artifacts** · [Patch](results/pytest_9359_kimi_round1/full/pytest-dev__pytest-9359/patch.diff) · [Submission](results/pytest_9359_kimi_round1/full/predictions.jsonl) · [Scorer log](results/pytest_9359_kimi_round1/full/evaluation.log) · [Test output](results/pytest_9359_kimi_round1/full/logs/run_evaluation/pytest9359-full-round1/repopilot-full__moonshotai__kimi-k2.7-code/pytest-dev__pytest-9359/test_output.txt)

| Full phase | Prompt | Completion | Total | Shell calls | Read lines | Already seen | Last prompt |
|---|---|---|---|---|---|---|---|
| EXPLORE | 829,747 | 9,492 | 839,239 | 44 | 1,285 | 197 | 14,460 |
| REPRODUCE | 123,729 | 1,458 | 125,187 | 4 | 0 | 0 | 16,264 |
| PATCH | 50,429 | 745 | 51,174 | 0 | 67 | 67 | 17,825 |

The baseline summary conflicts with the raw [application log](results/pytest_9359_kimi_round1/baseline/logs/run_evaluation/pytest9359-baseline-round1/repopilot-baseline__moonshotai__kimi-k2.7-code/pytest-dev__pytest-9359/run_instance.log) and [test output](results/pytest_9359_kimi_round1/baseline/logs/run_evaluation/pytest9359-baseline-round1/repopilot-baseline__moonshotai__kimi-k2.7-code/pytest-dev__pytest-9359/test_output.txt). See the architecture review for the distinction.

## Matplotlib · matplotlib__matplotlib-23299

[Issue and task metadata](tasks/matplotlib_23299.jsonl) · [Original comparison](results/matplotlib_23299_kimi_round1/comparison.md) · Base `3eadeacc06c9`

| Profile and trace | Calls E / R / P | All calls | Tools | First edit | VERIFY | Tokens | Seconds | RepoPilot | Official | Stop |
|---|---|---|---|---|---|---|---|---|---|---|
| [full](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json) | 26 / 29 / 25 | 80 | 85 | — | — | 986,969 | 1045.1 | [no](results/matplotlib_23299_kimi_round1/full/results.json) | [empty](results/matplotlib_23299_kimi_round1/full/repopilot-full__moonshotai__kimi-k2.7-code.matplotlib23299-full-round1.json) | step cap |
| [governance](results/matplotlib_23299_kimi_round1/governance/matplotlib__matplotlib-23299/trace.json) | 77 / 0 / 3 | 80 | 84 | — | — | 996,658 | 1046.6 | [no](results/matplotlib_23299_kimi_round1/governance/results.json) | [empty](results/matplotlib_23299_kimi_round1/governance/repopilot-governance__moonshotai__kimi-k2.7-code.matplotlib23299-governance-round1.json) | step cap |
| [baseline](results/matplotlib_23299_kimi_round1/baseline/matplotlib__matplotlib-23299/trace.json) | 40 / 0 / 0 | 40 | 46 | — | — | 678,410 | 572.3 | [no](results/matplotlib_23299_kimi_round1/baseline/results.json) | [empty](results/matplotlib_23299_kimi_round1/baseline/repopilot-baseline__moonshotai__kimi-k2.7-code.matplotlib23299-baseline-round1.json) | credit 402 |

**Full trace** · [4](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L496) · [5](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L571) · [7](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L686) · [16](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L1095) · [19](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L1215) · [24](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L1415) · [25](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L1455) · [27](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L1517) · [28](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L1558) · [48](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L2362) · [53](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L2578) · [54](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L2620) · [55](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L2674) · [63](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L2987) · [70](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L3289) · [73](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L3411) · [78](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L3611) · [80](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/trace.json#L3693)

**Full artifacts** · [Patch](results/matplotlib_23299_kimi_round1/full/matplotlib__matplotlib-23299/patch.diff) · [Submission](results/matplotlib_23299_kimi_round1/full/predictions.jsonl) · [Scorer log](results/matplotlib_23299_kimi_round1/full/evaluation.log)

| Full phase | Prompt | Completion | Total | Shell calls | Read lines | Already seen | Last prompt |
|---|---|---|---|---|---|---|---|
| EXPLORE | 275,083 | 1,419 | 276,502 | 10 | 1,090 | 369 | 9,672 |
| REPRODUCE | 337,167 | 3,169 | 340,336 | 12 | 643 | 514 | 12,803 |
| PATCH | 367,167 | 2,964 | 370,131 | 10 | 612 | 612 | 15,535 |

## Reading the evidence

Read lines count distinct numbered lines within each successful `read_file_lines` result, summed across calls. Already seen counts those whose path and line number occurred in an earlier such result in that run, including prior phases. It excludes shell output and search tools. The same line number can contain changed code. Overlap measures exposure, not wasted effort or what the model remembered.

The trace records regular tools separately from transition signals. Shell counts include rejected attempts. A shell invocation can contain several operations. The captured tool output may be clipped. For first-request comparisons, Flask and Django predate request snapshots. The other three tasks contain initial JSON requests, without later full message histories. No trace records the model’s private reasoning.
