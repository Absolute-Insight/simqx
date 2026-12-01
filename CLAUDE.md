# SIMQX

Proprietary Python backend. Python 3.14, Litestar + msgspec on Granian, async
SQLAlchemy, Alembic, uv.
62 modules under `simqx/`, 52 test modules; no frontend yet (`web/` is planned, not present).

```
simqx/core/       app, container, db, env, errors, logging, migrate, config/, security/
simqx/platform/   identity/ (auth, accounts, groups, grants, permissions, scim/), audit/
simqx/api/        controllers, DI, guards
migrations/       Alembic; alembic.ini is at the REPO ROOT (prepend_sys_path = .)
scripts/          the programme gates CI runs
tests/            testpaths; mirrors the package layout
```

## ENGINEERING.md is binding

[ENGINEERING.md](ENGINEERING.md) is not style guidance — every rule in it is
enforced by CI, and §1/§3 carry legal weight. **Read it before writing code in a
new area.** The rules most likely to catch you out:

- **§1 Clean-room.** No code, function, block or expression may be copied or
  transliterated from the inherited upstream project, in any licence era — nor may
  its database schema, API paths or configuration key names be reproduced.
  Behaviour comes from `docs/requirements/`, which is deliberately free of
  inherited code and names. `PROVENANCE.md` records every subsystem's origin, and
  **a commit that adds or moves a subsystem updates it in the same commit.** The
  similarity scan compares against the committed fingerprint indexes in
  `provenance-index/`, so no upstream checkout is needed to run it. `.provenance/`
  is now only an input to *rebuilding* an index; it stays read-only, and a hook
  blocks the file tools from reading it.
- **§2 No dynamic execution.** No `exec`, `eval`, or `compile` on a string from
  outside this repository, at any privilege level. Extensions run out-of-process.
  (`re.compile` on a literal is fine.)
- **§4 Free-threading-ready from the first commit.** No module-global mutable
  state, no reliance on GIL atomicity, thread-safe caches, explicit thread pools.
  No blocking call on the event loop — sync work goes through `asyncio.to_thread`.
  No CPU-bound work in the web process.
- **§5 Schema.** Declared `ForeignKey` with explicit `ondelete` *and* a mapped
  `relationship()`. Normalised tables. A JSON column needs written justification
  in the model docstring. UUIDv7 primary keys (`uuid.uuid7()`, stdlib in 3.14).
  Exactly one Alembic head, always.
- **§6 Privacy.** Redaction is fail-closed. Audit records carry entity counts
  only, never raw values or message content. A disabled feature returns 404
  *before* a permission check returns 403.
- **§7 Naming.** Package is `simqx`; env vars are `SIMQX_*`. No identifier,
  string, comment, log message or key names the inherited project, outside
  `ENGINEERING.md`, `PROVENANCE.md`, `NOTICE`, and `docs/{specs,plans,requirements}/`.
- **§9 Tests first.** The failing test is written and *seen to fail* before the
  implementation.

## Commands

```bash
uv sync                                   # install (CI does this first)
.venv/bin/pytest                          # full suite; -q, --strict-markers, --strict-config
.venv/bin/ruff format . && .venv/bin/ruff check .
.venv/bin/mypy                            # types; reads pyproject, takes no arguments
.venv/bin/coverage run -m pytest && .venv/bin/coverage report   # 90% floor, branch mode
./scripts/test-free-threading.sh          # the 3.14t run
PYTHONPATH=. .venv/bin/python scripts/check-heads.py   # gates need the repo root on the path
.venv/bin/alembic upgrade head            # run from the repo root, not migrations/
```

Use `/gates` to run all six programme gates before committing, and `/subsystem`
when adding or moving one.

## Gotchas

- **`postgres`-marked tests skip without a database**, and there are 225 of them out of
  572 — a green run is not a full run. They use Docker by default;
  `SIMQX_TEST_DATABASE_URL` points them at an existing PostgreSQL instead (whose tables
  they drop between tests).
- **Moving or renaming the repository directory breaks both virtualenvs.** Console
  scripts carry an absolute shebang and `bin/activate` an absolute `VIRTUAL_ENV`, and
  `uv sync` does not rewrite either for packages it does not reinstall. The symptom is
  `uv run … pytest` failing with `Failed to spawn: pytest / No such file or directory`
  while `.venv-ft/bin/pytest` plainly exists — the missing file is the *interpreter* in
  its shebang. Delete the environment and re-sync; nothing else fixes it.
- **The 3.14t run needs a system libpq** (`apt install libpq5`). `psycopg-binary` has no
  cp314t wheel, so `.venv-ft` gets pure-Python psycopg, which loads `libpq` through
  ctypes. Without it the container tests fail at import — nine failures that look like
  free-threading breakage and are not. GitHub's runner image ships libpq, which is why
  CI never showed this.
- **uv must be ≥ 0.11.7** (`pyproject.toml` `[tool.uv] required-version`). An older
  uv refuses to sync with a version error rather than a dependency error, which
  reads like a lockfile problem and is not one.
- **`PYTHONPATH=.` for the gate scripts.** Running `scripts/check-heads.py` puts
  `scripts/` on `sys.path[0]`, so `import simqx` fails without it. CI avoids this
  via `uv run`, which installs the project.
- **Ruff runs its full ruleset in CI**, not a subset — including `S` (bandit),
  `ASYNC`, `DTZ` (naive datetimes are a bug class here), `B`, `TID`, `N`. A
  `PostToolUse` hook formats and lints each Python file as it is edited so this
  surfaces immediately.
- **`licence_gate.py` verifies `NOTICE`; it rewrites only with `--write`.** When it
  reports staleness, regenerate rather than editing `NOTICE` by hand.
- **`provenance_scan.py` fails when either fingerprint index is missing**, on purpose —
  a misconfigured runner must not silently disable the strongest gate. It needs both
  `provenance-index/upstream-v0.11.0.idx` and `provenance-index/upstream-v0.6.5.idx`,
  which are committed, so an ordinary checkout has them. It no longer reads
  `.provenance/`; only `scripts/provenance_index.py` does, when rebuilding an index.
- **The 3.14t job is `continue-on-error` and manual** (`workflow_dispatch`, like the
  appliance job, to spare hosted minutes). Free-threading regressions never fail the
  build and show only when the lane is dispatched, so §4 relies on review. The
  `free-threading-reviewer` agent covers it.
- **The 3.14t environment builds SQLAlchemy without C extensions** and is not just
  `.venv` on another interpreter. Its cp314t wheel ships extensions that have not
  declared free-threading support, and importing them re-enables the GIL for the
  whole process — the job then passes *under a GIL*, which looks like evidence and
  is not. `scripts/test-free-threading.sh` sets `DISABLE_SQLALCHEMY_CEXT=1` and
  `--no-binary-package sqlalchemy`; `KNOWN_GIL_ENABLERS` in
  `tests/core/test_free_threading.py` is empty because of that, not because
  upstream shipped support.
- **Relative imports across parents are banned** (`flake8-tidy-imports`
  `ban-relative-imports = 'parents'`); `simqx` is first-party for isort. Import
  `datetime as dt`; `from datetime import …` and `from ast import …` are banned.
