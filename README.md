# SIMQX

An independent, proprietary enterprise AI platform. Private repository.

SIMQX is not a fork. It shares no code with Open WebUI and no history with SIM,
which continues to run unchanged and is not a migration source. Read
[`ENGINEERING.md`](ENGINEERING.md) before your first commit — its rules are
enforced in CI, not by convention.

## Status

**P1 — Core runtime & identity is complete** (`v0.1.0`): the walking skeleton serves
authenticated requests under Granian with multiple workers, with password and single-sign-on
authentication, SCIM provisioning, permission resolution, the platform access-grant filter, and
a queryable audit trail. Evidence for every exit check is in
[`docs/verification/p1.md`](docs/verification/p1.md).

**P2 — Platform services is in progress**, against
[its per-task plan](docs/plans/2026-08-04-simqx-p2-platform-services-plan.md). Landed so far: the
shared-state client with cross-worker configuration invalidation, one outbound HTTP client, the
endpoint-locality classifier the force-local policies will stand on, and the task tier (broker,
declaration registry, io-worker entrypoint). See [`docs/plans/`](docs/plans/) for the programme
plan and [`docs/specs/`](docs/specs/) for the design of each sub-project.

## Architecture in one paragraph

Litestar + msgspec served by Granian; async SQLAlchemy 2.0 with Alembic over
PostgreSQL (with pgvector) as the single source of truth, strictly normalised —
messages are rows, foreign keys are real; Valkey for shared state; Taskiq workers
for background work with a separate ml-worker owning every CPU- and GPU-bound
workload; a transactional outbox projecting a Neo4j read model for graph
queries; MCP servers and out-of-process SIMQX Hooks for all extensibility; a
SvelteKit 5 frontend. Web nodes are stateless.

## Requirements

- Python 3.14 (3.14t also, to run the free-threading suite)
- PostgreSQL 17+ with pgvector
- Valkey 8+ (Redis-compatible on the wire; `redis://` URLs are accepted)
- `uv` 0.11.7 or newer

## Development

```bash
uv sync                                  # create the environment
uv run pytest                            # test suite
uv run pytest -m 'not postgres'          # skip tests needing a live database
uv run ruff format . && uv run ruff check .
uv run granian --interface asgi simqx.core.app:app --reload   # dev server
uv run taskiq worker simqx.worker:broker                      # io-worker
```

The io-worker runs from the same image as the web process and consumes the same
queue: orchestration work — webhook delivery, the outbox relay, scheduled sweeps —
and never CPU-bound work, which belongs to the ml-worker. Without `SIMQX_VALKEY_URL`
there is no shared queue, so background work runs in the process that queued it and
a crash loses it; that is why more than one worker without Valkey is refused
outright.

The database-backed tests need a real PostgreSQL. They start one through Docker by
default; where there is no daemon — a sandbox, a CI runner that provides the database as
a service, a machine that already runs one — point them at it instead:

```bash
SIMQX_TEST_DATABASE_URL='postgresql+psycopg://simqx@127.0.0.1:5432/simqx_test' uv run pytest
```

**Every table in that database is dropped between tests.** Give it one that exists for
this and nothing else. Without either, those tests skip — which keeps an offline run fast,
and is also how a suite comes to report itself green while proving nothing about the schema.

Free-threading parity, which CI also runs:

```bash
./scripts/test-free-threading.sh
```

Use the script rather than `uv run --python 3.14t` directly: the latter rebuilds
`.venv` with the free-threaded interpreter, and the next ordinary `uv run` then
fails because `psycopg-binary` publishes no cp314t wheel. The script keeps that
environment in `.venv-ft/` and skips the database-backed tests, which need the
driver the free-threaded build cannot install. The GIL build is the blocking gate;
this one proves the pure-Python code is free-threading-safe, and
`tests/core/test_free_threading.py` fails if any dependency other than the ones
already recorded re-enables the GIL — and asserts the GIL is genuinely still off,
which is why that environment builds SQLAlchemy without its C extensions.

## Gates

CI enforces the rules in [`ENGINEERING.md`](ENGINEERING.md); each gate is also
runnable on its own, and each has a test proving it fails on a planted violation:

```bash
uv run python scripts/check-heads.py        # exactly one migration head
uv run python scripts/no_exec_gate.py       # no dynamic execution of runtime code
uv run python scripts/naming_gate.py        # no inherited branding on the product
uv run python scripts/zero_import_gate.py   # no unimported dependencies
uv run python scripts/licence_gate.py       # licence tiers, and NOTICE is current
uv run python scripts/provenance_scan.py    # no resemblance to upstream code
uv run python scripts/licence_gate.py --write   # regenerate NOTICE
```

The provenance scan needs upstream checkouts under `.provenance/` (or
`SIMQX_UPSTREAM_PATHS`); it **fails** without them rather than passing, because a
scan with nothing to compare against is not a clean result.

## Layout

```
simqx/
  core/       app factory, environment, config registry, DI, logging, errors,
              security primitives (hashing, tokens, crypto)
  platform/   identity · audit — and, as later sub-projects land: storage,
              events + outbox, realtime, tasks, graph, privacy, inference,
              extensions (MCP + Hooks), observability
  api/        router assembly only; this stays small on purpose
migrations/   Alembic; exactly one head, applied under an advisory lock
docs/
  specs/        approved designs, P0 through P8
  plans/        implementation plans
  requirements/ behavioural requirements extracted from SIM — the clean-room
                input for every fresh-authored subsystem
  verification/ per-sub-project exit evidence
tests/        mirrors the package
```

## Licence

Proprietary — see [`LICENSE`](LICENSE). Third-party attributions are in
[`NOTICE`](NOTICE), regenerated from resolved dependency metadata on every build.
