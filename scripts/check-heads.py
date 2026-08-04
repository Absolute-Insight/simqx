#!/usr/bin/env python
"""Fail when the repository declares more than one Alembic head.

Two heads mean two migration lineages and an ambiguous upgrade target, and the
symptom arrives later and further away: a deployment that migrates to one head and
silently lacks the other lineage's tables. Cheap to check, expensive to discover.

Run before and after adding a migration; CI runs it on every change.
"""

import sys

from simqx.core.migrate import current_heads


def main() -> int:
    heads = current_heads()

    if len(heads) == 1:
        print(f'ok: one head ({heads[0]})')
        return 0

    if not heads:
        print('error: no Alembic heads found — is migrations/versions empty?', file=sys.stderr)
        return 1

    print(f'error: {len(heads)} Alembic heads: {", ".join(sorted(heads))}', file=sys.stderr)
    print('Merge them with: alembic merge -m "merge" ' + ' '.join(sorted(heads)), file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
