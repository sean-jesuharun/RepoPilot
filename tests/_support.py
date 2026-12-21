"""Helpers shared by test modules (git repos on the host, Docker availability)."""

from __future__ import annotations

import asyncio
import subprocess
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from repopilot.models import Message, MessageRole, ToolCall, ToolDefinition

IMAGE = "repopilot-sandbox:latest"

# A tiny repo with a known bug (divide by zero), used by tool and context tests.
SAMPLE_TREE: dict[str, str] = {
    "src/calculator/__init__.py": "",
    "src/calculator/math_ops.py": (
        "class DivisionByZeroError(Exception):\n"
        "    pass\n"
        "\n"
        "\n"
        "PRECISION: int = 10\n"
        "\n"
        "\n"
        "def divide(a, b):\n"
        "    return a / b\n"
        "\n"
        "\n"
        "async def fetch_divide(a, b):\n"
        "    return divide(a, b)\n"
    ),
    "src/calculator/app.py": "from calculator.math_ops import divide\n\nresult = divide(10, 2)\n",
    "docs/notes.txt": "divide is documented here\nvalue = 42\n",
    "tests/test_math_ops.py": (
        "from calculator.math_ops import divide\n\n\ndef test_divide():\n"
        "    assert divide(4, 2) == 2\n"
    ),
}


def git(repo: Path, *args: str) -> str:
    """Run git on the host in ``repo`` and return stdout."""
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def init_repo(repo: Path) -> None:
    """Create an empty git repo with a test identity."""
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")


def write_tree(root: Path, tree: dict[str, str]) -> None:
    """Write files with LF endings (write_text would produce CRLF on Windows)."""
    for rel_path, content in tree.items():
        path = root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode())


def make_committed_repo(repo: Path, tree: dict[str, str]) -> Path:
    """Create a git repo at ``repo`` with ``tree`` committed as the only commit."""
    init_repo(repo)
    write_tree(repo, tree)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    return repo


def _docker_skip_reason() -> str | None:
    """Return a skip reason, or None when Docker and the sandbox image are available."""
    try:
        import docker

        client = docker.from_env()
        client.ping()
        client.images.get(IMAGE)
    except Exception as err:  # Any failure means the environment can't run these.
        return f"Docker or image '{IMAGE}' unavailable: {err}"
    return None


DOCKER_SKIP_REASON = _docker_skip_reason()
requires_docker = pytest.mark.skipif(
    DOCKER_SKIP_REASON is not None, reason=DOCKER_SKIP_REASON or ""
)


def close_stale_event_loop() -> None:
    """Close the event loop an earlier async test may have left installed.

    pytest-asyncio 0.26 installs a fresh, unclosed loop after each async test. Code that
    calls asyncio.run() (the CLI) then drops that loop without closing it, and the garbage
    collector raises "unclosed event loop" (reproduced with a two-test file: an async
    test followed by a sync test calling asyncio.run()). Call this before such tests.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        try:
            loop = asyncio.get_event_loop_policy().get_event_loop()
        except RuntimeError:  # Already cleared by an earlier test: nothing to close.
            return
    loop.close()
    asyncio.set_event_loop(None)


Step = list[tuple[str, dict[str, Any]]] | Callable[[list[Message]], list[tuple[str, dict]]]


class ScriptedLLM:
    """A fake chat model that replays tool-call steps and records every request.

    Each step is a list of (tool_name, arguments) calls, or a function that receives the
    messages sent to the model and returns that list (to react to tool results). When
    the steps run out it answers with plain text; with ``repeat_last`` it repeats the
    final step forever.
    """

    def __init__(self, steps: list[Step], repeat_last: bool = False) -> None:
        self.steps = list(steps)
        self.repeat_last = repeat_last
        self.requests: list[tuple[list[Message], list[str]]] = []

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        tool_choice: str = "auto",
    ) -> tuple[Message, int, int, float]:
        self.requests.append((messages, [t.name for t in tools or []]))
        if not self.steps:
            return Message(role=MessageRole.ASSISTANT, content="I am done."), 100, 10, 1.0
        step = self.steps[0] if (self.repeat_last and len(self.steps) == 1) else self.steps.pop(0)
        calls = step(messages) if callable(step) else step
        n = len(self.requests)
        return (
            Message(
                role=MessageRole.ASSISTANT,
                content="",
                tool_calls=[
                    ToolCall(tool_name=name, arguments=args, call_id=f"call_{n}_{i}")
                    for i, (name, args) in enumerate(calls)
                ],
            ),
            1000,
            50,
            5.0,
        )
