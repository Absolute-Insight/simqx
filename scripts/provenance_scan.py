#!/usr/bin/env python
"""Compare this repository against upstream fingerprints, and fail on resemblance.

ENGINEERING.md §1, enforced rather than trusted. The clean-room boundary is the reason
SIMQX exists, and intent is not a control: this scan compares each of our files against
every upstream file it could plausibly have come from and fails when the similarity
crosses the threshold.

Comparison is structural, not textual. Comments, docstrings, blank lines and string
contents are stripped before comparing, so renaming variables and rewriting comments —
transliteration rather than copying — does not evade it.

What it compares against is a committed fingerprint index per licence era, not a checkout;
`provenance_index.py` explains why, and builds them. The practical consequence here is
that this gate needs nothing but the repository: no clone, no network, no fetch step to
misconfigure.

**Silence is not a pass.** Every expected index must be present. One missing era fails the
run, because §1 forbids derivation from upstream in *any* licence era and each era is a
separate index — checking one of two and reporting `ok` is the failure mode that reads as
proof and stops anyone looking.
"""

import difflib
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from scripts.provenance_index import INDEX_SUFFIX, Index, index_path, normalise, read_index, symbolise

#: Above this, a file needs written justification in the pull request.
DEFAULT_THRESHOLD: Final = 0.75
#: Files this short cannot be meaningfully compared: a handful of imports and an
#: `__all__` resemble each other in every codebase.
MIN_SIGNIFICANT_LINES: Final = 12

#: One index per licence era. Both are required — see the module docstring.
DEFAULT_REFERENCES: Final = ('upstream-v0.11.0', 'upstream-v0.6.5')


@dataclass(frozen=True)
class Finding:
    our_path: Path
    reference: str
    upstream_path: str
    similarity: float

    def __str__(self) -> str:
        return f'{self.our_path}: {self.similarity:.0%} similar to {self.reference} {self.upstream_path}'


def _length_floor(threshold: float) -> float:
    """The smallest length ratio that could still reach `threshold`.

    A pair of very different sizes cannot resemble each other, and skipping those without
    comparing them is most of this gate's speed. The bound has to be the real one, though:
    matches are capped by the shorter sequence, so for lengths `s <= l` the ratio cannot
    exceed `2s/(s+l)`, which gives `s/l >= t/(2-t)`. Using `t` itself — as this did
    originally — discards pairs that could score up to `2t/(1+t)`, which at the 0.75
    threshold means silently skipping anything up to 86% similar.
    """
    return threshold / (2 - threshold)


def _ratio(mine: tuple[int, ...], theirs: tuple[int, ...], *, threshold: float) -> float:
    if len(mine) < MIN_SIGNIFICANT_LINES or len(theirs) < MIN_SIGNIFICANT_LINES:
        return 0.0
    shorter, longer = sorted((len(mine), len(theirs)))
    if longer and shorter / longer < _length_floor(threshold):
        return 0.0
    return difflib.SequenceMatcher(None, mine, theirs).ratio()


def resolve_indexes(candidates: list[Path]) -> tuple[list[Index], str | None]:
    """Every expected index, or a complaint naming the ones that are not there.

    Partial availability is a failure, not a partial pass. The earlier version of this
    returned whatever it found and reported success, so a repository holding one of two
    references scanned half the surface and printed `ok`.
    """
    if not candidates:
        return [], 'No upstream reference configured, so the provenance scan cannot verify anything.'

    missing = [path for path in candidates if not path.is_file()]
    if missing:
        listed = ', '.join(path.stem for path in missing)
        return [], (
            f'Missing upstream fingerprint index: {listed}. The provenance scan cannot verify '
            'that era, which is a failure and not a pass — build it with '
            'scripts/provenance_index.py (see its module docstring) and commit the result.'
        )

    return [read_index(path) for path in candidates], None


def compare_tree(ours: Path, indexes: list[Index], *, threshold: float = DEFAULT_THRESHOLD) -> list[Finding]:
    """The closest upstream match for each of our files, where one crosses the threshold."""
    findings: list[Finding] = []

    for our_path in sorted(ours.rglob('*.py')):
        if any(part in {'__pycache__', '.venv'} for part in our_path.parts):
            continue
        try:
            lines = normalise(our_path.read_text(encoding='utf-8'))
        except UnicodeDecodeError, OSError:
            continue
        if len(lines) < MIN_SIGNIFICANT_LINES:
            continue

        best: Finding | None = None
        for index in indexes:
            # Mapped once per index rather than per upstream file: the table is what makes
            # a line comparable, and it is the same table for every file in the index.
            mine = symbolise(lines, index.table)
            for entry in index.files:
                score = _ratio(mine, entry.symbols, threshold=threshold)
                if score >= threshold and (best is None or score > best.similarity):
                    best = Finding(
                        our_path=our_path,
                        reference=index.tag,
                        upstream_path=entry.path,
                        similarity=score,
                    )

        if best is not None:
            findings.append(best)

    return findings


def configured_indexes() -> list[Path]:
    """Where to look. `SIMQX_PROVENANCE_INDEXES` overrides, for a rebuild in progress."""
    configured = os.environ.get('SIMQX_PROVENANCE_INDEXES', '')
    if configured:
        return [Path(part) for part in configured.split(os.pathsep) if part]
    return [index_path(tag) for tag in DEFAULT_REFERENCES]


def main() -> int:
    candidates = configured_indexes()
    indexes, problem = resolve_indexes(candidates)
    if problem is not None:
        print(problem, file=sys.stderr)
        return 1

    findings = compare_tree(Path('simqx'), indexes)

    if findings:
        print('Files resemble upstream code (ENGINEERING.md §1):', file=sys.stderr)
        for finding in findings:
            print(f'  {finding}', file=sys.stderr)
        print(
            'Rewrite from the behavioural requirements, or record written justification in the pull request.',
            file=sys.stderr,
        )
        return 1

    compared = sum(len(index.files) for index in indexes)
    print(
        f'ok: no resemblance above {DEFAULT_THRESHOLD:.0%} against {len(indexes)} '
        f'upstream reference(s), {compared} files'
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())


__all__ = [
    'DEFAULT_REFERENCES',
    'DEFAULT_THRESHOLD',
    'INDEX_SUFFIX',
    'Finding',
    'compare_tree',
    'configured_indexes',
    'resolve_indexes',
]
