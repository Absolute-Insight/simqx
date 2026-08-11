#!/usr/bin/env python
"""Build a fingerprint index of an upstream reference, so the scan needs no checkout.

ENGINEERING.md §1 requires that every commit be compared against upstream, in every
licence era. Doing that from cloned source has three costs the index removes:

**Possession.** A checkout is upstream source sitting in the working tree. It cannot be
committed without putting that source into SIMQX's own history, which converts "we never
held their code" into "here is the commit that added it" — and §1's value is that an
outsider can check the boundary. This artefact holds hashes and counts. Nothing in it can
be rendered back into source, so it is safe to commit, and once committed the gate has
nothing left to fetch.

**Contamination.** `guard_clean_room.py` blocks the agent's file tools from `.provenance/`
but cannot block Bash, and an extracted tree is readable by anything. An index is not
readable as implementation by anyone, tooling included.

**Availability.** A gate that depends on a network clone cannot run offline, in a cloud
session, or on a runner whose fetch step was misconfigured — and the last of those is how
the strongest check in the repository turns into a step that always succeeds.

The fingerprint is exact, not approximate. Similarity is computed by
`difflib.SequenceMatcher`, which only ever tests elements for equality, so replacing each
normalised line with a symbol id preserves the ratio a source comparison would produce.
`tests/gates/test_gates.py` asserts that equivalence rather than trusting it.

Interning is what makes the artefact small: normalised AST lines repeat heavily — under
5% of them are distinct — so the index stores each distinct line's digest once and spends
a varint per occurrence. A reference of a quarter-million source lines compresses to
about half a megabyte.

Usage, once per reference, on a machine that has the checkout or an archive of it:

    PYTHONPATH=. python scripts/provenance_index.py \
        --reference .provenance/upstream-v0.11.0 \
        --tag upstream-v0.11.0

An archive works in place of a directory and is never extracted — members are streamed,
so no upstream file is written to disk at any point.
"""

import argparse
import ast
import gzip
import hashlib
import io
import json
import re
import sys
import tarfile
import warnings
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

#: Format marker. Bump `FORMAT_VERSION` and this together if the layout ever changes;
#: `read_index` refuses anything it does not recognise rather than misreading it.
MAGIC: Final = b'SQXPIDX1'
FORMAT_VERSION: Final = 1

#: 64 bits per distinct normalised line. Collisions only matter within a compared pair,
#: where a spurious equality moves the ratio by about 2/(len(a)+len(b)) — far below the
#: threshold at this digest size.
DIGEST_BYTES: Final = 8
ALGORITHM: Final = 'blake2b-8/ast-dump-line'

INDEX_SUFFIX: Final = '.idx'
#: Where built indexes live. Committed, unlike `.provenance/`.
INDEX_DIRECTORY: Final = 'provenance-index'

#: A line of ours that the reference's symbol table does not contain. Distinct from every
#: real id, so it can never match anything upstream — which is exactly right, because a
#: line absent from the table is a line the reference does not have.
UNKNOWN: Final = -1

#: What replaces an inherited name in a stored path (§7). Redacted rather than dropped, so
#: a finding still says which upstream file it resembles.
REDACTED: Final = '~'


@dataclass(frozen=True, slots=True)
class IndexedFile:
    """One upstream file, as a redacted path and a sequence of symbol ids."""

    path: str
    symbols: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Index:
    """Every comparable file in one upstream reference.

    ``table`` maps a normalised line's digest to its symbol id, and exists so *our* lines
    can be mapped into the same id space at scan time.
    """

    tag: str
    table: Mapping[bytes, int]
    files: tuple[IndexedFile, ...]


def forbidden_pattern() -> re.Pattern[str]:
    """The naming gate's own pattern, so this redaction cannot drift from the rule.

    Imported rather than restated: a second copy of the expression would be a second
    thing to keep in step, and writing it here would also put the inherited name in a
    file the naming gate scans.
    """
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from scripts.naming_gate import FORBIDDEN

    return FORBIDDEN


def normalise(source: str) -> list[str]:
    """Reduce source to structure, so cosmetic differences do not hide a copy.

    Comments, docstrings, blank lines and string contents go; the shape of the code is
    what survives transliteration, and the shape is what this compares.
    """
    try:
        # Upstream code raises deprecation and syntax warnings under a modern
        # interpreter; they are not our problem and they bury the result.
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            tree = ast.parse(source)
    except SyntaxError:
        return [line.strip() for line in source.splitlines() if line.strip()]

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            node.value = ''

    dumped = ast.dump(tree, annotate_fields=False, indent=1)
    return [line.strip() for line in dumped.splitlines() if line.strip()]


def digest_of(line: str) -> bytes:
    return hashlib.blake2b(line.encode('utf-8'), digest_size=DIGEST_BYTES).digest()


def symbolise(lines: Sequence[str], table: Mapping[bytes, int]) -> tuple[int, ...]:
    """Map normalised lines into a reference's symbol space.

    Every unmapped line becomes the same `UNKNOWN`, which is safe: the comparison scores
    matches between our sequence and the reference's, and `UNKNOWN` appears in neither
    the reference nor the ids it assigns.
    """
    return tuple(table.get(digest_of(line), UNKNOWN) for line in lines)


def _python_sources(reference: Path) -> Iterator[tuple[str, str]]:
    """`(path relative to the reference, source text)` for every Python file in it.

    A directory is walked; anything else is opened as an archive and *streamed*. Members
    are read into memory and discarded, never extracted, so a packed reference leaves no
    upstream file on disk.
    """
    if reference.is_dir():
        for path in sorted(reference.rglob('*.py')):
            if '__pycache__' in path.parts:
                continue
            try:
                yield path.relative_to(reference).as_posix(), path.read_text(encoding='utf-8')
            except UnicodeDecodeError, OSError:
                continue
        return

    with tarfile.open(reference) as archive:
        for member in archive:
            if not member.isfile() or not member.name.endswith('.py') or '__pycache__' in member.name:
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            try:
                yield member.name, handle.read().decode('utf-8')
            except UnicodeDecodeError:
                continue


def build_index(reference: Path, *, tag: str) -> Index:
    """Fingerprint every comparable Python file in a reference checkout or archive."""
    forbidden = forbidden_pattern()
    table: dict[bytes, int] = {}
    files: list[IndexedFile] = []

    for path, source in _python_sources(reference):
        lines = normalise(source)
        if not lines:
            continue

        symbols = []
        for line in lines:
            digest = digest_of(line)
            symbol = table.get(digest)
            if symbol is None:
                symbol = len(table)
                table[digest] = symbol
            symbols.append(symbol)

        files.append(IndexedFile(path=forbidden.sub(REDACTED, path), symbols=tuple(symbols)))

    return Index(tag=tag, table=table, files=tuple(files))


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        septet = value & 0x7F
        value >>= 7
        out.append(septet | 0x80 if value else septet)
        if not value:
            return bytes(out)


def _read_varint(stream: io.BytesIO) -> int:
    value = shift = 0
    while True:
        chunk = stream.read(1)
        if not chunk:
            raise ValueError('index truncated while reading a varint')
        septet = chunk[0]
        value |= (septet & 0x7F) << shift
        if not septet & 0x80:
            return value
        shift += 7


def write_index(index: Index, destination: Path) -> None:
    """Serialise an index. Deterministic, so re-running produces an identical artefact."""
    payload = io.BytesIO()
    payload.write(MAGIC)

    header = json.dumps(
        {
            'version': FORMAT_VERSION,
            'tag': index.tag,
            'algorithm': ALGORITHM,
            'symbols': len(index.table),
            'files': len(index.files),
        },
        sort_keys=True,
    ).encode('utf-8')
    payload.write(_varint(len(header)))
    payload.write(header)

    for digest, _ in sorted(index.table.items(), key=lambda item: item[1]):
        payload.write(digest)

    for entry in index.files:
        encoded = entry.path.encode('utf-8')
        payload.write(_varint(len(encoded)))
        payload.write(encoded)
        payload.write(_varint(len(entry.symbols)))
        for symbol in entry.symbols:
            payload.write(_varint(symbol))

    destination.parent.mkdir(parents=True, exist_ok=True)
    # mtime=0: the artefact is committed, so the same input must give the same bytes.
    destination.write_bytes(gzip.compress(payload.getvalue(), 9, mtime=0))


def read_index(path: Path) -> Index:
    """Load a committed index, refusing anything this build does not understand."""
    stream = io.BytesIO(gzip.decompress(path.read_bytes()))

    if stream.read(len(MAGIC)) != MAGIC:
        raise ValueError(f'{path} is not a provenance index')

    header = json.loads(stream.read(_read_varint(stream)).decode('utf-8'))
    if header.get('version') != FORMAT_VERSION or header.get('algorithm') != ALGORITHM:
        raise ValueError(
            f'{path} was built by a different index format '
            f'(version {header.get("version")!r}, algorithm {header.get("algorithm")!r}); rebuild it'
        )

    table: dict[bytes, int] = {}
    for symbol in range(header['symbols']):
        digest = stream.read(DIGEST_BYTES)
        if len(digest) != DIGEST_BYTES:
            raise ValueError(f'{path} is truncated in its symbol table')
        table[digest] = symbol

    files = []
    for _ in range(header['files']):
        stored = stream.read(_read_varint(stream)).decode('utf-8')
        # Read the count before the symbols, and in statements rather than a comprehension:
        # a generator expression would leave the ordering of these reads to evaluation
        # semantics, which is not something a file format should depend on.
        count = _read_varint(stream)
        symbols = tuple([_read_varint(stream) for _ in range(count)])
        files.append(IndexedFile(path=stored, symbols=symbols))

    return Index(tag=header['tag'], table=table, files=tuple(files))


def index_path(tag: str, directory: Path | None = None) -> Path:
    return (directory or Path(INDEX_DIRECTORY)) / f'{tag}{INDEX_SUFFIX}'


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--reference', required=True, type=Path, help='checkout directory or archive to fingerprint')
    parser.add_argument('--tag', required=True, help='reference name, e.g. upstream-v0.11.0')
    parser.add_argument('--out', type=Path, default=None, help=f'destination (default: {INDEX_DIRECTORY}/<tag>.idx)')
    arguments = parser.parse_args(argv)

    if not arguments.reference.exists():
        print(f'reference not found: {arguments.reference}', file=sys.stderr)
        return 1

    index = build_index(arguments.reference, tag=arguments.tag)
    if not index.files:
        print(f'no Python files found in {arguments.reference}', file=sys.stderr)
        return 1

    destination = arguments.out or index_path(arguments.tag)
    write_index(index, destination)

    lines = sum(len(entry.symbols) for entry in index.files)
    size = destination.stat().st_size
    print(
        f'ok: {destination} — {len(index.files)} files, {lines:,} normalised lines, '
        f'{len(index.table):,} distinct ({size / 1e6:.2f} MB)'
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
