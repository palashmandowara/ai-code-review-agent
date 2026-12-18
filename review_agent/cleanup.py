"""Conservative, offline cleanup decisions for straight-line lexical Python scopes."""

import ast
import difflib
import hashlib
import re
from dataclasses import dataclass, field

PATH = re.compile(r"[A-Za-z0-9_./-]+\.py")
EXPR = (
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Constant,
    ast.operator, ast.unaryop, ast.boolop, ast.cmpop, ast.Load,
)
SUSPICIOUS = {
    "eval", "exec", "locals", "globals", "getattr", "setattr", "__code__", "__dict__",
    "f_locals", "currentframe", "settrace", "FunctionType", "dis", "inspect",
}


def plain(fn):
    args = fn.args
    return not (
        fn.decorator_list or fn.returns or fn.type_comment or getattr(fn, "type_params", [])
        or args.vararg or args.kwarg or args.kwonlyargs or args.defaults
        or any(arg.annotation for arg in args.posonlyargs + args.args)
    )


def private(fn):
    return isinstance(fn, ast.FunctionDef) and fn.name.startswith("_") and not fn.name.startswith("__")


@dataclass
class Scope:
    functions: dict = field(default_factory=dict)
    direct: dict = field(default_factory=dict)
    registry: dict = field(default_factory=dict)
    dispatch: dict = field(default_factory=dict)


def expression(expr, values, registries, scope):
    """Check every operand; only recognize explicit local calls and closed literal dispatch."""
    if expr is None:
        return True
    consumed = set()
    for node in ast.walk(expr):
        if not isinstance(node, ast.Call) or node.keywords:
            continue
        called = node.func
        if isinstance(called, ast.Name) and called.id in scope.functions:
            consumed.update((node, called))
            scope.direct.setdefault(called.id, []).append(node.lineno)
        elif (
            isinstance(called, ast.Subscript) and isinstance(called.value, ast.Name)
            and called.value.id in registries and isinstance(called.slice, ast.Constant)
            and type(called.slice.value) is str
        ):
            table, key = called.value.id, called.slice.value
            if key not in registries[table]:
                return False
            callback = registries[table][key]
            consumed.update((node, called, called.value))
            scope.dispatch.setdefault(callback, []).append((node.lineno, table, key))
    return all(
        node in consumed or isinstance(node, EXPR) or isinstance(node, ast.Name) and node.id in values
        for node in ast.walk(expr)
    )


def closed_registry(expr, functions):
    if not isinstance(expr, ast.Dict) or not expr.keys:
        return None
    table = {}
    for key, value in zip(expr.keys, expr.values):
        if (
            not isinstance(key, ast.Constant) or type(key.value) is not str or key.value in table
            or not isinstance(value, ast.Name) or value.id not in functions
        ):
            return None
        table[key.value] = value.id
    return table


def scope_of(fn, *, allow_helpers=True):
    if not plain(fn):
        return None
    helpers = [stmt.name for stmt in fn.body if private(stmt)]
    if len(helpers) != len(set(helpers)) or (helpers and not allow_helpers):
        return None
    values = {arg.arg for arg in fn.args.posonlyargs + fn.args.args}
    reserved = set(helpers)
    if reserved & values:
        return None
    scope = Scope()
    registries = {}
    for stmt in fn.body:
        if private(stmt):
            if scope_of(stmt, allow_helpers=False) is None:
                return None
            scope.functions[stmt.name] = stmt
        elif isinstance(stmt, ast.Return):
            if not expression(stmt.value, values, registries, scope):
                return None
        elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            target = stmt.targets[0].id
            if target in reserved or target in registries:
                return None
            if isinstance(stmt.value, ast.Dict):
                # Registries are fresh named locals. Escapes/rebindings/mutations are rejected by the walker.
                table = closed_registry(stmt.value, scope.functions)
                if table is None or target in values:
                    return None
                registries[target] = table
                for entry_key, entry_value in zip(stmt.value.keys, stmt.value.values):
                    scope.registry.setdefault(entry_value.id, []).append(
                        (entry_value.lineno, target, entry_key.value)
                    )
            else:
                if not expression(stmt.value, values, registries, scope):
                    return None
                values.add(target)
        else:
            return None
    return scope


def outer_modules(tree):
    relevant = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    seen = {}
    duplicate = set()
    for node in relevant:
        if node.name in seen:
            duplicate.add(node.name)
        seen[node.name] = node
    return {name: node for name, node in seen.items() if name not in duplicate}


def inner(fn):
    return {i.name: i for i in fn.body if private(i)}


def suspicious(tree):
    return any(
        isinstance(n, ast.Name) and n.id in SUSPICIOUS
        or isinstance(n, ast.Attribute) and n.attr in SUSPICIOUS for n in ast.walk(tree)
    )


def refs(lines, hits):
    return [{"line": i, "text": lines[i-1].strip()} for i in sorted(set(hits))]


def registry_refs(lines, scope, symbol):
    return [
        {"kind": kind, "line": line, "registry": table, "key": key, "text": lines[line-1].strip()}
        for kind, table_entries in (("registration", scope.registry), ("indirect_call", scope.dispatch))
        for line, table, key in table_entries.get(symbol, ())
    ]


def deletion_patch(path, lines, node):
    new = lines[:node.lineno-1] + lines[node.end_lineno:]
    return "".join(difflib.unified_diff(lines, new, f"a/{path}", f"b/{path}", n=2))


def inspect_file(path, base, head):
    report = {"candidates": [], "withheld": 0}
    if (
        not PATH.fullmatch(path) or set(path.split("/")) & {"", ".", "..", "migrations", "generated"}
        or path.endswith("_pb2.py") or max(len(base), len(head)) > 30_000
        or any(re.search(r"(?im)^\s*#.*(?:auto.generated|do not edit|generated by)", t[:1000])
               for t in (base, head))
    ):
        return {**report, "withheld": 1}
    try:
        before, after = ast.parse(base), ast.parse(head)
    except (SyntaxError, ValueError, RecursionError):
        return {**report, "withheld": 1}
    old_lines, new_lines = base.splitlines(keepends=True), head.splitlines(keepends=True)
    old, new = outer_modules(before), outer_modules(after)
    has_reflection = suspicious(before) or suspicious(after)
    retained, details = [], []
    for name in old.keys() & new.keys():
        a, b = old[name], new[name]
        older, newer = inner(a), inner(b)
        shared = older.keys() & newer.keys()
        if not shared:
            continue
        left = scope_of(a) if not has_reflection else None
        right = scope_of(b) if not has_reflection else None
        for symbol in shared:
            first, last = older[symbol], newer[symbol]
            qualified = f"{name}.{symbol}"
            if left is None or right is None or ast.dump(first) != ast.dump(last) or not head.endswith("\n"):
                report["withheld"] += 1
                details.append({
                    "file": path, "symbol": qualified, "definition": last.lineno,
                    "reason": "Scope, reference, or definition could not be verified; no patch was proposed.",
                })
                continue
            evidence = registry_refs(new_lines, right, symbol)
            if evidence:
                retained.append({
                    "file": path, "symbol": qualified, "definition": last.lineno,
                    "before": registry_refs(old_lines, left, symbol), "after": evidence,
                    "reason": (
                        "A local literal registry still binds this callback and an indirect call uses that key."
                        if symbol in right.dispatch else
                        "A local literal registry still binds this callback. No execution is inferred."
                    ),
                })
                continue
            if not left.direct.get(symbol) or right.direct.get(symbol):
                continue
            if len(b.body) == 1:
                report["withheld"] += 1
                details.append({
                    "file": path, "symbol": qualified, "definition": last.lineno,
                    "reason": "Deleting this helper would leave an empty enclosing function.",
                })
                continue
            patch = deletion_patch(path, new_lines, last)
            if not patch:
                report["withheld"] += 1
                continue
            relevant_diff = "".join(difflib.unified_diff(
                old_lines[a.lineno-1:a.end_lineno], new_lines[b.lineno-1:b.end_lineno],
                f"base:{name}", f"head:{name}", n=2))
            report["candidates"].append({
                "id": hashlib.sha256(f"{path}:{name}:{symbol}:{last.lineno}".encode()).hexdigest()[:16],
                "file": path, "symbol": qualified, "definition": last.lineno,
                "before": refs(old_lines, left.direct[symbol]), "after": [],
                "change": relevant_diff, "patch": patch,
                "reason": "The unchanged nested helper had a direct call in the base scope and none in the head scope.",
            })
    report["candidates"].sort(key=lambda c: c["definition"])
    if retained:
        report["retained"] = sorted(retained, key=lambda c: c["definition"])
    if details:
        report["withheld_details"] = sorted(details, key=lambda c: c["definition"])
    return report
