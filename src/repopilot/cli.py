"""RepoPilot command-line interface (Module 12).

Commands:

- ``repopilot solve``: run the agent on one issue and save ``patch.diff``,
  ``pr_description.md`` and ``trace.json``.
- ``repopilot inspect-trace``: show a saved trace as a timeline, filtered by state,
  tool or time range (plan S7), as text, JSON or a self-contained HTML report.
- ``repopilot benchmark``: run one ablation profile over SWE-bench tasks, optionally
  scored by the official SWE-bench harness (``--evaluate``).

Configuration precedence: CLI options > ``--config`` file > built-in defaults. The API
key comes from ``REPOPILOT_API_KEY`` or, if that's unset, a ``.env`` file in the current
folder. The key is never written into the config, the trace or any output.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

import click
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from repopilot import __version__
from repopilot.benchmark import AblationRunner, render_comparison
from repopilot.llm.client import API_KEY_ENV_VAR, api_key_env_var
from repopilot.llm.codex import ENDPOINT, PROVIDER
from repopilot.models import AgentState, ExecutionTrace, HarnessConfig, TraceEvent
from repopilot.orchestrator.agent_loop import AgentLoop
from repopilot.profiles import PROFILE_NAMES, get_profile
from repopilot.telemetry.reporter import (
    ReportGenerator,
    describe_event,
    filter_events,
    summarize_diff,
)
from repopilot.telemetry.tracer import (
    EVENT_GOVERNANCE_BLOCK,
    EVENT_HOOK_RESULT,
    EVENT_STATE_TRANSITION,
    EVENT_TOOL_CALL,
)

PROVIDER_BASE_URLS = {
    "openrouter": "https://openrouter.ai/api/v1",
    "together": "https://api.together.ai/v1",
    "ollama": "http://localhost:11434/v1",
    "vercel": "https://ai-gateway.vercel.sh/v1",
    PROVIDER: ENDPOINT,
}
PROVIDERS_WITHOUT_KEY = frozenset({"ollama", PROVIDER})
DEFAULT_OUTPUT_ROOT = Path("repopilot_runs")


def _console() -> Console:
    """A console that doesn't squeeze tables when output isn't a terminal."""
    return Console(width=None if sys.stdout.isatty() else 140, highlight=False, markup=False)


# --- Helpers (unit-tested) ---


def load_dotenv_key(path: Path = Path(".env"), var: str = API_KEY_ENV_VAR) -> bool:
    """Put the key variable ``var`` from a ``.env`` file into the environment.

    Only that one variable is read, and an existing environment value wins.

    Returns:
        True if the key is available in the environment afterwards.
    """
    if os.environ.get(var):
        return True
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            name, _, value = line.strip().partition("=")
            if name.strip() == var and value.strip():
                os.environ[var] = value.strip().strip("'\"")
                return True
    return False


def has_api_key(config: HarnessConfig) -> bool:
    """Whether the provider's key is set (loading it from ``.env`` if needed)."""
    if config.model.provider == PROVIDER:
        return False
    var = api_key_env_var(config.model.provider)
    return load_dotenv_key(var=var) or bool(config.model.api_key)


def require_api_key(config: HarnessConfig) -> None:
    """Fail cleanly when the provider needs a key and none is set."""
    provider = config.model.provider
    if provider in PROVIDERS_WITHOUT_KEY or has_api_key(config):
        return
    raise click.ClickException(
        f"No API key for provider '{provider}'. Set {api_key_env_var(provider)} or add it to "
        f"a .env file in the current folder."
    )


def read_issue(value: str) -> str:
    """Issue text from ``-`` (stdin), a file path, or the literal text given."""
    if value == "-":
        text = sys.stdin.read()
    elif Path(value).is_file():
        text = Path(value).read_text(encoding="utf-8")
    else:
        text = value
    if not text.strip():
        raise click.BadParameter("the issue text is empty", param_hint="--issue")
    return text


def build_config(
    config_path: Path | None = None,
    model: str | None = None,
    provider: str | None = None,
    profile: str | None = None,
    profiles_file: Path | None = None,
) -> tuple[HarnessConfig, str]:
    """Merge CLI options over a config file over defaults.

    Returns:
        (config, profile name recorded in the trace). Without ``--profile`` the
        config's own feature flags are kept and the name is "custom" (config file) or
        "full" (defaults).
    """
    try:
        config = HarnessConfig.from_yaml(config_path) if config_path else HarnessConfig()
    except (ValidationError, OSError) as err:
        raise click.BadParameter(str(err), param_hint="--config") from err
    try:
        config.validate_revision(profile or "custom")
    except ValueError as err:
        raise click.ClickException(str(err)) from err
    profile_name = "custom" if config_path else "full"
    updates: dict[str, Any] = {}
    if profile:
        try:
            flags = get_profile(profile, profiles_file).to_feature_flags()
        except KeyError as err:
            raise click.BadParameter(str(err.args[0]), param_hint="--profile") from err
        updates["features"] = flags
        profile_name = profile
    model_updates: dict[str, Any] = {}
    if model:
        model_updates["model_name"] = model
    if provider:
        model_updates["provider"] = provider
        model_updates["base_url"] = PROVIDER_BASE_URLS[provider]
    if (provider or config.model.provider).lower() == PROVIDER:
        if config.model.api_key:
            raise click.ClickException("Remove model.api_key for ChatGPT subscription inference.")
        model_updates.update(provider=PROVIDER, base_url=ENDPOINT)
        if not model and "model_name" not in config.model.model_fields_set:
            model_updates["model_name"] = "gpt-6.3-astra"
        if not model_updates.get("model_name", config.model.model_name).startswith("gpt-"):
            raise click.ClickException("Select a GPT model for codex_cli with --model.")
    if model_updates:
        updates["model"] = config.model.model_copy(update=model_updates)
    if updates:
        config = config.model_copy(update=updates)
    try:
        config.validate_revision(profile_name)
    except ValueError as err:
        raise click.ClickException(str(err)) from err
    return config, profile_name


def load_trace(path: Path) -> ExecutionTrace:
    """Read and validate a trace file, raising a clean ClickException on problems."""
    if not path.is_file():
        raise click.ClickException(f"Trace file not found: {path}")
    try:
        if path.name == "partial.jsonl":
            from repopilot.telemetry.storage import load_partial

            return load_partial(path)
        return ExecutionTrace.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, ValueError) as err:
        first = str(err).splitlines()[0]
        raise click.ClickException(f"Not a valid RepoPilot trace: {path} ({first})") from err


# --- CLI ---


@click.group()
@click.version_option(version=__version__, prog_name="repopilot")
def main() -> None:
    """RepoPilot: an agent harness for autonomous software maintenance."""


@main.command()
@click.option(
    "--repo",
    required=True,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Repository to fix (a git repo, or any folder).",
)
@click.option("--issue", required=True, help="Issue text, a file containing it, or '-' for stdin.")
@click.option("--base-sha", help="Commit to start from. Default: the repo's HEAD.")
@click.option("--model", help="Model name, e.g. qwen/qwen3-coder.")
@click.option("--provider", type=click.Choice(sorted(PROVIDER_BASE_URLS)), help="LLM provider.")
@click.option(
    "--profile", type=click.Choice(PROFILE_NAMES), help="Harness profile (default: full)."
)
@click.option(
    "--config",
    "config_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Harness config YAML (see configs/default_harness.yaml).",
)
@click.option(
    "--output-dir",
    type=click.Path(file_okay=False, path_type=Path),
    help="Where to save the artifacts. Default: repopilot_runs/<run_id>.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Set up the sandbox (environment, locks, repo map, baseline tests) and report, "
    "without calling the LLM or writing any files.",
)
@click.option("--verbose", "-v", is_flag=True, help="Print events live while the agent works.")
@click.option("--keep-container", is_flag=True, help="Leave the sandbox running (debugging).")
def solve(
    repo: Path,
    issue: str,
    base_sha: str | None,
    model: str | None,
    provider: str | None,
    profile: str | None,
    config_path: Path | None,
    output_dir: Path | None,
    dry_run: bool,
    verbose: bool,
    keep_container: bool,
) -> None:
    """Resolve an issue in a repository and save the patch and trace."""
    console = _console()
    issue_text = read_issue(issue)
    config, profile_name = build_config(config_path, model, provider, profile)
    has_key = has_api_key(config)
    if not dry_run:
        require_api_key(config)
    loop = AgentLoop(
        config,
        repo,
        issue_text,
        base_sha,
        profile_name=profile_name,
        keep_container=keep_container,
    )
    if config.v2 and not dry_run:
        from repopilot.telemetry.storage import manifest

        output_dir = (output_dir or DEFAULT_OUTPUT_ROOT) / "v2" / loop.run_id
        loop.tracer.configure_v2(manifest(config, profile_name), output_dir)
    if verbose:
        loop.tracer.add_listener(lambda e: _print_live(console, e))

    if dry_run:
        asyncio.run(_dry_run(loop, console, has_key))
        return

    trace = asyncio.run(loop.run())
    out_dir = output_dir or DEFAULT_OUTPUT_ROOT / trace.run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    reporter = ReportGenerator()
    pr_description = reporter.generate_pr_description(
        trace, trace.issue if config.v2 else issue_text, trace.patch_diff
    )
    artifacts = reporter.save_artifacts(out_dir, trace.patch_diff, pr_description, trace)
    _print_summary(console, loop, trace, artifacts)
    if not (trace.final_state is AgentState.COMPLETE and trace.resolved):
        sys.exit(1)


async def _dry_run(loop: AgentLoop, console: Console, has_key: bool) -> None:
    """Run only INIT, report what was found, and clean up."""
    try:
        await loop._run_init_stage()
        events = loop.tracer.finalize(loop.fsm.current_state).events
        console.print("Dry run: setup only, no LLM calls, no files written", style="bold")
        table = _key_value_table()
        table.add_row("Base commit", loop.outcome.base_sha)
        table.add_row("Test command", loop.outcome.test_command)
        table.add_row("Lint command", loop.outcome.lint_command)
        for event in events:
            if event.event_type == "runtime_probe":
                table.add_row("Runtime probe", str(event.data))
            if event.event_type == "base_check":
                table.add_row("Baseline classification", event.data["status"])
            if event.event_type == "governance_locks":
                table.add_row("Protected paths", str(event.data["protected_paths"]))
            if event.event_type == "repo_map":
                table.add_row(
                    "Repo map", f"{event.data['files']} files, {event.data['chars']} chars"
                )
        if getattr(loop, "plan", None):
            table.add_row("Python", loop.plan.python)
            table.add_row("Runtime source", loop.plan.source)
        if loop.baseline is not None:
            failures = sorted(loop.baseline.failing)
            failing = ", ".join(failures[:5]) or "none"
            if len(failures) > 5:
                failing += f" and {len(failures) - 5} more"
            table.add_row(
                "Baseline tests",
                f"exit {loop.baseline.exit_code}, already failing: {failing}"
                + (" (timed out)" if loop.baseline.timed_out else ""),
            )
        table.add_row("Model", f"{loop.config.model.provider}: {loop.config.model.model_name}")
        if loop.config.model.provider == PROVIDER:
            table.add_row("Authentication", "Codex ChatGPT login (not contacted in dry run)")
        else:
            table.add_row("API key", "found" if has_key else "MISSING")
        console.print(table)
    except Exception as exc:
        if not getattr(loop.config, "v2", False):
            raise
        from repopilot.telemetry.storage import safe

        for event in loop.tracer.finalize(loop.fsm.current_state).events:
            if event.event_type == "runtime_probe":
                console.print("Runtime probe", event.data, markup=False)
        raise click.ClickException(safe(str(exc))) from exc
    finally:
        await loop._cleanup()


def _key_value_table(title: str | None = None) -> Table:
    """Two-column table whose values wrap instead of being cut (long paths)."""
    table = Table(title=title, show_header=False)
    table.add_column("Key", no_wrap=True)
    table.add_column("Value", overflow="fold")
    return table


def _print_live(console: Console, event: TraceEvent) -> None:
    if event.event_type in (
        EVENT_STATE_TRANSITION,
        EVENT_TOOL_CALL,
        EVENT_GOVERNANCE_BLOCK,
        EVENT_HOOK_RESULT,
        "verification",
        "run_failed",
    ):
        state = event.state.value if event.state else "-"
        console.print(f"[{state:9}] {event.event_type}: {describe_event(event)}")


def _print_summary(
    console: Console, loop: AgentLoop, trace: ExecutionTrace, artifacts: dict[str, Path]
) -> None:
    changed = [f["path"] for f in summarize_diff(trace.patch_diff)]
    table = _key_value_table(title=f"RepoPilot run {trace.run_id}")
    table.add_row("Final state", trace.final_state.value)
    table.add_row("Resolved", "yes" if trace.resolved else "no")
    if loop.outcome.failure_reason:
        table.add_row("Reason", loop.outcome.failure_reason)
    table.add_row("Steps / retries", f"{loop.outcome.steps_used} / {loop.outcome.retries_used}")
    table.add_row("Tokens", f"{trace.total_tokens:,}")
    table.add_row("Duration", f"{trace.total_duration_ms / 1000:.1f}s")
    table.add_row("Files changed", ", ".join(changed) or "none")
    if loop.outcome.tampered_files:
        table.add_row("Protected files touched", ", ".join(loop.outcome.tampered_files))
    table.add_row("Artifacts", "\n".join(str(path) for path in artifacts.values()))
    console.print(table)


@main.command()
@click.option(
    "--tasks",
    required=True,
    type=click.Path(exists=True, path_type=Path),
    help="SWE-bench tasks: a .json/.jsonl file or a folder of them.",
)
@click.option("--profile", required=True, type=click.Choice(PROFILE_NAMES))
@click.option("--model", help="Model name (default: the config's).")
@click.option("--provider", type=click.Choice(sorted(PROVIDER_BASE_URLS)), help="LLM provider.")
@click.option(
    "--output-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("benchmarks/results"),
    show_default=True,
)
@click.option("--max-workers", type=int, default=1, show_default=True)
@click.option(
    "--instance-ids", help="Comma-separated instance IDs to run (default: all in --tasks)."
)
@click.option("--limit", type=int, help="Run only the first N tasks.")
@click.option(
    "--config",
    "config_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Harness config YAML (budgets, provider).",
)
@click.option(
    "--evaluate/--no-evaluate",
    default=False,
    show_default=True,
    help="Score the patches with the official SWE-bench harness.",
)
@click.option(
    "--scorer",
    type=click.Choice(["docker", "local"]),
    default="docker",
    show_default=True,
    help="Run the harness in its Docker image (docker/Dockerfile.scorer) or with this Python.",
)
@click.option("--run-id", help="Evaluation run ID (default: repopilot-<profile>-<time>).")
@click.option("--dry-run", is_flag=True, help="Preflight task images without inference or grading.")
@click.option("--dataset-name", default="SWE-bench/SWE-bench_Lite", show_default=True)
def benchmark(
    tasks: Path,
    profile: str,
    model: str | None,
    provider: str | None,
    output_dir: Path,
    max_workers: int,
    instance_ids: str | None,
    limit: int | None,
    config_path: Path | None,
    evaluate: bool,
    scorer: str,
    run_id: str | None,
    dataset_name: str,
    dry_run: bool = False,
) -> None:
    """Run one ablation profile over SWE-bench tasks and report the results."""
    console = _console()
    config, _ = build_config(config_path, model, provider, profile)
    if not dry_run:
        require_api_key(config)
    ids = [i.strip() for i in instance_ids.split(",") if i.strip()] if instance_ids else None
    try:
        runner = AblationRunner(
            tasks,
            profile,
            model or config.model.model_name,
            output_dir,
            base_config=config,
            max_workers=max_workers,
            instance_ids=ids,
            limit=limit,
            dataset_name=dataset_name,
        )
    except ValueError as err:
        raise click.ClickException(str(err)) from err
    console.print(f"Running {len(runner.tasks)} task(s) with profile '{profile}'...")
    if dry_run:
        from repopilot.benchmark import parse_eval_script, task_config

        for task in runner.tasks:
            cfg = task_config(config, task, profile, model)
            loop = AgentLoop(
                cfg,
                None,
                task.problem_statement,
                task.base_commit,
                profile_name=profile,
                setup_commands=parse_eval_script(task.eval_script).root_setup,
            )
            console.print(task.instance_id)
            asyncio.run(_dry_run(loop, console, False))
        return
    results = asyncio.run(runner.run_all())
    if config.model.provider == PROVIDER and results.interrupted_count:
        paths = runner.save_report(results)
        failure = next(item.error for item in results.results if item.interrupted)
        raise click.ClickException(f"Codex interrupted. {failure}. Results: {paths['results']}")
    if evaluate:
        rid = run_id or f"repopilot-{profile}-{time.strftime('%Y%m%d-%H%M%S')}"
        try:
            results = runner.evaluate(results, rid, scorer=scorer)
        except (RuntimeError, ValueError, OSError) as err:
            if config.v2:
                for task_result in results.results:
                    if task_result.submitted:
                        task_result.scoring_status = (
                            "integrity_failure"
                            if isinstance(err, ValueError)
                            else "evaluator_error"
                        )
            runner.save_report(results)
            raise click.ClickException(str(err)) from err
    paths = runner.save_report(results)
    console.print(render_comparison([results]))
    console.print(f"Results: {paths['results']}\nSummary: {paths['summary']}")
    if not evaluate and config.v2:
        console.print(f"Ungraded predictions saved to {runner.predictions_path}.")
    elif not evaluate:
        console.print(
            "Not scored by SWE-bench yet: rerun with --evaluate to run the official harness."
        )


@main.command("inspect-trace")
@click.argument("trace_file", type=click.Path(path_type=Path))
@click.option(
    "--filter-state",
    type=click.Choice([s.value for s in AgentState], case_sensitive=False),
    help="Only events in this FSM state.",
)
@click.option("--filter-tool", help="Only events for this tool (calls, results, blocks).")
@click.option("--since", type=float, help="Only events at or after this many seconds.")
@click.option("--until", type=float, help="Only events at or before this many seconds.")
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["text", "json", "html"]),
    default="text",
    show_default=True,
)
@click.option(
    "--output",
    "-o",
    "output_file",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write json/html to this file (UTF-8) instead of printing it.",
)
def inspect_trace(
    trace_file: Path,
    filter_state: str | None,
    filter_tool: str | None,
    since: float | None,
    until: float | None,
    fmt: str,
    output_file: Path | None,
) -> None:
    """Show a saved trace.json as a timeline."""
    trace = load_trace(trace_file)
    kept = filter_events(trace, filter_state, filter_tool, since, until)
    if fmt in ("html", "json"):
        if fmt == "html":
            text = ReportGenerator().render_html(trace, kept)
        else:
            text = trace.model_copy(update={"events": [e for _, e in kept]}).model_dump_json(
                indent=2
            )
        if output_file is not None:
            output_file.parent.mkdir(parents=True, exist_ok=True)
            output_file.write_text(text, encoding="utf-8")
            click.echo(f"Wrote {output_file}")
        else:
            click.echo(text)
        return
    console = _console()
    console.print(
        f"Run {trace.run_id} | {trace.harness_config} | {trace.model} | final: "
        f"{trace.final_state.value} | resolved: {'yes' if trace.resolved else 'no'} | "
        f"tokens: {trace.total_tokens:,}"
    )
    if trace.manifest.get("incomplete"):
        console.print(
            "Incomplete attempt. Last checkpoint digest",
            trace.manifest.get("checkpoint_sha256") or "unknown",
        )
    if trace.initial_llm_request_sha256:
        console.print(
            "Initial LLM request SHA-256: "
            f"{trace.initial_llm_request_sha256} "
            "(full request body: initial_llm_request in trace JSON; auth excluded)"
        )
        console.print(f"Initial messages SHA-256: {trace.initial_messages_sha256}")
    table = Table(show_lines=False)
    table.add_column("Time", justify="right")
    table.add_column("State")
    table.add_column("Event")
    table.add_column("Detail", overflow="fold")
    for offset, event in kept:
        table.add_row(
            f"+{offset:.2f}s",
            event.state.value if event.state else "-",
            event.event_type,
            describe_event(event),
        )
    console.print(table)
    console.print(f"{len(kept)} of {len(trace.events)} events shown")


if __name__ == "__main__":
    main()
