#!/usr/bin/env python
"""Fail the build on any dynamic execution of runtime-sourced code.

ENGINEERING.md §2 is the hardest line in the codebase, and it is the reason SIMQX
exists in the shape it does: the inherited system ran database-stored Python inside
the request process through an `exec()` plugin loader, and every extension mechanism
here — MCP servers, SIMQX Hooks — is out-of-process instead.

A rule stated in a document grows back. This gate is what stops it.

`re.compile` on a literal pattern is allowed, because banning it would make the gate
something people switch off rather than something they respect.
"""

import ast
import sys
from pathlib import Path
from typing import Final

BANNED_NAMES: Final = frozenset({'exec', 'eval'})
#: `compile` is banned unless its first argument is a literal defined in this
#: repository. A literal is code we wrote and reviewed; anything else came from
#: somewhere at runtime, which is the thing being prevented.
GUARDED_NAMES: Final = frozenset({'compile'})
ALLOWED_COMPILE_OWNERS: Final = frozenset({'re', 'regex', 'typing'})


class _Visitor(ast.NodeVisitor):
    def __init__(self, path: Path) -> None:
        self.path = path
        self.findings: list[str] = []

    def visit_Call(self, node: ast.Call) -> None:
        name, owner = _callee(node.func)

        if name in BANNED_NAMES:
            qualified = f'{owner}.{name}' if owner else name
            self.findings.append(f'{self.path}:{node.lineno}: {qualified} is not permitted')
        elif name in GUARDED_NAMES and owner not in ALLOWED_COMPILE_OWNERS:
            first = node.args[0] if node.args else None
            if not isinstance(first, ast.Constant):
                self.findings.append(f'{self.path}:{node.lineno}: compile() on a non-literal is not permitted')

        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        # `builtins.exec` reached as an attribute, with or without a call.
        if node.attr in BANNED_NAMES and isinstance(node.value, ast.Name) and node.value.id == 'builtins':
            self.findings.append(f'{self.path}:{node.lineno}: builtins.{node.attr} is not permitted')
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        # `getattr(builtins, "eval")` — the obvious way around a name check.
        if isinstance(node.value, str) and node.value in BANNED_NAMES:
            parent_is_getattr = getattr(node, '_in_getattr', False)
            if parent_is_getattr:
                self.findings.append(f'{self.path}:{node.lineno}: {node.value} reached through getattr')
        self.generic_visit(node)


def _callee(func: ast.expr) -> tuple[str | None, str | None]:
    if isinstance(func, ast.Name):
        return func.id, None
    if isinstance(func, ast.Attribute):
        owner = func.value.id if isinstance(func.value, ast.Name) else None
        return func.attr, owner
    return None, None


def _mark_getattr_arguments(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'getattr':
            for argument in node.args[1:]:
                argument._in_getattr = True  # type: ignore[attr-defined]


def scan_file(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (SyntaxError, UnicodeDecodeError) as exc:
        return [f'{path}: could not be parsed ({exc})']

    _mark_getattr_arguments(tree)
    visitor = _Visitor(path)
    visitor.visit(tree)
    # `builtins.exec(x)` matches both the call check and the attribute check, and one
    # violation should be reported once.
    return list(dict.fromkeys(visitor.findings))


def scan_tree(root: Path) -> list[str]:
    findings: list[str] = []
    for path in sorted(root.rglob('*.py')):
        if '__pycache__' in path.parts or '.venv' in path.parts:
            continue
        findings.extend(scan_file(path))
    return findings


def main() -> int:
    roots = [Path(argument) for argument in sys.argv[1:]] or [Path('simqx'), Path('migrations')]
    findings = [finding for root in roots if root.exists() for finding in scan_tree(root)]

    if findings:
        print('Dynamic execution of runtime-sourced code is prohibited (ENGINEERING.md §2):', file=sys.stderr)
        for finding in findings:
            print(f'  {finding}', file=sys.stderr)
        return 1

    print(f'ok: no dynamic execution in {", ".join(str(root) for root in roots)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
