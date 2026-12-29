# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Safe expression evaluator for workflow ``run_if`` conditions.

Only a small AST subset is allowed (no calls except ``len``, no comprehension,
no attribute access to dunder names), so a manifest authored by an agent can
never execute arbitrary code.
"""

from __future__ import annotations

import ast
import operator
import re
from typing import Any

_CMP = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
}
_ALLOWED_NAMES = {"payload", "trigger", "true", "false", "null"}
_CONSTS = {"true": True, "false": False, "null": None}


class ExprError(ValueError):
    pass


def _check(node: ast.AST) -> None:
    if isinstance(node, ast.Expression):
        _check(node.body)
    elif isinstance(node, ast.BoolOp):
        for v in node.values:
            _check(v)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        _check(node.operand)
    elif isinstance(node, ast.Compare):
        _check(node.left)
        for op, c in zip(node.ops, node.comparators, strict=True):
            if type(op) not in _CMP:
                raise ExprError(f"operator not allowed: {type(op).__name__}")
            _check(c)
    elif isinstance(node, ast.Constant):
        return
    elif isinstance(node, ast.Name):
        if node.id not in _ALLOWED_NAMES:
            raise ExprError(f"unknown name: {node.id}")
    elif isinstance(node, ast.Attribute):
        if node.attr.startswith("_"):
            raise ExprError("private attribute access not allowed")
        _check(node.value)
    elif isinstance(node, ast.Subscript):
        _check(node.value)
        _check(node.slice)
    elif isinstance(node, ast.Call):
        if not (isinstance(node.func, ast.Name) and node.func.id == "len" and len(node.args) == 1 and not node.keywords):
            raise ExprError("only len(x) calls are allowed")
        _check(node.args[0])
    elif isinstance(node, (ast.List, ast.Tuple)):
        for e in node.elts:
            _check(e)
    else:
        raise ExprError(f"syntax not allowed: {type(node).__name__}")


def compile_expr(src: str) -> ast.Expression:
    try:
        tree = ast.parse(src.strip(), mode="eval")
    except SyntaxError as e:
        raise ExprError(f"invalid expression: {e.msg}") from e
    _check(tree)
    return tree


def referenced_outputs(tree: ast.Expression) -> set[str]:
    """Stage ids referenced as ``payload.outputs.<stage>`` / ``payload['outputs']['<stage>']``."""
    found: set[str] = set()
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Attribute)
            and isinstance(n.value, ast.Attribute)
            and n.value.attr == "outputs"
            and isinstance(n.value.value, ast.Name)
            and n.value.value.id == "payload"
        ):
            found.add(n.attr)
    return found


def _get(obj: Any, key: Any) -> Any:
    if isinstance(obj, dict):
        return obj.get(key)
    return None


def _eval(node: ast.AST, env: dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return _CONSTS[node.id] if node.id in _CONSTS else env.get(node.id)
    if isinstance(node, ast.Attribute):
        return _get(_eval(node.value, env), node.attr)
    if isinstance(node, ast.Subscript):
        base, key = _eval(node.value, env), _eval(node.slice, env)
        if isinstance(base, (list, tuple)) and isinstance(key, int):
            return base[key] if -len(base) <= key < len(base) else None
        return _get(base, key)
    if isinstance(node, ast.BoolOp):
        vals = (_eval(v, env) for v in node.values)
        return all(vals) if isinstance(node.op, ast.And) else any(vals)
    if isinstance(node, ast.UnaryOp):
        return not _eval(node.operand, env)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, env)
        for op, c in zip(node.ops, node.comparators, strict=True):
            right = _eval(c, env)
            try:
                if not _CMP[type(op)](left, right):
                    return False
            except TypeError:
                return False
            left = right
        return True
    if isinstance(node, ast.Call):
        v = _eval(node.args[0], env)
        return len(v) if v is not None else 0
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval(e, env) for e in node.elts]
    raise ExprError("unsupported node")


def evaluate(src: str, env: dict[str, Any]) -> bool:
    return bool(_eval(compile_expr(src), env))


def evaluate_value(src: str, env: dict[str, Any]) -> Any:
    """Like :func:`evaluate` but returns the raw value (for ``${...}`` templating)."""
    return _eval(compile_expr(src), env)


_TEMPLATE_RE = re.compile(r"\$\{([^}]+)\}")


def template_errors(value: Any) -> list[tuple[str, str]]:
    """``(expression, problem)`` of every ``${...}`` in ``value`` that would fail at run time."""
    if isinstance(value, str):
        out = []
        for src in _TEMPLATE_RE.findall(value):
            try:
                compile_expr(src)
            except ExprError as e:
                out.append((src, str(e)))
        return out
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return [bad for v in items for bad in template_errors(v)]


def render(value: Any, env: dict[str, Any]) -> Any:
    """Resolve ``${expr}`` placeholders recursively in strings/lists/dicts.

    A string that is exactly one placeholder keeps the value's type; otherwise
    placeholders are interpolated as text. Same safe subset as ``run_if``.
    """
    if isinstance(value, str):
        m = _TEMPLATE_RE.fullmatch(value.strip())
        if m:
            return evaluate_value(m.group(1), env)
        return _TEMPLATE_RE.sub(lambda mm: str(evaluate_value(mm.group(1), env) or ""), value)
    if isinstance(value, list):
        return [render(v, env) for v in value]
    if isinstance(value, dict):
        return {k: render(v, env) for k, v in value.items()}
    return value
