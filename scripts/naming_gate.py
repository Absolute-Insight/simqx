#!/usr/bin/env python
"""Fail the build when inherited branding appears on the product surface.

ENGINEERING.md §7. No identifier, string, comment, log message, interface copy or
configuration key may contain the upstream project's name.

The provenance and policy documents are exempt, and deliberately so: stating a
clean-room boundary requires naming what one is clean of. P0 §9 phrases the ban
absolutely, yet P0 itself names the upstream project throughout and lives in
`docs/specs/` — read literally, the rule forbids its own source document. The rule's
purpose is that no trace reaches the product, so the gate covers the code tree,
migrations, configuration and deployment assets, and exempts exactly the four surfaces
where the name is the point.
"""

import re
import sys
from pathlib import Path
from typing import Final

FORBIDDEN: Final = re.compile(r'open[_\s-]?webui|webui', re.IGNORECASE)

#: Everything the gate reads. Anything not listed is not scanned, so adding a new
#: kind of asset means adding it here.
SCANNED_ROOTS: Final = ('simqx', 'migrations', 'web', 'scripts', 'deploy', 'tests')
SCANNED_SUFFIXES: Final = frozenset(
    {'.py', '.pyi', '.ts', '.js', '.svelte', '.css', '.html', '.json', '.toml', '.yaml', '.yml', '.sh', '.mako'}
)

#: The four surfaces where naming the upstream project is the entire point.
EXEMPT_PATHS: Final = ('ENGINEERING.md', 'PROVENANCE.md', 'NOTICE')
EXEMPT_DIRECTORIES: Final = ('docs/specs', 'docs/plans', 'docs/requirements')


def _is_exempt(path: Path, root: Path) -> bool:
    relative = path.relative_to(root).as_posix()
    if relative in EXEMPT_PATHS:
        return True
    return any(relative.startswith(f'{directory}/') for directory in EXEMPT_DIRECTORIES)


def scan(root: Path) -> list[str]:
    """Every occurrence on a scanned, non-exempt surface."""
    findings: list[str] = []

    for name in SCANNED_ROOTS:
        base = root / name
        if not base.exists():
            continue
        for path in sorted(base.rglob('*')):
            if not path.is_file() or path.suffix not in SCANNED_SUFFIXES:
                continue
            if '__pycache__' in path.parts or '.venv' in path.parts or 'node_modules' in path.parts:
                continue
            if _is_exempt(path, root):
                continue
            # The gate must not flag itself: this module has to name the pattern it
            # forbids in order to look for it.
            if path.name in {'naming_gate.py', 'test_gates.py'}:
                continue

            try:
                text = path.read_text(encoding='utf-8')
            except UnicodeDecodeError:
                continue

            for number, line in enumerate(text.splitlines(), start=1):
                if FORBIDDEN.search(line):
                    findings.append(f'{path}:{number}: inherited branding on the product surface')

    return findings


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path()
    findings = scan(root)

    if findings:
        print('Inherited branding must not appear outside the provenance documents:', file=sys.stderr)
        for finding in findings:
            print(f'  {finding}', file=sys.stderr)
        return 1

    print('ok: no inherited branding on the product surface')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
