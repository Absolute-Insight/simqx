#!/usr/bin/env python
"""Classify every installed dependency's licence, and regenerate NOTICE from it.

ENGINEERING.md §3. SIMQX is proprietary and closed-source, so a dependency's licence
is a product constraint rather than a preference:

Tier A is free to use. Tier B (LGPL) is usable only unmodified and separately
replaceable. Tier C (GPL, AGPL) cannot be linked into the application at all — AGPL's
network clause triggers on deployment, and GPL linkage would oblige SIMQX itself to be
released under those terms. An unclassified licence fails too, because permitted-by-
default is a decision nobody made.

NOTICE is regenerated from the same resolved metadata that this gate reads, so
attribution cannot drift from what is actually installed.
"""

import importlib.metadata as md
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

BEGIN_MARKER: Final = '<!-- BEGIN GENERATED ATTRIBUTIONS -->'
END_MARKER: Final = '<!-- END GENERATED ATTRIBUTIONS -->'

# Order matters: the AGPL and LGPL patterns must be consulted before the bare GPL one,
# or "Lesser General Public License" matches "General Public License" and an LGPL
# dependency is misread as prohibited — while a dual "AGPL or commercial" licence must
# read as Tier C, because we hold no commercial licence.
_PATTERNS: Final = (
    (re.compile(r'affero', re.IGNORECASE), 'C'),
    (re.compile(r'\bAGPL', re.IGNORECASE), 'C'),
    (re.compile(r'lesser general public|\bLGPL', re.IGNORECASE), 'B'),
    (re.compile(r'general public license|\bGPL', re.IGNORECASE), 'C'),
    (re.compile(r'\bMIT\b|MIT License', re.IGNORECASE), 'A'),
    (re.compile(r'\bBSD\b', re.IGNORECASE), 'A'),
    (re.compile(r'apache', re.IGNORECASE), 'A'),
    (re.compile(r'\bISC\b', re.IGNORECASE), 'A'),
    (re.compile(r'\b0BSD\b', re.IGNORECASE), 'A'),
    (re.compile(r'python software foundation|\bPSF\b', re.IGNORECASE), 'A'),
    (re.compile(r'mozilla public|\bMPL\b', re.IGNORECASE), 'A'),
    (re.compile(r'unlicense|public domain|\bCC0\b', re.IGNORECASE), 'A'),
)


def classify(licence: str) -> str | None:
    """The tier a licence string falls into, or None when it is unrecognised."""
    if not licence or not licence.strip():
        return None
    for pattern, tier in _PATTERNS:
        if pattern.search(licence):
            return tier
    return None


@dataclass
class Result:
    tier_a: list[str] = field(default_factory=list)
    tier_b: list[str] = field(default_factory=list)
    prohibited: list[str] = field(default_factory=list)
    unclassified: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.prohibited and not self.unclassified


def evaluate(licences: dict[str, str]) -> Result:
    result = Result()
    for name, licence in sorted(licences.items()):
        label = f'{name} ({licence})'
        match classify(licence):
            case 'A':
                result.tier_a.append(label)
            case 'B':
                result.tier_b.append(label)
            case 'C':
                result.prohibited.append(label)
            case _:
                result.unclassified.append(label)
    return result


#: Conventional names for the licence text a wheel ships in its `dist-info`. Read
#: only when the metadata fields say nothing at all.
_LICENCE_FILES: Final = ('LICENSE', 'LICENCE', 'LICENSE.txt', 'LICENCE.txt', 'COPYING', 'COPYING.txt')


def licence_of(distribution: md.Distribution) -> str:
    """The licence this distribution states, in the order of decreasing directness.

    Metadata is inconsistent across the ecosystem: some distributions state a licence
    expression, others only a Trove classifier, others put the whole licence text in
    the field — and some state nothing at all while shipping the licence file beside
    the metadata. `taskiq-dependencies` is the real example of the last case.

    The shipped file is a last resort rather than a first choice, and it is still
    evidence from the installed distribution. The alternative would be a table of
    package names and licences maintained by hand in this script, which is precisely
    the drift the gate exists to prevent: a name in a table keeps asserting a licence
    long after the version it was checked against.
    """
    expression = (distribution.metadata.get('License-Expression') or '').strip()
    if expression:
        return expression

    classifiers = [
        value.split('::')[-1].strip()
        for value in distribution.metadata.get_all('Classifier') or []
        if value.startswith('License ::')
    ]
    if classifiers:
        return ' / '.join(classifiers)

    field_value = (distribution.metadata.get('License') or '').strip()
    if field_value:
        # A licence field containing the full text is useless for display; keep the
        # first line, which is conventionally the name.
        return field_value.splitlines()[0][:120]

    declared_files = [entry.strip() for entry in distribution.metadata.get_all('License-File') or []]
    for candidate in (*declared_files, *_LICENCE_FILES):
        for relative in (candidate, f'licenses/{candidate}'):
            try:
                text = distribution.read_text(relative)
            except OSError, ValueError:
                continue
            if text and (first := next((line.strip() for line in text.splitlines() if line.strip()), '')):
                return first[:120]

    return ''


def installed_licences() -> dict[str, str]:
    """Licence per installed distribution, from what that distribution states."""
    licences: dict[str, str] = {}

    for distribution in md.distributions():
        name = distribution.metadata['Name']
        if not name or name == 'simqx':
            continue
        licences[name] = licence_of(distribution)

    return licences


def classify_installed() -> Result:
    return evaluate(installed_licences())


def render_attributions(licences: dict[str, str]) -> str:
    lines = [
        'The following third-party components are installed, with their licences as',
        'resolved from package metadata:',
        '',
    ]
    for name, licence in sorted(licences.items(), key=lambda item: item[0].lower()):
        lines.append(f'- {name} — {licence or "licence not stated in metadata"}')
    return '\n'.join(lines)


def notice_is_current(path: Path) -> tuple[bool, str]:
    """Whether NOTICE's generated section matches what is installed."""
    text = path.read_text(encoding='utf-8')
    if BEGIN_MARKER not in text or END_MARKER not in text:
        return False, f'{path} is missing the generated-section markers'

    current = text.split(BEGIN_MARKER, 1)[1].split(END_MARKER, 1)[0].strip()
    expected = render_attributions(installed_licences()).strip()

    if current != expected:
        return False, f'{path} does not match installed metadata; run scripts/licence_gate.py --write'
    return True, 'up to date'


def write_notice(path: Path) -> None:
    text = path.read_text(encoding='utf-8')
    head, _, rest = text.partition(BEGIN_MARKER)
    _, _, tail = rest.partition(END_MARKER)
    body = render_attributions(installed_licences())
    path.write_text(f'{head}{BEGIN_MARKER}\n\n{body}\n\n{END_MARKER}{tail}', encoding='utf-8')


def main() -> int:
    notice = Path('NOTICE')
    result = classify_installed()

    if '--write' in sys.argv:
        write_notice(notice)
        print(f'ok: wrote {len(installed_licences())} attributions to {notice}')

    print(f'Tier A: {len(result.tier_a)}   Tier B: {len(result.tier_b)}')
    for label in result.tier_b:
        print(f'  Tier B (LGPL — must stay unmodified and replaceable): {label}')

    failed = False
    for label in result.prohibited:
        print(f'PROHIBITED (Tier C — cannot be linked into a proprietary product): {label}', file=sys.stderr)
        failed = True
    for label in result.unclassified:
        print(f'UNCLASSIFIED (review and add a pattern, or remove it): {label}', file=sys.stderr)
        failed = True

    if '--write' not in sys.argv:
        current, reason = notice_is_current(notice)
        if not current:
            print(f'NOTICE is stale: {reason}', file=sys.stderr)
            failed = True

    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
