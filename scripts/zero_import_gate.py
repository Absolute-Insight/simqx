#!/usr/bin/env python
"""Fail the build on a declared dependency that no first-party module imports.

ENGINEERING.md §3. The inherited image shipped six runtime dependencies nothing
imported, plus a code formatter as a *runtime* dependency. Dead weight is a
supply-chain surface, an image-size cost, and a maintenance obligation with no upside.

Distribution names and import names differ often enough that the mapping is explicit
where it is not mechanical.
"""

import ast
import re
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Final

#: Distribution name → the module name it actually provides.
IMPORT_NAMES: Final = {
    'argon2-cffi': 'argon2',
    'pyjwt': 'jwt',
    'psycopg': 'psycopg',
    'advanced-alchemy': 'advanced_alchemy',
    'litestar': 'litestar',
    'sqlalchemy': 'sqlalchemy',
    'msgspec': 'msgspec',
    'granian': 'granian',
    'redis': 'redis',
    'structlog': 'structlog',
    'cryptography': 'cryptography',
    'alembic': 'alembic',
    'httpx': 'httpx',
}

#: Where first-party Python lives. An allowlist, as in `naming_gate.py`, and for a
#: reason that cost this gate its soundness: walking the repository while skipping a
#: denylist of directory names mis-answers the question the moment a directory nobody
#: listed appears. `.venv-ft`, `.provenance` and `.codegraph` are all full of Python,
#: and a declared dependency whose own package gets walked looks imported — so the
#: gate passed *vacuously*, which is worse than failing, because it reads as proof.
SCANNED_ROOTS: Final = ('simqx', 'mlworker', 'migrations', 'scripts', 'tests')

#: Dependencies that are legitimately never imported by first-party code, with the
#: reason. Kept short on purpose: every entry is an exception being argued for.
JUSTIFIED_WITHOUT_IMPORT: Final = {
    'granian': 'the ASGI server; it imports us, not the reverse',
    'psycopg': 'SQLAlchemy loads it from the driver name in simqx/core/db.py, never as an import',
}

_REQUIREMENT = re.compile(r'^([A-Za-z0-9._-]+)')


def declared_dependencies(pyproject: Path) -> list[str]:
    data = tomllib.loads(pyproject.read_text(encoding='utf-8'))
    raw = data.get('project', {}).get('dependencies', [])
    names = []
    for requirement in raw:
        match = _REQUIREMENT.match(requirement.strip())
        if match:
            names.append(match.group(1).lower())
    return names


def imported_modules(root: Path, roots: Sequence[str] = SCANNED_ROOTS) -> set[str]:
    """Every top-level module imported by first-party code.

    `roots` is a parameter rather than a constant read from module scope so that a
    caller — a test with its own layout — has to say where first-party code lives
    instead of inheriting this product's answer by accident.
    """
    modules: set[str] = set()

    for name in roots:
        base = root / name
        if not base.is_dir():
            continue
        modules |= _imports_under(base)

    return modules


def _imports_under(base: Path) -> set[str]:
    modules: set[str] = set()

    for path in sorted(base.rglob('*.py')):
        if '__pycache__' in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except SyntaxError, UnicodeDecodeError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules.add(node.module.split('.')[0])

    return modules


def unused_dependencies(project_root: Path, roots: Sequence[str] = SCANNED_ROOTS) -> list[str]:
    declared = declared_dependencies(project_root / 'pyproject.toml')
    imported = imported_modules(project_root, roots)

    unused = []
    for name in declared:
        if name in JUSTIFIED_WITHOUT_IMPORT:
            continue
        module = IMPORT_NAMES.get(name, name.replace('-', '_'))
        if module not in imported:
            unused.append(name)
    return sorted(unused)


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path()
    unused = unused_dependencies(root)

    if unused:
        print('These dependencies are declared but never imported by first-party code:', file=sys.stderr)
        for name in unused:
            print(f'  {name}', file=sys.stderr)
        print(
            'Remove them, or record the reason in JUSTIFIED_WITHOUT_IMPORT in this script.',
            file=sys.stderr,
        )
        return 1

    print('ok: every declared dependency is imported')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
