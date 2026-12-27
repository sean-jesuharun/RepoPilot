"""Conservative proof for public, two-operation data-container round trips.

Issue code is parsed only for structural comparison. The sandbox receives a
restricted slice of the already qualified solver script, never issue or model
review text. A helper's name or successful exit alone is not evidence.
"""

import ast
import re
import shlex
from dataclasses import dataclass

from repopilot.verification.contextual.requirements import _call, _expected_errors

from .contracts import fingerprint


@dataclass(frozen=True)
class Chain:
    setup: str
    forward: str
    reverse: str
    original: str
    packed: str
    restored: str
    op: str
    inverse: str
    error: str
    lines: tuple[int, ...]

    def reference(self):
        return dict(
            rule="container_round_trip", lines=list(self.lines), binding=fingerprint(vars(self))
        )


def _assignment(stmt):
    return (
        isinstance(stmt, ast.Assign)
        and len(stmt.targets) == 1
        and isinstance(stmt.targets[0], ast.Name)
        and isinstance(stmt.value, ast.Call)
    )


def _pair(check):
    if isinstance(check, ast.Assert):
        expr = check.test
        if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.ops[0], ast.Eq):
            return [expr.left, expr.comparators[0]]
        if (
            isinstance(expr, ast.Call)
            and isinstance(expr.func, ast.Attribute)
            and expr.func.attr in ("identical", "equals")
            and not expr.keywords
        ):
            return [expr.func.value, *expr.args]
    if isinstance(check, ast.Expr) and isinstance(check.value, ast.Call):
        call = check.value
        if (
            isinstance(call.func, ast.Attribute)
            and call.func.attr in ("assert_identical", "assert_equal", "assert_equals")
            and not call.keywords
        ):
            return call.args
    return []


def _name(expr):
    return expr.id if isinstance(expr, ast.Name) else ""


def _supported(expr):
    return all(
        isinstance(
            n,
            (
                ast.Name,
                ast.Load,
                ast.Call,
                ast.Attribute,
                ast.keyword,
                ast.Dict,
                ast.Tuple,
                ast.List,
                ast.Constant,
                ast.UnaryOp,
                ast.USub,
            ),
        )
        and not (isinstance(n, ast.Attribute) and n.attr.startswith("_"))
        and not (isinstance(n, ast.keyword) and n.arg is None)
        for n in ast.walk(expr)
    )


def _align(public, assignments):
    """Allow local variable renames, never a different receiver, input or operation."""
    names = {}
    steps = []
    for stmt in public:
        target = stmt.targets[0].id
        if target in names:
            return []
        for node in ast.walk(stmt.value):
            if isinstance(node, ast.Name):
                node.id = names.get(node.id, node.id)
        expected = ast.dump(stmt.value)
        matching = [
            (name, i, s)
            for name, (i, s) in assignments.items()
            if ast.dump(s.value) == expected and (not steps or i > steps[-1][0])
        ]
        if len(matching) != 1:
            return []
        name, index, match = matching[0]
        names[target] = name
        steps.append((index, match))
    return [s for _, s in steps]


def _match(issue, script, subjects):
    if not re.search(r"\bround[ -]?trip\b", issue, re.I) or len(issue) > 50000:
        return None
    if _expected_errors(issue, subjects) or re.search(
        r"\b(?:no|not|avoid|forbid)\s+(?:a\s+)?round[ -]?trip\b", issue, re.I
    ):
        return None
    source = ast.parse(script).body
    assignments = {}
    imports = {}
    checks = []
    for i, stmt in enumerate(source):
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            if assignments or (isinstance(stmt, ast.ImportFrom) and stmt.level):
                return None
            for item in stmt.names:
                key = item.asname or item.name.split(".")[0]
                if key in imports or item.name == "*":
                    return None
                imports[key] = stmt
            continue
        if isinstance(stmt, ast.Try):
            if (
                len(stmt.body) != 1
                or stmt.finalbody
                or stmt.orelse
                or any(not isinstance(h.body[-1], ast.Raise) for h in stmt.handlers)
            ):
                return None
            stmt = stmt.body[0]
        if _assignment(stmt):
            name = stmt.targets[0].id
            if name in assignments or name in imports:
                return None
            assignments[name] = (i, stmt)
        elif isinstance(stmt, (ast.Assert, ast.Expr)):
            checks.append((i, stmt))
        else:
            return None
    # Require one unambiguous public sample and its reported exception class.
    blocks = re.findall(
        r"(?ms)^\x60{3}(?:python|py)?[ \t]*\n(.*?)^\x60{3}[ \t]*$", issue.replace("\r", "")
    )
    matches = []
    for block in blocks:
        errors = set(re.findall(r"(?m)^\s*#\s*(?:[\w.]+\.)?([A-Z]\w*(?:Error|Exception)):", block))
        if len(errors) != 1:
            continue
        public = ast.parse(block).body
        if not 3 <= len(public) <= 16 or not all(_assignment(s) for s in public):
            continue
        calls = {
            _call(n) for stmt in public for n in ast.walk(stmt.value) if isinstance(n, ast.Call)
        }
        if not subjects <= calls:
            continue
        actual = _align(public, assignments)
        if not actual:
            continue
        names = [s.targets[0].id for s in actual]
        original, packed, restored = names[-3:]
        forward, reverse = actual[-2:]
        if not all(
            isinstance(stmt.value.func, ast.Attribute) and _name(stmt.value.func.value) == key
            for stmt, key in ((forward, original), (reverse, packed))
        ):
            continue
        op, inverse = forward.value.func.attr, reverse.value.func.attr
        if op == inverse or not all(_supported(s.value) for s in actual):
            continue
        # Every input must be reachable from the original, not an unrelated line.
        needed = {original}
        for stmt in reversed(actual[:-2]):
            target = stmt.targets[0].id
            if target not in needed:
                break
            needed.remove(target)
            needed.update(n.id for n in ast.walk(stmt.value) if isinstance(n, ast.Name))
        else:
            if not needed <= imports.keys():
                continue
            if any(
                isinstance(n, ast.Name)
                for stmt in (forward, reverse)
                for arg in [*stmt.value.args, *stmt.value.keywords]
                for n in ast.walk(arg)
            ):
                continue
            for idx, check in checks:
                pair = _pair(check)
                if (
                    idx <= assignments[restored][0]
                    or len(pair) != 2
                    or {_name(n) for n in pair} != {original, restored}
                ):
                    continue
                setup = [
                    s
                    for s in source
                    if isinstance(s, (ast.Import, ast.ImportFrom))
                    and s in [imports[k] for k in needed]
                ]
                matches.append(
                    Chain(
                        "\n".join(ast.unparse(s) for s in [*setup, *actual[:-2]]),
                        ast.unparse(forward),
                        ast.unparse(reverse),
                        original,
                        packed,
                        restored,
                        op,
                        inverse,
                        next(iter(errors)),
                        tuple(s.lineno for s in [*actual, check]),
                    )
                )
    return matches[0] if len(matches) == 1 else None


def match(snapshot):
    if not snapshot.findings or any(
        f.origin != "issue" or f.reason != "missing_case" or f.severity != "ambiguous"
        for f in snapshot.findings
    ):
        return None
    values = {e.kind: e.text for e in snapshot.facts}
    try:
        return _match(values["issue"], values["example"], {f.subject for f in snapshot.findings})
    except (SyntaxError, ValueError, KeyError, RecursionError, OverflowError):
        return None


# Execute with the checkout's own interpreter. Data and locals stay inside the
# replica. Compare both value snapshots and an independent object equality check.
_OBSERVER = """
import os, sys, json, hashlib, inspect
if not __debug__:
    raise RuntimeError('assertions disabled')
root=os.path.realpath(os.getcwd())+os.sep
def origin(fn, immutable=False):
    path=os.path.realpath(inspect.getfile(fn))
    if not path.startswith(root) or (immutable and os.path.relpath(path) in edits):
        raise ValueError('untrusted comparator')
def project(obj):
    origin(type(obj).to_dict, True)
    raw=obj.to_dict()
    if type(raw) is not dict or not raw:
        raise ValueError('empty observation')
    return hashlib.sha256(json.dumps(raw, sort_keys=True, allow_nan=False).encode()).hexdigest()
env={}
exec(setup,env)
initial=env[original]
before=project(initial)
origin(getattr(type(initial),op))
exec(forward,env)
middle=env[packed]
if middle is initial:
    raise ValueError('alias')
origin(getattr(type(middle),inverse))
try:
    exec(reverse,env)
except Exception as exc:
    if not base or type(exc).__name__ != expected:
        raise
else:
    if base:
        raise ValueError('base no longer fails')
    result=env[restored]
    if result is initial or result is middle or type(result) is not type(initial):
        raise ValueError('invalid reconstruction')
    if project(result)!=before:
        raise ValueError('value changed')
    compare=getattr(type(initial),'identical',type(initial).__eq__)
    origin(compare, True)
    if compare(initial,result) is not True:
        raise ValueError('not equal')
if project(initial)!=before:
    raise ValueError('mutated reference')
print(before)
"""


async def observe(replica, chain, base, paths):
    fields = dict(
        setup=chain.setup,
        forward=chain.forward,
        reverse=chain.reverse,
        original=chain.original,
        packed=chain.packed,
        restored=chain.restored,
        op=chain.op,
        inverse=chain.inverse,
        base=base,
        expected=chain.error,
        edits=tuple(paths),
    )
    program = "\n".join(f"{key}={value!r}" for key, value in fields.items()) + "\n" + _OBSERVER
    code, out, _ = await replica.sandbox.exec_as_agent(
        replica.container_id, "python -c " + shlex.quote(program), timeout=30
    )
    return out.strip() if code == 0 and re.fullmatch("[a-f0-9]{64}", out.strip()) else None
