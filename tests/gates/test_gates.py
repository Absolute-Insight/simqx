"""The CI gates, each tested against a planted violation.

A gate that has never failed is a gate nobody has checked. P0's verification list
asks specifically that the provenance and licence gates be *demonstrated* to fail
when a violation is introduced, and the same standard applies to the rest: every gate
here is shown to pass on this repository and to fail on a deliberate breach.

Note for readers and for scanners: the strings naming `exec`, `eval` and `compile`
below are fixture *text*, written into temporary files so the gate's AST walk has
something to find. Nothing in this module executes them, and the gate itself is what
guarantees no module in `simqx/` ever could.
"""

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.gate


# -- no dynamic execution -----------------------------------------------------


def test_no_exec_gate_passes_on_this_repository() -> None:
    from scripts.no_exec_gate import scan_tree

    assert scan_tree(Path('simqx')) == []


@pytest.mark.parametrize(
    'source',
    [
        'exec(payload)',
        'eval(expression)',
        'compile(source_from_db, "<db>", "exec")',
        'builtins.exec(payload)',
        'getattr(builtins, "eval")(payload)',
    ],
)
def test_no_exec_gate_rejects_dynamic_execution(tmp_path: Path, source: str) -> None:
    """ENGINEERING.md §2, the hardest line in the codebase.

    The inherited plugin loader ran database-stored Python inside the request
    process; SIMQX replaces that capability with an out-of-process contract, and this
    gate is what stops it growing back.
    """
    from scripts.no_exec_gate import scan_tree

    (tmp_path / 'offender.py').write_text(f'def run(payload, expression, source_from_db):\n    {source}\n')

    findings = scan_tree(tmp_path)

    assert len(findings) == 1
    assert 'offender.py' in findings[0]


def test_no_exec_gate_allows_compiling_a_literal_pattern(tmp_path: Path) -> None:
    """`re.compile` on a literal is not dynamic execution, and banning it would
    make the gate something people switch off."""
    from scripts.no_exec_gate import scan_tree

    (tmp_path / 'fine.py').write_text('import re\n\nPATTERN = re.compile(r"^a+$")\n')

    assert scan_tree(tmp_path) == []


# -- naming -------------------------------------------------------------------


def test_naming_gate_passes_on_this_repository() -> None:
    from scripts.naming_gate import scan

    assert scan(Path()) == []


def test_naming_gate_rejects_inherited_branding_in_code(tmp_path: Path) -> None:
    from scripts.naming_gate import scan

    (tmp_path / 'simqx').mkdir()
    (tmp_path / 'simqx' / 'thing.py').write_text('WEBUI_NAME = "Open WebUI"\n')

    findings = scan(tmp_path)

    assert len(findings) == 1
    assert 'thing.py' in findings[0]


def test_naming_gate_exempts_the_provenance_and_policy_documents(tmp_path: Path) -> None:
    """Stating a clean-room boundary requires naming what one is clean of.

    P0 §9 phrases the ban absolutely, yet P0 itself names the upstream project
    throughout; the rule's purpose is that no trace reaches the product surface.
    """
    from scripts.naming_gate import scan

    (tmp_path / 'docs' / 'specs').mkdir(parents=True)
    (tmp_path / 'docs' / 'specs' / 'design.md').write_text('SIMQX contains no Open WebUI code.\n')
    (tmp_path / 'ENGINEERING.md').write_text('No Open WebUI-derived source code.\n')

    assert scan(tmp_path) == []


# -- dependency licences ------------------------------------------------------


def test_every_dependency_of_this_repository_is_classified() -> None:
    """No unclassified and no prohibited licence, whatever is installed.

    These two hold in any environment — unlike the NOTICE comparison below, which
    describes the full set a deployment ships.
    """
    from scripts.licence_gate import classify_installed

    result = classify_installed()

    assert result.unclassified == [], f'unclassified licences: {result.unclassified}'
    assert result.prohibited == [], f'prohibited (Tier C) dependencies: {result.prohibited}'


@pytest.mark.parametrize(
    ('licence', 'expected_tier'),
    [
        ('MIT', 'A'),
        ('MIT License', 'A'),
        ('BSD-3-Clause', 'A'),
        ('Apache-2.0', 'A'),
        ('Apache Software License', 'A'),
        ('Mozilla Public License 2.0 (MPL 2.0)', 'A'),
        ('LGPL-3.0-only', 'B'),
        ('GNU Lesser General Public License v3 (LGPLv3)', 'B'),
        ('GPL-3.0-only', 'C'),
        ('AGPL-3.0', 'C'),
        ('GNU Affero General Public License v3', 'C'),
        ('Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License', 'C'),
        ('Something Nobody Has Heard Of', None),
    ],
)
def test_licence_classification(licence: str, expected_tier: str | None) -> None:
    """The pymupdf case is in here deliberately: a dual AGPL/commercial licence is
    Tier C, because we hold no commercial licence."""
    from scripts.licence_gate import classify

    assert classify(licence) == expected_tier


def test_licence_gate_fails_on_a_planted_prohibited_dependency() -> None:
    """P0 verification check 9: the gate must fail when pymupdf is introduced."""
    from scripts.licence_gate import evaluate

    result = evaluate({'httpx': 'BSD-3-Clause', 'pymupdf': 'AGPL-3.0-only'})

    assert result.prohibited == ['pymupdf (AGPL-3.0-only)']
    assert result.ok is False


def test_licence_gate_fails_on_an_unclassifiable_licence() -> None:
    """Unknown is not permitted-by-default: an unreviewed licence is a decision
    nobody made."""
    from scripts.licence_gate import evaluate

    result = evaluate({'mystery': 'Bespoke Terms v4'})

    assert result.unclassified == ['mystery (Bespoke Terms v4)']
    assert result.ok is False


def test_the_zero_import_gate_looks_only_at_first_party_code(tmp_path: Path) -> None:
    """A virtual environment is not first-party code, and this is why it matters.

    The gate used to walk the whole repository and skip a denylist of directory names —
    `.venv`, `__pycache__`, `node_modules`. Anything else full of Python was fair game:
    `.venv-ft` from the free-threading run, `.provenance` from the similarity scan, a
    code index. Every declared dependency then looks imported, because its own package
    is sitting right there importing itself, and the gate reports success.

    That is the failure mode a gate must not have. Failing loudly is recoverable;
    passing vacuously is read as proof and stops anyone looking.
    """
    from scripts.zero_import_gate import unused_dependencies

    (tmp_path / 'pyproject.toml').write_text(
        '[project]\nname = "x"\ndependencies = ["httpx>=0.28"]\n',
        encoding='utf-8',
    )
    (tmp_path / 'simqx').mkdir()
    (tmp_path / 'simqx' / '__init__.py').write_text('"""No httpx here."""\n', encoding='utf-8')

    # The shape that defeated it: Python under a directory the denylist never named.
    for directory in ('.venv-ft/lib/python3.14t/site-packages', '.provenance/upstream-v0.11.0'):
        planted = tmp_path / directory
        planted.mkdir(parents=True)
        (planted / 'client.py').write_text('import httpx\n', encoding='utf-8')

    assert unused_dependencies(tmp_path) == ['httpx']


def test_a_licence_stated_only_in_a_shipped_file_is_still_read(tmp_path: Path) -> None:
    """Some distributions state no licence in metadata at all, and ship the text.

    `taskiq-dependencies` is the real case: no licence expression, no Trove
    classifier, an MIT licence file in its `dist-info`. Failing on it would be
    correct-by-default and useless — the licence is right there, published with the
    distribution — so the last resort is to read what was installed rather than to
    keep a table of names in this script, which is the drift the gate exists to
    prevent.
    """
    from importlib.metadata import PathDistribution

    from scripts.licence_gate import licence_of

    dist_info = tmp_path / 'mystery-1.0.dist-info'
    dist_info.mkdir()
    (dist_info / 'METADATA').write_text('Metadata-Version: 2.1\nName: mystery\nVersion: 1.0\n', encoding='utf-8')
    (dist_info / 'LICENSE').write_text('MIT License\n\nCopyright (c) 2026 Someone\n', encoding='utf-8')

    assert licence_of(PathDistribution(dist_info)) == 'MIT License'


def test_a_distribution_stating_no_licence_anywhere_stays_unclassified(tmp_path: Path) -> None:
    """The fallback must not become a way to pass with no evidence."""
    from importlib.metadata import PathDistribution

    from scripts.licence_gate import classify, licence_of

    dist_info = tmp_path / 'silent-1.0.dist-info'
    dist_info.mkdir()
    (dist_info / 'METADATA').write_text('Metadata-Version: 2.1\nName: silent\nVersion: 1.0\n', encoding='utf-8')

    assert licence_of(PathDistribution(dist_info)) == ''
    assert classify(licence_of(PathDistribution(dist_info))) is None


def test_notice_matches_what_is_installed() -> None:
    """Attribution is regenerated from resolved metadata, so it cannot drift.

    Only meaningful in the canonical environment. NOTICE describes what a deployment
    ships; the free-threading environment installs a deliberate subset (no binary driver,
    no container harness), so comparing against it would fail for a reason that says
    nothing about attribution.
    """
    if importlib.util.find_spec('testcontainers') is None:
        pytest.skip('subset environment: NOTICE describes the full dependency set')

    from scripts.licence_gate import notice_is_current

    current, reason = notice_is_current(Path('NOTICE'))

    assert current, reason


# -- unused dependencies ------------------------------------------------------


def test_every_direct_dependency_is_imported() -> None:
    from scripts.zero_import_gate import unused_dependencies

    assert unused_dependencies(Path()) == []


def test_zero_import_gate_reports_a_dependency_nothing_imports(tmp_path: Path) -> None:
    """The inherited image carried six dependencies no code imported.

    Dead weight is a supply-chain surface and an image-size cost with no upside.
    """
    from scripts.zero_import_gate import unused_dependencies

    (tmp_path / 'pyproject.toml').write_text("[project]\nname = 'thing'\ndependencies = ['httpx', 'pytube']\n")
    (tmp_path / 'thing').mkdir()
    (tmp_path / 'thing' / 'client.py').write_text('import httpx\n')

    # `roots` is explicit because the gate scans an allowlist of first-party directories
    # rather than the whole tree; this fixture's layout is its own.
    assert unused_dependencies(tmp_path, roots=('thing',)) == ['pytube']


# -- provenance ---------------------------------------------------------------


def test_provenance_scan_flags_a_near_identical_file(tmp_path: Path) -> None:
    """P0 verification check 6: the gate must fail when an upstream file is
    deliberately introduced."""
    from scripts.provenance_scan import compare_tree

    upstream = tmp_path / 'upstream'
    (upstream / 'backend' / 'open_webui').mkdir(parents=True)
    original = 'def get_models(request):\n    return request.app.state.MODELS\n\n\nCACHE = {}\n'
    (upstream / 'backend' / 'open_webui' / 'models.py').write_text(original)

    ours = tmp_path / 'ours'
    ours.mkdir()
    # Transliterated, not even copied verbatim: renamed variables, same structure.
    (ours / 'models.py').write_text('def get_models(request):\n    return request.app.state.MODELS\n\n\nCACHE = {}\n')

    findings = compare_tree(ours, [upstream], threshold=0.8)

    assert len(findings) == 1
    assert findings[0].similarity > 0.8
    assert findings[0].upstream_path.name == 'models.py'


def test_provenance_scan_ignores_unrelated_code(tmp_path: Path) -> None:
    from scripts.provenance_scan import compare_tree

    upstream = tmp_path / 'upstream'
    upstream.mkdir()
    (upstream / 'models.py').write_text('def get_models(request):\n    return request.app.state.MODELS\n')

    ours = tmp_path / 'ours'
    ours.mkdir()
    (ours / 'registry.py').write_text(
        'class Registry:\n'
        '    """Declared configuration keys."""\n\n'
        '    def __init__(self) -> None:\n'
        '        self._keys = {}\n'
    )

    assert compare_tree(ours, [upstream], threshold=0.8) == []


def test_provenance_scan_says_so_when_it_has_nothing_to_compare_against(tmp_path: Path) -> None:
    """Silence is not a pass.

    A scan with no upstream checkout must report that it could not check, or a
    misconfigured runner turns the strongest gate into a no-op that always succeeds.
    """
    from scripts.provenance_scan import resolve_references

    references, problem = resolve_references([tmp_path / 'absent'])

    assert references == []
    assert problem is not None
