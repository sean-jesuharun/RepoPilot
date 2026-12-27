"""Typed, versioned issue checks. The harness owns the source and success marker."""

import ast
import re
import shlex
from dataclasses import dataclass

from repopilot.models import ToolDefinition, ToolParameter
from repopilot.telemetry.storage import digest

EXAMPLE = ToolDefinition(
    name="run_example",
    description=(
        "Reproduce the visible issue on the base twice. On confirmation enter PATCH. "
        "Use the actual project. Assert expected behavior and a nearby preservation case. "
        "Catch expected exceptions. Use a distinctive literal assertion message for the defect. "
        "Check every explicit input with a direct assertion or try/except/else raising on "
        "unexpected success. Use an independent expected value, never the same implementation. "
        "The same script must finish normally after the fix."
    ),
    parameters=[
        ToolParameter(
            name="script",
            type="string",
            description="Python source run from checkout root, no shell.",
        ),
        ToolParameter(
            name="expected_error",
            type="string",
            description="Exact last traceback line, e.g. AssertionError: wrong rendered location",
        ),
    ],
)
CHECK = ToolDefinition(
    name="check_example",
    description="Replay the frozen issue check against this candidate.",
    parameters=[],
)


@dataclass(frozen=True)
class Example:
    script: str
    expected_error: str
    plan: str

    def __post_init__(self):
        if (
            not isinstance(self.script, str)
            or not isinstance(self.expected_error, str)
            or len(self.script.encode()) > 24000
        ):
            raise ValueError("Provide a Python script up to 24 KB and an exact error.")
        if not re.fullmatch(r"[\w.]+(?:Error|Exception): .{3,400}", self.expected_error):
            raise ValueError("Provide a specific exception class and message.")
        if self.expected_error.startswith(
            (
                "SyntaxError:",
                "IndentationError:",
                "NameError:",
                "ModuleNotFoundError:",
                "ImportError:",
            )
        ):
            raise ValueError(
                "Wrap the reported operation in a specific assertion. Check prerequisites first."
            )
        tree = ast.parse(self.script)
        if not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(tree)) or not any(
            isinstance(n, ast.Call) for n in ast.walk(tree)
        ):
            raise ValueError("Exercise the project and check the result.")

    @property
    def key(self):
        return digest(repr((self.script, self.expected_error, self.plan)))

    async def run(self, loop, *, base: bool, observe: bool = False):
        if loop.plan.fingerprint != self.plan:
            raise ValueError("example runtime mismatch")
        marker = "repopilot-ok-" + self.key
        env = "dict(__name__='__main__',__file__='repopilot_example.py')"
        setup = guard = ""
        if observe:
            # Only for the straight-line scalar witness validated by contextual proofs.
            imp, bind, check = ast.parse(self.script).body
            setup = f"if not __debug__: raise RuntimeError('assertions disabled')\nspace={env}\n"
            env = "space"
            guard = f"""    func=space[{imp.names[0].name!r}]
    result=space[{bind.targets[0].id!r}]
    if (not os.path.realpath(func.__code__.co_filename).startswith(root)
        or type(result) not in (int,str,float,bool,type(None))):
        raise RuntimeError('unsupported operation')
    if sys.exc_info()[0] is None and result != {ast.unparse(check.test.comparators[0])}:
        raise RuntimeError('unconfirmed')
"""
        src = f"""import os,sys
root=os.path.realpath(os.getcwd())+os.sep
seen=set(sys.modules)
{setup}try:
    exec(compile({self.script!r},'repopilot_example.py','exec'),
         {env})
finally:
{guard}    files=lambda k: str(getattr(sys.modules.get(k),'__file__',None) or '/')
    if any(os.path.realpath(files(k)).startswith(root)
           for k in set(sys.modules)-seen):
        print('repopilot-checkout-loaded',file=sys.stderr)
print({marker!r})
"""
        code, out, err = await loop.sandbox.exec_as_agent(
            loop.container_id, "python -c " + shlex.quote(src)
        )
        loaded = "repopilot-checkout-loaded" in err.splitlines()
        if base:
            ok = (
                loaded
                and code == 1
                and 'File "<string>"' in err
                and "Traceback (most recent call last)" in err
                and err.rstrip().splitlines()[-1] == self.expected_error
            )
        else:
            ok = loaded and code == 0 and out.rstrip().endswith(marker)
        details = (out + "\n" + err)[-3000:]
        if not loaded:
            details += "\nNo Python module from this checkout was observed."
        return ok, code, details
