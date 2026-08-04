#!/usr/bin/env python
"""Compare this repository against upstream checkouts, and fail on resemblance.

ENGINEERING.md §1, enforced rather than trusted. The clean-room boundary is the reason
SIMQX exists, and intent is not a control: this scan compares each of our files against
every upstream file it could plausibly have come from and fails when the similarity
crosses the threshold.

Comparison is structural, not textual. Comments, docstrings, blank lines and string
contents are stripped before comparing, so renaming variables and rewriting comments —
transliteration rather than copying — does not evade it.

**Silence is not a pass.** With no upstream checkout available the scan reports that it
could not check and fails, because a misconfigured runner would otherwise turn the
strongest gate in the repository into a step that always succeeds.
"""

import ast
import difflib
import os
import sys
import warnings
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Final

#: Above this, a file needs written justification in the pull request.
DEFAULT_THRESHOLD: Final = 0.75
#: Files this short cannot be meaningfully compared: a handful of imports and an
#: `__all__` resemble each other in every codebase.
MIN_SIGNIFICANT_LINES: Final = 12

#: Where upstream checkouts are expected. CI clones them; a developer may set
#: SIMQX_UPSTREAM_PATHS instead.
DEFAULT_REFERENCES: Final = ('.provenance/upstream-v0.11.0', '.provenance/upstream-v0.6.5')


@dataclass(frozen=True)
class Finding:
    our_path: Path
    upstream_path: Path
    similarity: float

    def __str__(self) -> str:
        return f'{self.our_path}: {self.similarity:.0%} similar to {self.upstream_path}'


def normalise(source: str) -> list[str]:
    """Reduce source to structure, so cosmetic differences do not hide a copy."""
    try:
        # Upstream code raises deprecation and syntax warnings under a modern
        # interpreter; they are not our problem and they bury the result.
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            tree = ast.parse(source)
    except SyntaxError:
        return [line.strip() for line in source.splitlines() if line.strip()]

    # Docstrings and string contents carry the comments and messages an author would
    # naturally rewrite; the shape of the code is what survives transliteration.
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            node.value = ''

    dumped = ast.dump(tree, annotate_fields=False, indent=1)
    return [line.strip() for line in dumped.splitlines() if line.strip()]


@lru_cache(maxsize=4096)
def _normalised_file(path: Path) -> tuple[str, ...]:
    """Normalise a file once.

    Every one of our files is compared against every upstream file, so normalising
    inside the comparison meant re-parsing the whole upstream tree once per file of
    ours — the difference between two minutes and a few seconds.
    """
    try:
        return tuple(normalise(path.read_text(encoding='utf-8')))
    except UnicodeDecodeError, OSError:
        return ()


def similarity(ours: str, theirs: str) -> float:
    mine, yours = normalise(ours), normalise(theirs)
    return _ratio(tuple(mine), tuple(yours))


def _ratio(mine: tuple[str, ...], yours: tuple[str, ...]) -> float:
    if len(mine) < MIN_SIGNIFICANT_LINES or len(yours) < MIN_SIGNIFICANT_LINES:
        return 0.0
    # A file cannot closely resemble one of a very different size, and checking that
    # first skips the expensive comparison for most pairs.
    shorter, longer = sorted((len(mine), len(yours)))
    if longer and shorter / longer < DEFAULT_THRESHOLD:
        return 0.0
    return difflib.SequenceMatcher(None, mine, yours).ratio()


def resolve_references(candidates: list[Path]) -> tuple[list[Path], str | None]:
    """The upstream checkouts that exist, and a complaint if none do."""
    present = [path for path in candidates if path.exists()]
    if present:
        return present, None
    listed = ', '.join(str(path) for path in candidates)
    return [], (
        f'No upstream checkout found (looked in: {listed}). The provenance scan cannot '
        'verify anything, which is a failure and not a pass — clone the upstream '
        'references or set SIMQX_UPSTREAM_PATHS.'
    )


def compare_tree(ours: Path, references: list[Path], *, threshold: float = DEFAULT_THRESHOLD) -> list[Finding]:
    upstream_files = [
        path for reference in references for path in reference.rglob('*.py') if '__pycache__' not in path.parts
    ]

    findings: list[Finding] = []
    for our_path in sorted(ours.rglob('*.py')):
        if any(part in {'__pycache__', '.venv'} for part in our_path.parts):
            continue
        ours_normalised = _normalised_file(our_path)
        if not ours_normalised:
            continue

        best: Finding | None = None
        for upstream_path in upstream_files:
            score = _ratio(ours_normalised, _normalised_file(upstream_path))
            if score >= threshold and (best is None or score > best.similarity):
                best = Finding(our_path=our_path, upstream_path=upstream_path, similarity=score)

        if best is not None:
            findings.append(best)

    return findings


def main() -> int:
    configured = os.environ.get('SIMQX_UPSTREAM_PATHS', '')
    candidates = [Path(part) for part in configured.split(os.pathsep) if part] or [
        Path(path) for path in DEFAULT_REFERENCES
    ]

    references, problem = resolve_references(candidates)
    if problem is not None:
        print(problem, file=sys.stderr)
        return 1

    findings = compare_tree(Path('simqx'), references)

    if findings:
        print('Files resemble upstream code (ENGINEERING.md §1):', file=sys.stderr)
        for finding in findings:
            print(f'  {finding}', file=sys.stderr)
        print(
            'Rewrite from the behavioural requirements, or record written justification in the pull request.',
            file=sys.stderr,
        )
        return 1

    print(f'ok: no resemblance above {DEFAULT_THRESHOLD:.0%} against {len(references)} upstream checkout(s)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
