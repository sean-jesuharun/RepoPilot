# RepoPilot documentation

Start with the [v2.6 quickstart](../README.md). The guides describe the current checkout. Experiment reports describe the version named in each title.

## Guides and architecture

- [V3 guided investigation and rollback](guides/guided-investigation.md) · [Implementation plan](architecture/v3-investigation-plan.md)

- [Codex CLI authentication, budgets and traces](guides/codex-cli.md)
- [SWE-bench setup, evaluation and archived results](guides/benchmarks.md)
- [How verification is organized](architecture/verification-plan.md)
- [v2.6 regression tests and validation](architecture/verification-validation.md)

## Experiments

- [V3.1 Astra comparison against classic V2](experiments/v3.1-astra.md)
- [V3.1 refinement results](experiments/v3-refinement-pilot.md) and [refinement plan](architecture/v3-investigation-refinement-plan.md)

Read the [V3 guided pilot results](experiments/v3-guided-pilot.md) for the five matched live comparisons.

| Version | Question | Reports |
| --- | --- | --- |
| v1 | Where did the original four profiles spend their budgets? | [Analysis](experiments/v1-profile-analysis.md) · [Evidence from 18 runs](experiments/v1-profile-evidence.md) |
| v2.1 | Could the workflow complete with scripted responses? | [Offline pilot](experiments/v2.1-offline-pilot.md) |
| v2.2 | How did real GPT runs compare with official grades? | [Django pilot](experiments/v2.2-django-pilot.md) · [Campaign](experiments/v2.2-gpt-campaign.md) · [Nine issues explained](experiments/v2.2-nine-issues.md) |
| v2.3 | What changed with contextual review? | [Nine-issue comparison](experiments/v2.3-nine-issues.md) |
| v2.4 | Did additional evidence resolve uncertain outcomes? | [Six follow-ups](experiments/v2.4-contextual-follow-ups.md) |
| v2.5 | How did simplified verification perform? | [Validation](experiments/v2.5-simple-verification.md) · [Fresh cases](experiments/v2.5-fresh-issues.md) |
| v2.6 | How did MiniMax compare with historical Astra? | [18-task campaign](experiments/v2.6-minimax.md) |

Obsolete specifications, implementation drafts and superseded audits are available in Git at `83834da`. For example, `git show 83834da:VERIFICATION_FINDINGS.md` retrieves the original findings referenced by older code comments.
