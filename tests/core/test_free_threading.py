"""Free-threading readiness, as a ratchet rather than an aspiration.

P0 §4.2 names the binding constraint: importing a C extension that has not
declared free-threading support **silently re-enables the GIL**. Nothing warns you
at runtime except a warning during import, and a warning nobody reads is not a
control.

This test captures which modules re-enable the GIL and compares them against a
declared allowlist. When a dependency ships a free-threading-ready build, this
test fails and tells you to shorten the list; when a *new* dependency quietly
re-enables the GIL, it fails and tells you which one. Either way the answer is
recorded in the repository rather than in someone's memory.
"""

import subprocess
import sys
import sysconfig

import pytest

# Whether this is a free-threaded *build*, which is a property of the interpreter
# and cannot change. `sys._is_gil_enabled()` answers a different question — whether
# the GIL is enabled *right now* — and by the time this module is imported another
# test has usually already imported SQLAlchemy and re-enabled it, so gating on it
# skipped this test precisely when it had something to say.
FREE_THREADED_BUILD = bool(sysconfig.get_config_var('Py_GIL_DISABLED'))

# Modules known to re-enable the GIL, with the reason. Shorten this list as
# upstreams ship free-threading-ready wheels; never lengthen it without a
# deliberate decision recorded here.
#
# Empty, and not because every dependency declared support. SQLAlchemy's cp314t
# wheel still ships C extensions that do not, and importing them re-enabled the GIL
# for the whole run — so this job used to pass *under a GIL*, which reads as
# evidence of free-threading safety while proving none of it. The free-threading
# environment now builds SQLAlchemy without its C extensions
# (`DISABLE_SQLALCHEMY_CEXT=1`, `--no-binary-package sqlalchemy` in
# `scripts/test-free-threading.sh`), which costs some ORM speed in a job that is not
# measuring speed. Take that away and this list grows back.
KNOWN_GIL_ENABLERS: dict[str, str] = {}

_PROBE = """
import warnings

enablers = []
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter('always', RuntimeWarning)
    import simqx.core.app  # noqa: F401

for warning in caught:
    text = str(warning.message)
    if 'global interpreter lock' in text.lower():
        # "...has been enabled to load module 'x.y.z', which has not declared..."
        start = text.find("module '")
        if start != -1:
            enablers.append(text[start + 8 : text.find("'", start + 8)])

print('\\n'.join(sorted(set(enablers))))
"""


@pytest.mark.skipif(not FREE_THREADED_BUILD, reason='meaningful only on a free-threaded build')
def test_only_known_dependencies_re_enable_the_gil() -> None:
    result = subprocess.run(  # noqa: S603
        [sys.executable, '-c', _PROBE],
        capture_output=True,
        text=True,
        check=True,
    )
    observed = {line for line in result.stdout.splitlines() if line}
    unexpected = observed - KNOWN_GIL_ENABLERS.keys()
    resolved = KNOWN_GIL_ENABLERS.keys() - observed

    assert not unexpected, (
        f'New dependencies re-enable the GIL: {sorted(unexpected)}. '
        'Either replace them, or add them to KNOWN_GIL_ENABLERS with the reason.'
    )
    assert not resolved, (
        f'These no longer re-enable the GIL: {sorted(resolved)}. '
        'Remove them from KNOWN_GIL_ENABLERS — the constraint has lifted.'
    )


@pytest.mark.skipif(not FREE_THREADED_BUILD, reason='meaningful only on a free-threaded build')
def test_the_gil_is_still_disabled_once_the_application_is_imported() -> None:
    """The question the allowlist answers indirectly, asked directly.

    Warning text is a proxy: it tells you which module complained, not whether the
    interpreter you are testing under still has its GIL off. Asking the interpreter
    is the assertion that cannot be satisfied by a warning nobody emitted — a
    dependency that re-enables the GIL without warning would pass the allowlist test
    and fail this one.
    """
    result = subprocess.run(
        [sys.executable, '-c', 'import sys; import simqx.core.app; print(sys._is_gil_enabled())'],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == 'False', (
        'The GIL is enabled after importing the application, so this run proves '
        'nothing about free-threading safety. Find what re-enabled it and install '
        'it without C extensions, as the free-threading job does for SQLAlchemy.'
    )


def test_the_application_imports_without_settings() -> None:
    """Importing must never require a configured environment.

    CI generates the OpenAPI schema and runs the free-threading probe with no
    database and no Valkey; if import demanded settings, both would need a
    deployment to exist first.
    """
    result = subprocess.run(
        [sys.executable, '-c', 'import simqx.core.app; print(type(simqx.core.app.app).__name__)'],
        capture_output=True,
        text=True,
        check=True,
        env={'PATH': '/usr/bin:/bin'},
    )
    assert result.stdout.strip() == 'Litestar'
