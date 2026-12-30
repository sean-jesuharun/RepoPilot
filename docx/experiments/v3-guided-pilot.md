# V3 guided investigation pilot

**Decision — retain guided mode as an opt-in pilot.** MiniMax M2.5 solved Django 11099 and reproduced Matplotlib 23299 under V3. The remaining guided runs did not produce a fix. The evidence supports keeping the reproduction shortcut and feedback available. It does not establish a general improvement in issue resolution.

## What changed

V3 provides a fixed-message assertion shortcut, recovery suggestions, recent activity counts, state-specific guidance and a small factual handoff that works without model-written notes. It preserves the existing stagnation policy, permissions, budgets and simple verification. The model still decides when to investigate, test or edit. See the [usage guide](../guides/guided-investigation.md) and [design](../architecture/v3-investigation-plan.md).

## Five matched comparisons

Each cell lists model calls and provider-reported tokens. One call can contain multiple tools. “No patch” means no submission to SWE-bench. It is an unsuccessful attempt, not a test failure.

| Issue and model | Classic V2 | Guided V3 | What changed |
| --- | --- | --- | --- |
| Django 11099 · MiniMax M2.5 | 14 / 39,455 | 12 / 43,359 | No patch → official pass |
| Matplotlib 23299 · MiniMax M2.5 | 7 / 17,083 | 15 / 52,096 | Rejected examples → confirmed bug, no edit |
| pytest 9359 · MiniMax M2.5 | 14 / 59,777 | 14 / 64,288 | No accepted example in either run |
| Matplotlib 23299 · MiniMax M3.1 Flash | 14 / 140,974 | 14 / 112,154 | Both stopped in exploration |
| Matplotlib 23299 · DeepSeek V4.1 Flash 1214 | 14 / 145,671 | 14 / 160,467 | Both stopped in exploration |
| **Total** | **63 / 402,960** | **69 / 432,364** | **0 vs 1 official resolution per five assigned attempts** |

V3 used 7.3% more tokens in aggregate. Agent time across the five attempts rose from 1,380.7 to 1,483.0 seconds, excluding external grading. The gateway credit balance decreased from $4.40933275 to $4.187256715 during the ten runs, about $0.22. This is an account-level observation, not per-model billing.

### What happened on each issue

**Django.** The bug allowed usernames ending in a newline. Classic received seven invalid error declarations. V3 hit a Python syntax error and then submitted several scripts that ended in a print statement. It recovered using the original explicit error declaration on call 7, edited both username validators on call 9 to match the entire string, passed its example on call 11 and finished on call 12. The official grader passed all 3 target and 19 preservation tests. A previous classic run also solved this issue. This pair shows recovery, not proof that only V3 can solve it.

**Matplotlib with MiniMax M2.5.** Classic stopped after seven invalid examples. V3 initially tried to include changing object values in the exception message. On call 5 it used a fixed final assertion with no separate error field. RepoPilot independently reproduced the disappearing figures. The remaining ten calls were five reads, four searches and a symbol lookup. No edit was attempted. This is the clearest example of a workflow improvement that did not become a fix.

**pytest.** Classic attempted one unsuccessful example. Guided made seven attempts. Several scripts only printed diagnostics, others asserted a constant true value and one attempted to create a file in a protected location. The harness never confirmed the target failure. More attempts did not improve the outcome.

**Matplotlib with MiniMax M3.1 Flash.** File reads fell from 20 to 11. Searches remained at seven. The guided model supplied optional annotations on six calls to tools. It did not submit a reproduction. Lower token usage alone is insufficient evidence of progress.

**Matplotlib with DeepSeek.** Reads rose from 22 to 24 with six searches in each run. Unlike its older trace, DeepSeek supplied optional annotations on 22 classic and 24 guided tool calls. Having written notes did not make it test its hypothesis. Neither arm attempted reproduction. It would be premature to identify missing memory as the cause.

### What we can conclude

- V3 independently confirmed two symptoms versus zero in the fresh controls. One reached a verified source change. All other patches were empty. Nine attempts were ungraded. The sample therefore has one win and four ties when empty attempts count as unresolved.
- The workflow can help a model get through reproduction. The investigation guidance did not reliably lead to an edit. The failed attempts stopped before final verification could judge a candidate.
- Guidance was included on all 69 guided model calls. No rendering fallback occurred. Model annotations were absent in all MiniMax M2.5 trials, including the successful Django run.
- The 16-call ceiling is a maximum. V2 admission reserves capacity for later work. Most unfinished runs stopped at 14 calls before qualification or 15 after it. The classic MiniMax Matplotlib run stopped earlier under the existing stagnation policy.

## Method and validation

Ten new live Vercel attempts used the same working source, full profile, simple verification, temperature zero, 16 steps, 250,000 total tokens, 40,000 per step and 1,800 seconds. The model, task, base revision, image and budget matched within each pair. Classic and guided configurations differed only by investigation mode. Order alternated by pair. No model was asked to review another model. All ten runs are distinct from the archived experiments.

The complete non-integration run passed 846 tests. The broad Docker run passed 134 tests. A separate final 19-test Docker run covered guided, Codex CLI and V2 behaviour, overlapping the broad run and adding the guided Codex case. Ruff lint and formatting passed. A separate regrade of a known Django patch exercised the scorer and is excluded from the live results. Replaying the 14 historical MiniMax Matplotlib inputs still rejected the malformed declarations, as required.

The live campaign used three previously studied public issues and one attempt per mode and model on each selected issue. Three of five pairs concern Matplotlib. It cannot estimate a production success rate, isolate individual features or rank providers. Flint and GPT were not live-tested in this pilot. The Codex adapter tests used scripted responses. The short budget can hide later-stage behaviour. No model, configuration or harness changes were made between live arms.

**Next decision.** Keep classic as the default. Before promotion, test held-out issues across repositories and repeat the promising pairs. Review why scripts often end with diagnostics and why models keep reading after reproducing. Retain the existing validation and budget safeguards. The evidence does not justify forcing an edit or relaxing the stagnation stop.

## Local evidence

The original workstation retains `benchmarks/results/runs/v3-pilot-01/` with the exact campaign inputs, pre-run inventory, test XML, offline replay counts, grading fixture and per-attempt outputs. Open `index.md` there for the relative links to traces, diffs and scores. Raw outputs are ignored by Git. This report contains no credentials or model transcripts.
