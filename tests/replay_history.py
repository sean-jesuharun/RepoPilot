"""Optional historical replay. Read existing traces only, never run saved commands."""

import json
from pathlib import Path

from repopilot.benchmark import load_tasks, parse_eval_script
from repopilot.context.notes import Notebook
from repopilot.models import BudgetConfig
from repopilot.orchestrator.budget import BudgetManager
from repopilot.orchestrator.progress import Progress, risk
from repopilot.verification.common.runners import targeted


def trace(name):
    (path,) = Path("benchmarks/results/v1/kimi").glob(name + "*/full/*/trace.json")
    return json.loads(path.read_text(encoding="utf8"))


def test_pytest():
    events = trace("pytest-9359")["events"]
    budget = BudgetManager(BudgetConfig(max_steps=80, max_total_tokens=1000000))
    for e in events:
        if e["event_type"] != "llm_call":
            continue
        if risk(budget):
            break
        budget.consume_step()
        budget.consume_tokens(e["tokens_prompt"], e["tokens_completion"])
    print(
        "First reserve warning before call",
        budget.steps_used + 1,
        "after",
        budget.tokens_consumed,
        "tokens",
    )
    assert 1 < budget.steps_used + 1 < 73


def test_matplotlib():
    t = trace("matplotlib")
    p = Progress(t["issue"])
    note = Notebook()
    batch = []
    turns = 0
    checks = []
    variants = set()
    for e in t["events"]:
        if e["event_type"] == "reproduction_attempt":
            checks.append(e["data"]["confirmed"])
        if e["event_type"] == "tool_call":
            args = e["data"]["arguments"]
            if args.get("path") == ".repopilot_tmp/reproduce.py":
                variants.add(args.get("content", args.get("new_str")))
        if e["event_type"] == "llm_call":
            if turns and e["state"] == "PATCH" and p.observe(batch) == "checkpoint":
                print("PATCH checkpoint after call", turns)
                break
            batch = []
            turns += 1
        if e["event_type"] == "tool_result":
            batch.append(
                note.add(
                    e["state"], e["data"]["tool_name"], "base", {}, e["data"].get("output", "")
                )
            )
    assert checks == [False, False, True] and len(variants) >= 2
    assert 0 < turns < 80 and not t["patch_diff"]


def test_django():
    (task,) = load_tasks(Path("benchmarks/tasks/django_11099.jsonl"))
    cmd = parse_eval_script(task.eval_script).test_command
    assert cmd.count("auth_tests.test_validators") == 1
    assert targeted(cmd, ["tests/auth_tests/test_validators.py"]) == cmd


def test_flask():
    (path,) = Path("benchmarks/results/v1/kimi/flask-4045/full").rglob("report.json")
    report = json.loads(path.read_text(encoding="utf8"))["pallets__flask-4045"]
    tests = report["tests_status"]["FAIL_TO_PASS"]
    assert trace("flask-4045")["resolved"] and not report["resolved"]
    assert any("dotted_name_not_allowed" in t for t in tests["success"])
    assert any("custom_endpoint_with_dots" in t for t in tests["failure"])
