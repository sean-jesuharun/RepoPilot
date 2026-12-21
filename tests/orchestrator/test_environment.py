"""Tests for repopilot.orchestrator.environment (plan Appendix A)."""

from __future__ import annotations

import pytest

from repopilot.orchestrator.environment import DEFAULT_TEST_COMMAND, discover_commands

PYPROJECT_PYTEST = '[project]\nname = "x"\n\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
PYPROJECT_PLAIN = '[project]\nname = "x"\n'
SETUP_CFG_PYTEST = "[metadata]\nname = x\n\n[tool:pytest]\naddopts = -q\n"
MAKEFILE_TEST = "lint:\n\truff check .\n\ntest:\n\tpython -m pytest tests\n"


def test_manifest_wins() -> None:
    found = discover_commands(
        {
            "repopilot.yaml": (
                "test_command: 'python -m pytest tests/ -x'\nlint_command: 'ruff check'\n"
            ),
            "pyproject.toml": PYPROJECT_PYTEST,
            "Makefile": MAKEFILE_TEST,
        }
    )
    assert (found.test_command, found.lint_command, found.source) == (
        "python -m pytest tests/ -x",
        "ruff check",
        "repopilot.yaml",
    )


def test_manifest_install_command_is_noted_not_run() -> None:
    found = discover_commands(
        {"repopilot.yaml": "test_command: make check\ninstall_command: pip install -e .\n"}
    )
    assert found.test_command == "make check"
    assert any("install_command not run" in n for n in found.notes)


def test_invalid_manifest_is_ignored_with_note() -> None:
    found = discover_commands({"repopilot.yaml": "test_comand: typo\n", "pytest.ini": "[pytest]\n"})
    assert (found.test_command, found.source) == (DEFAULT_TEST_COMMAND, "pytest.ini")
    assert found.notes[0].startswith("repopilot.yaml ignored:")


def test_manifest_lint_only() -> None:
    found = discover_commands(
        {"repopilot.yaml": "lint_command: flake8\n", "Makefile": MAKEFILE_TEST}
    )
    assert (found.test_command, found.lint_command) == ("make test", "flake8")


@pytest.mark.parametrize(
    ("files", "command", "source"),
    [
        ({"pyproject.toml": PYPROJECT_PYTEST}, DEFAULT_TEST_COMMAND, "pyproject.toml"),
        ({"pytest.ini": "[pytest]\n"}, DEFAULT_TEST_COMMAND, "pytest.ini"),
        ({"setup.cfg": SETUP_CFG_PYTEST}, DEFAULT_TEST_COMMAND, "setup.cfg"),
        ({"Makefile": MAKEFILE_TEST}, "make test", "Makefile"),
        ({}, DEFAULT_TEST_COMMAND, "default"),
        # Files present but without pytest config fall through the chain.
        (
            {"pyproject.toml": PYPROJECT_PLAIN, "setup.cfg": "[metadata]\n", "Makefile": "all:\n"},
            DEFAULT_TEST_COMMAND,
            "default",
        ),
        ({"pyproject.toml": PYPROJECT_PLAIN, "Makefile": MAKEFILE_TEST}, "make test", "Makefile"),
    ],
)
def test_priority_chain(files: dict[str, str], command: str, source: str) -> None:
    found = discover_commands(files)
    assert (found.test_command, found.source, found.lint_command) == (command, source, None)


def test_broken_files_are_noted() -> None:
    found = discover_commands({"pyproject.toml": "[tool.pytest\n", "setup.cfg": "no section"})
    assert found.source == "default"
    assert any(n.startswith("pyproject.toml not parsed") for n in found.notes)
    assert any(n.startswith("setup.cfg not parsed") for n in found.notes)
