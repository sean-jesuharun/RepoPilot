"""patch.diff, pr_description.md, and trace summary generation (Module 13).

Everything here is deterministic and built from the trace: no LLM calls. The PR
description reports only what the harness itself observed (verification results,
hook results, governance audit, telemetry), so it can't overstate what was checked.

The HTML summary is a single self-contained file. All text from the run (issue, tool
output, patch) is HTML-escaped, since it comes from the repository and the model.
"""

from __future__ import annotations

import html
import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING, Any

from repopilot.exceptions import SandboxError
from repopilot.models import AgentState, ExecutionTrace, TraceEvent
from repopilot.sandbox.governance import SCRATCHPAD_DIR
from repopilot.telemetry.tracer import (
    EVENT_GOVERNANCE_BLOCK,
    EVENT_HOOK_RESULT,
    EVENT_LLM_CALL,
    EVENT_STATE_TRANSITION,
    EVENT_TOOL_CALL,
    EVENT_TOOL_RESULT,
)

if TYPE_CHECKING:
    from repopilot.tools.filesystem import SandboxLike

# F6: new files are included; scratchpad, bytecode and caches are not. They are kept out
# through .git/info/exclude, not ":(exclude)" pathspecs: git add exits 1 when a pathspec
# names a path the repo's own .gitignore already ignores (F21, flask's .pytest_cache/).
DIFF_IGNORE_PATTERNS = (f"/{SCRATCHPAD_DIR}/", "__pycache__/", "*.pyc", ".pytest_cache/")
ARTIFACT_FILES = {
    "patch_diff": "patch.diff",
    "pr_description": "pr_description.md",
    "trace": "trace.json",
}
_DIFF_HEADER_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")
_HTML_CSS = """
body{font:14px/1.5 system-ui,sans-serif;margin:2rem auto;max-width:1100px;padding:0 1rem;
  color:#1f2328;background:#fff}
h1{font-size:1.4rem;margin:0 0 .25rem} h2{font-size:1.1rem;margin:1.5rem 0 .5rem}
.meta{color:#59636e}
.status{display:inline-block;padding:.1rem .5rem;border-radius:4px;font-weight:600}
.status.ok{background:#dafbe1;color:#116329} .status.bad{background:#ffebe9;color:#a40e26}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:.5rem}
.card{border:1px solid #d1d9e0;border-radius:6px;padding:.5rem .75rem}
.k{color:#59636e;font-size:.8rem} .v{font-size:1.1rem;font-weight:600}
pre{background:#f6f8fa;border:1px solid #d1d9e0;border-radius:6px;padding:.75rem;
  overflow:auto;white-space:pre-wrap}
table{border-collapse:collapse;width:100%}
td{border-bottom:1px solid #eef1f4;padding:.25rem .5rem;vertical-align:top}
td.t{color:#59636e;white-space:nowrap;text-align:right}
tr.ev-state_transition td{font-weight:600}
tr.ev-governance_block td,tr.ev-run_failed td{color:#a40e26}
@media (prefers-color-scheme:dark){
  body{background:#0d1117;color:#e6edf3} .card,pre{border-color:#30363d}
  pre{background:#161b22} td{border-color:#21262d} .meta,.k,td.t{color:#9198a1}
}
"""


# --- Diff parsing ---


def summarize_diff(patch_diff: str) -> list[dict[str, Any]]:
    """Per-file change counts from a unified diff.

    Returns:
        ``[{"path": str, "added": int, "removed": int, "status": "modified" | "added" |
        "deleted" | "renamed"}]`` in diff order.
    """
    files: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in patch_diff.splitlines():
        header = _DIFF_HEADER_RE.match(line)
        if header:
            current = {"path": header.group(2), "added": 0, "removed": 0, "status": "modified"}
            if header.group(1) != header.group(2):
                current["status"] = "renamed"
            files.append(current)
            continue
        if current is None:
            continue
        if line.startswith("new file mode"):
            current["status"] = "added"
        elif line.startswith("deleted file mode"):
            current["status"] = "deleted"
        elif line.startswith("+") and not line.startswith("+++"):
            current["added"] += 1
        elif line.startswith("-") and not line.startswith("---"):
            current["removed"] += 1
    return files


# --- Trace helpers (shared with the CLI) ---


def describe_event(event: TraceEvent) -> str:
    """One-line description of a trace event for timelines."""
    d = event.data
    kind = event.event_type
    if kind == EVENT_STATE_TRANSITION:
        reason = f" ({d.get('reason')})" if d.get("reason") else ""
        return f"{d.get('from_state')} -> {d.get('to_state')}{reason}"
    if kind == EVENT_TOOL_CALL:
        args = d.get("arguments", {})
        main = args.get("command") or args.get("path") or args.get("pattern") or args.get("symbol")
        return f"{d.get('tool_name')}({main or ''})"
    if kind == EVENT_TOOL_RESULT:
        status = (
            "blocked" if d.get("governance_blocked") else ("ok" if d.get("success") else "error")
        )
        detail = d.get("error") or (d.get("output") or "").split("\n", 1)[0]
        return f"{d.get('tool_name')} -> {status}: {str(detail)[:100]}"
    if kind == EVENT_LLM_CALL:
        return f"{event.tokens_prompt} prompt + {event.tokens_completion} completion tokens"
    if kind == EVENT_GOVERNANCE_BLOCK:
        return f"{d.get('tool_name')} on {d.get('target_path')}: {d.get('reason')}"
    if kind == EVENT_HOOK_RESULT:
        return f"{d.get('hook_name')}: {'pass' if d.get('passed') else 'FAIL'}"
    return ", ".join(f"{k}={v}" for k, v in d.items())[:140]


def filter_events(
    trace: ExecutionTrace,
    state: str | None = None,
    tool: str | None = None,
    since: float | None = None,
    until: float | None = None,
) -> list[tuple[float, TraceEvent]]:
    """Events matching all given filters, with their offset in seconds from run start.

    ``tool`` keeps the tool_call / tool_result / governance_block events for that tool.
    """
    if not trace.events:
        return []
    start = trace.events[0].timestamp
    kept = []
    for event in trace.events:
        offset = (event.timestamp - start).total_seconds()
        if state and (event.state is None or event.state.value != state.upper()):
            continue
        if tool and event.data.get("tool_name") != tool:
            continue
        if since is not None and offset < since:
            continue
        if until is not None and offset > until:
            continue
        kept.append((offset, event))
    return kept


def _events(trace: ExecutionTrace, kind: str) -> list[TraceEvent]:
    return [e for e in trace.events if e.event_type == kind]


def run_facts(trace: ExecutionTrace) -> dict[str, Any]:
    """Facts the reports need, gathered from the trace events."""
    all_verifications = _events(trace, "verification")
    verifications = [e for e in all_verifications if e.data.get("context") != "after_revert"]
    after_revert = [e for e in all_verifications if e.data.get("context") == "after_revert"]
    selected = after_revert or verifications
    if trace.schema_version == 2:
        selected = [
            event
            for event in selected
            if trace.candidate_hash and event.data.get("candidate") == trace.candidate_hash
        ]
        # Only checks after the latest case qualification can attest to this export.
        cases = _events(trace, "example")
        if cases:
            latest = cases[-1].data
            selected = [
                e
                for e in selected
                if latest.get("confirmed")
                and e.data.get("case") == latest.get("id")
                and e.data.get("plan") == latest.get("plan")
            ]
    last_verification = (selected or [None])[-1]
    # Latest lint result per file; lint passes only if every file's latest result passed.
    latest_lint: dict[str, bool] = {}
    for hook in _events(trace, EVENT_HOOK_RESULT):
        if trace.schema_version == 2:
            continue
        if hook.data.get("hook_name") == "lint_check":
            latest_lint[hook.data.get("file_path", "")] = bool(hook.data.get("passed"))
    if trace.schema_version == 2 and last_verification:
        latest_lint = last_verification.data.get("lint", {})
    audits = _events(trace, "governance_audit")
    failures = _events(trace, "run_failed")
    env = _events(trace, "environment")
    return {
        "steps": len(_events(trace, EVENT_LLM_CALL)),
        "retries": (
            sum(
                e.data.get("from_state") == "VERIFY" and e.data.get("to_state") == "PATCH"
                for e in _events(trace, EVENT_STATE_TRANSITION)
            )
            if trace.review_usage is not None
            else sum(1 for e in verifications if not e.data.get("passed"))
        ),
        "verification": last_verification.data if last_verification else None,
        "lint": all(latest_lint.values()) if latest_lint else None,
        "governance_blocks": len(_events(trace, EVENT_GOVERNANCE_BLOCK)),
        "tampered": audits[-1].data.get("tampered", []) if audits else [],
        "tamper_enforced": audits[-1].data.get("enforced") if audits else None,
        "failure_reason": failures[-1].data.get("reason") if failures else "",
        "test_command": env[0].data.get("test_command") if env else "",
    }


def _verdict(value: str | None) -> str:
    return {"passed": "pass", "failed": "FAIL", "timed_out": "TIMED OUT", "not_run": "not run"}.get(
        value or "not_run", value or "not run"
    )


class ReportGenerator:
    """Generates final deliverables from an execution trace."""

    # --- Patch ---

    async def generate_patch_diff(
        self, sandbox: SandboxLike, container_id: str, base_sha: str
    ) -> str:
        """Unified diff of the workspace against ``base_sha``.

        Stages everything first (``git add -A``), so files the agent created are part of
        the patch (F6). The scratchpad, bytecode and pytest cache are excluded.

        Raises:
            SandboxError: git failed, or scratchpad files ended up in the diff.
        """
        patterns = " ".join(shlex.quote(p) for p in DIFF_IGNORE_PATTERNS)
        code, out, err = await sandbox.exec_as_root(
            container_id,
            'ex="$(git rev-parse --git-path info/exclude)" && mkdir -p "$(dirname "$ex")"'
            f" && printf '%s\\n' {patterns} >> \"$ex\""
            f" && git add -A && git diff --cached {shlex.quote(base_sha)}",
        )
        if code != 0:
            raise SandboxError(f"Generating the patch failed: {err.strip()}")
        if any(f["path"].startswith(f"{SCRATCHPAD_DIR}/") for f in summarize_diff(out)):
            raise SandboxError("Scratchpad files leaked into the patch")
        return out

    # --- PR description ---

    def generate_pr_description(
        self, trace: ExecutionTrace, issue_text: str, patch_diff: str
    ) -> str:
        """A structured PR description in Markdown.

        Sections: Summary, Issue, Changes Made, Verification, Governance, Agent Telemetry.
        """
        facts = run_facts(trace)
        files = summarize_diff(patch_diff)
        verification = facts["verification"] or {}

        if not files:
            summary = "RepoPilot made no changes to the repository."
        else:
            added = sum(f["added"] for f in files)
            removed = sum(f["removed"] for f in files)
            names = ", ".join(f"`{f['path']}`" for f in files)
            summary = (
                f"RepoPilot changed {len(files)} file{'s' if len(files) != 1 else ''} "
                f"({names}; +{added}/-{removed} lines) to resolve the issue below."
            )
        if trace.final_state is AgentState.COMPLETE and trace.resolved:
            summary += (
                " The harness verified the change: the reproduction script passes and the test "
                "suite has no new failures."
                if verification.get("reproduction") == "passed"
                else " The harness verified the change: the test suite has no new failures."
            )
        else:
            reason = facts["failure_reason"] or "verification did not pass"
            summary += (
                f" **The run did not complete ({trace.final_state.value}: {reason}). "
                "Review carefully before merging.**"
            )

        changes = (
            "\n".join(
                f"- `{f['path']}` ({f['status']}, +{f['added']}/-{f['removed']})" for f in files
            )
            or "- No files changed."
        )

        lint = facts["lint"]
        new_failures = verification.get("new_failures") or []
        ignored = verification.get("ignored_failures") or []
        verification_lines = [
            f"- Reproduction script: {_verdict(verification.get('reproduction'))}",
            f"- Test suite: {_verdict(verification.get('tests'))}"
            + (f" (`{facts['test_command']}`)" if facts["test_command"] else ""),
            "- Lint (new issues only): "
            + ("not run" if lint is None else ("pass" if lint else "FAIL")),
        ]
        if (
            trace.manifest.get("policy_revision") == "v2.5"
            or trace.manifest.get("verification_mode") == "simple"
        ):
            revision = trace.manifest.get("policy_revision", "unknown")
            verification_lines.append(
                f"- Simple local verification ({revision}). Official grading is separate."
            )
            comparison = verification.get("comparison", {})
            new_failures = comparison.get("new_failures", [])
            for field, label in (
                ("existing_failures", "Warning — matching baseline failures"),
                ("required_failed", "Required tests failed"),
                ("missing", "Required tests missing"),
            ):
                names = comparison.get(field, [])
                if names:
                    verification_lines.append(f"- {label} — " + ", ".join(f"`{n}`" for n in names))
        if trace.review_usage is not None:
            stats = trace.review_usage
            exports = _events(trace, "review_export")
            execution = exports[-1].data.get("execution") if exports else None
            decisions = [
                e.data
                for e in _events(trace, "verification_decision")
                if execution
                and e.data.get("execution") == execution
                and e.data.get("candidate") == trace.candidate_hash
            ]
            decision = decisions[-1].get("decision", {}) if decisions else {}
            reason = decision.get("reason", "unavailable")
            if decision.get("action") == "review_required":
                from repopilot.verification.contextual.policy import QUESTIONS

                verification_lines.append(
                    "- Maintainer review required. "
                    + QUESTIONS.get(reason, "Inspect all unresolved findings together.")
                )
            if decisions:
                original = decisions[-1].get("original", "unknown")
                verification_lines.append(
                    f"- Original local verdict {original}, effective verdict {trace.check_verdict}"
                )
                for event in _events(trace, "verification_findings"):
                    if event.data.get("execution") != execution:
                        continue
                    for item in event.data.get("findings", [])[:12]:
                        label = item["reason"].replace("_", " ")
                        disposition = (
                            "confirmed" if item["id"] in decision.get("proven", []) else "open"
                        )
                        verification_lines.append(
                            f"- {item['id']} ({item['origin']}) {label}, {disposition}"
                        )
            verification_lines.extend(
                [
                    f"- Verification policy {trace.manifest['policy_revision']}, decision {reason}",
                    f"- Solver calls {stats['solver_calls']}, reviewer calls {stats['calls']}, "
                    f"review tokens {stats['tokens']}"
                    + (" (estimated)" if stats["estimated"] else ""),
                ]
            )
        if trace.schema_version == 2:
            verification_lines.extend(
                [
                    f"- Clean check verdict: {trace.check_verdict}",
                    f"- Candidate SHA-256: {trace.candidate_hash or 'none'}",
                    f"- Completion reason: {trace.stop_reason}",
                ]
            )
        if new_failures:
            verification_lines.append(
                "- New test failures: " + ", ".join(f"`{f}`" for f in new_failures)
            )
        if ignored:
            verification_lines.append(
                "- Already failing before the change (ignored): "
                + ", ".join(f"`{f}`" for f in ignored)
            )

        tampered = facts["tampered"]
        if tampered:
            action = "reverted" if facts["tamper_enforced"] else "left in place (governance off)"
            governance = (
                f"- Protected test/config files changed by the agent ({action}): "
                + ", ".join(f"`{p}`" for p in tampered)
            )
        else:
            governance = "- No protected test, config or CI files were changed."
        governance += f"\n- Governance blocks during the run: {facts['governance_blocks']}"

        telemetry = "\n".join(
            [
                f"- Run ID: `{trace.run_id}`",
                f"- Model: `{trace.model}` (profile: {trace.harness_config})",
                f"- Final state: {trace.final_state.value}",
                f"- Total steps: {facts['steps']}",
                f"- Total tokens: {trace.total_tokens:,}",
                f"- Retries: {facts['retries']}",
                f"- Duration: {trace.total_duration_ms / 1000:.1f} seconds",
            ]
        )
        quoted_issue = "\n".join(
            f"> {line}" if line else ">" for line in issue_text.strip().splitlines()
        )
        return (
            f"## Summary\n{summary}\n\n"
            f"## Issue\n{quoted_issue}\n\n"
            f"## Changes Made\n{changes}\n\n"
            f"## Verification\n" + "\n".join(verification_lines) + "\n\n"
            f"## Governance\n{governance}\n\n"
            f"## Agent Telemetry\n{telemetry}\n"
        )

    # --- Trace summary ---

    def generate_trace_summary(self, trace: ExecutionTrace, format: str = "text") -> str:
        """A human-readable trace summary: ``text`` (terminal), ``html``, or ``json`` (raw)."""
        if format == "json":
            return trace.model_dump_json(indent=2)
        if format == "text":
            return self._text_summary(trace)
        if format == "html":
            return self.render_html(trace, [(o, e) for o, e in filter_events(trace)])
        raise ValueError(f"Unknown format '{format}'. Use text, html or json.")

    def _text_summary(self, trace: ExecutionTrace) -> str:
        facts = run_facts(trace)
        lines = [
            f"Run {trace.run_id} | {trace.harness_config} | {trace.model}",
            f"Final state: {trace.final_state.value} | "
            f"resolved: {'yes' if trace.resolved else 'no'}"
            + (f" | reason: {facts['failure_reason']}" if facts["failure_reason"] else ""),
            f"Steps: {facts['steps']} | retries: {facts['retries']} | tokens: "
            f"{trace.total_tokens:,} | duration: {trace.total_duration_ms / 1000:.1f}s",
            "",
            "Timeline:",
        ]
        for offset, event in filter_events(trace):
            if event.event_type in (
                EVENT_STATE_TRANSITION,
                EVENT_GOVERNANCE_BLOCK,
                "verification",
                "verification_decision",
                "run_failed",
            ):
                state = event.state.value if event.state else "-"
                lines.append(
                    f"  +{offset:7.2f}s  {state:9}  {event.event_type}: {describe_event(event)}"
                )
        return "\n".join(lines)

    def render_html(self, trace: ExecutionTrace, rows: list[tuple[float, TraceEvent]]) -> str:
        """A self-contained HTML report of the run and the given timeline rows."""
        facts = run_facts(trace)
        e = html.escape
        files = summarize_diff(trace.patch_diff)
        status_class = (
            "ok" if trace.final_state is AgentState.COMPLETE and trace.resolved else "bad"
        )
        cards = [
            ("Final state", trace.final_state.value),
            ("Resolved", "yes" if trace.resolved else "no"),
            ("Steps", str(facts["steps"])),
            ("Retries", str(facts["retries"])),
            ("Tokens", f"{trace.total_tokens:,}"),
            ("Duration", f"{trace.total_duration_ms / 1000:.1f}s"),
            ("Governance blocks", str(facts["governance_blocks"])),
            ("Files changed", str(len(files))),
        ]
        card_html = "".join(
            f'<div class="card"><div class="k">{e(k)}</div><div class="v">{e(v)}</div></div>'
            for k, v in cards
        )
        row_html = "".join(
            f'<tr class="ev-{e(ev.event_type)}"><td class="t">+{offset:.2f}s</td>'
            f"<td>{e(ev.state.value if ev.state else '-')}</td><td>{e(ev.event_type)}</td>"
            f"<td>{e(describe_event(ev))}</td></tr>"
            for offset, ev in rows
        )
        reason = (
            f'<p class="reason">Reason: {e(facts["failure_reason"])}</p>'
            if facts["failure_reason"]
            else ""
        )
        patch = e(trace.patch_diff) if trace.patch_diff else "(no changes)"
        status = f'<span class="status {status_class}">{e(trace.final_state.value)}</span>'
        meta = (
            f"{e(trace.model)} &middot; profile {e(trace.harness_config)} &middot; "
            f"base {e(trace.base_sha[:12])}"
        )
        page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RepoPilot run {e(trace.run_id)}</title>
<style>{_HTML_CSS}</style></head><body>
<h1>RepoPilot run {e(trace.run_id)} {status}</h1>
<p class="meta">{meta}</p>
{reason}
<div class="cards">{card_html}</div>
<h2>Issue</h2><pre>{e(trace.issue)}</pre>
<h2>Patch</h2><pre>{patch}</pre>
<h2>Timeline ({len(rows)} of {len(trace.events)} events)</h2>
<table>{row_html}</table>
</body></html>
"""
        # Pure ASCII: non-ASCII text (issue, patch, output) becomes &#NNN; references, so
        # the page stays correct however it is saved. Shell redirection on Windows writes
        # stdout in the console code page (cp1252), which turned "·" into "�".
        return page.encode("ascii", "xmlcharrefreplace").decode("ascii")

    # --- Saving ---

    def save_artifacts(
        self,
        output_dir: Path,
        patch_diff: str,
        pr_description: str,
        trace: ExecutionTrace,
    ) -> dict[str, Path]:
        """Write patch.diff, pr_description.md and trace.json to ``output_dir``.

        Returns:
            ``{"patch_diff": path, "pr_description": path, "trace": path}``.
        """
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        paths = {name: output_dir / filename for name, filename in ARTIFACT_FILES.items()}
        if trace.schema_version == 2:
            from repopilot.telemetry.storage import atomic, check_patch, digest, safe

            check_patch(patch_diff)

            if patch_diff != trace.patch_diff or (
                patch_diff and trace.candidate_hash != digest(patch_diff)
            ):
                raise ValueError("Export does not match frozen candidate")
            atomic(paths["patch_diff"], patch_diff)
            if paths["patch_diff"].read_bytes() != patch_diff.encode():
                raise ValueError("Persisted patch differs from checkpoint")
            atomic(paths["pr_description"], safe(pr_description))
            clean = ExecutionTrace.model_validate(safe(trace.model_dump()))
            atomic(paths["trace"], clean.model_dump_json(indent=2))
            (output_dir / "checkpoint.diff").unlink(missing_ok=True)
            (output_dir / "partial.jsonl").unlink(missing_ok=True)
            return paths
        paths["patch_diff"].write_text(patch_diff, encoding="utf-8", newline="\n")
        paths["pr_description"].write_text(pr_description, encoding="utf-8", newline="\n")
        paths["trace"].write_text(trace.model_dump_json(indent=2), encoding="utf-8", newline="\n")
        return paths
