# SIMQX

An enterprise AI platform backend, built clean-room and largely by AI coding agents
under human direction, with every engineering rule enforced by CI rather than by
convention.

> **Status: archived.** Work stopped on 2026-12-01 when the product moved to a
> successor project. `main` is green and tagged `v0.2.0`. The code, tests, gates and
> agent setup are published as a record of how the work was run, not as a product
> to deploy.

## Why this repository is worth reading

SIMQX was a ground-up rewrite of an earlier platform with one hard constraint: it had
to be demonstrably independent of the open-source codebase the earlier platform was
built on. That turned engineering discipline into a legal requirement, so the rules
are written down once and enforced mechanically:

- **[`ENGINEERING.md`](ENGINEERING.md)**: the binding rules. Each one is numbered,
  states its reason and names the gate that enforces it.
- **[`CLAUDE.md`](CLAUDE.md)**: the operating instructions the coding agents work
  from: layout, commands, the rules most likely to catch an agent out, and known
  gotchas.
- **[`docs/ENGINEERING_SYSTEM.md`](docs/ENGINEERING_SYSTEM.md)**: the whole system
  generalised for reuse: binding rules, fail-closed gates, agent hooks and review
  agents.
- **[`PROVENANCE.md`](PROVENANCE.md)**: a per-subsystem ledger of where every piece of
  code came from, kept current in the same commit that adds it.

## The rules CI enforces

| Rule | Gate |
| ---- | ---- |
| Clean-room boundary: no resemblance to the upstream codebase | `scripts/provenance_scan.py` against committed fingerprint indexes in `provenance-index/` |
| No dynamic execution of runtime-sourced code | `scripts/no_exec_gate.py` |
| Dependency licences by tier (no GPL/AGPL; LGPL only unmodified), and `NOTICE` matches what is installed | `scripts/licence_gate.py` |
| Every declared dependency is imported | `scripts/zero_import_gate.py` |
| No inherited branding on the product surface | `scripts/naming_gate.py` |
| Exactly one migration head, applied under an advisory lock, and upgrades from empty | `scripts/check-heads.py` and the migrations job |
| Coverage floor just under the measured figure (90% against 91%, branch mode) | pytest-cov in CI |
| Format, lint and strict types | ruff and mypy |
| Rust supply chain: advisories, licences and sources | `cargo deny` |
| Reproducible appliance image | `scripts/repro_check.sh`, which must trip on a planted non-deterministic canary |

Every gate **fails closed**: each has a test in `tests/gates/test_gates.py` that plants
a violation and asserts the gate fails, and a gate with nothing to compare against
fails rather than passes.

## What was built

- **P1, core runtime and identity (complete, `v0.1.0`)**: a walking skeleton serving
  authenticated requests under Granian with multiple workers; password and OIDC
  sign-in, SCIM provisioning, permission resolution, an access-grant filter and a
  queryable audit trail. Exit evidence is in
  [`docs/verification/p1.md`](docs/verification/p1.md).
- **P2, platform services (partial)**: shared-state client with cross-worker
  configuration invalidation, one outbound HTTP client, an endpoint-locality (SSRF)
  classifier with a large URL-parsing trick corpus, the task tier, an event catalog
  with a sanitizing envelope, and filtered, targeted webhooks.
- **S1, sealed appliance (partial, `v0.2.0`)**: an offline Ed25519 licence core in
  Rust (`crates/licence`, `crates/envelope`) with an expiry ladder that ends in a
  read-only floor rather than a brick, and a signed A/B update with rollback on a
  reproducible NixOS image, proven by VM tests (`nix/tests/`). A TPM measured-boot
  and full-disk-encryption plan is written but was not started.

Designs and plans are in [`docs/specs/`](docs/specs/),
[`docs/superpowers/`](docs/superpowers/) and [`docs/plans/`](docs/plans/).

## Architecture in one paragraph

Litestar + msgspec served by Granian; async SQLAlchemy 2.0 with Alembic over
PostgreSQL (with pgvector) as the single source of truth, strictly normalised:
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

## Running it locally

```bash
uv sync                                  # create the environment
uv run pytest                            # test suite
uv run pytest -m 'not postgres'          # skip tests needing a live database
uv run ruff format . && uv run ruff check .
uv run granian --interface asgi simqx.core.app:app --reload   # dev server
uv run taskiq worker simqx.worker:broker                      # io-worker
```

The io-worker runs from the same image as the web process and consumes the same
queue: orchestration work (webhook delivery, the outbox relay, scheduled sweeps)
and never CPU-bound work, which belongs to the ml-worker. Without `SIMQX_VALKEY_URL`
there is no shared queue, so background work runs in the process that queued it and
a crash loses it; that is why more than one worker without Valkey is refused
outright.

The database-backed tests need a real PostgreSQL. They start one through Docker by
default; where there is no daemon (a sandbox, a CI runner that provides the database as
a service, a machine that already runs one), point them at it instead:

```bash
SIMQX_TEST_DATABASE_URL='postgresql+psycopg://simqx@127.0.0.1:5432/simqx_test' uv run pytest
```

**Every table in that database is dropped between tests.** Give it one that exists for
this and nothing else. Without either, those tests skip, which keeps an offline run fast,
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
already recorded re-enables the GIL, and asserts the GIL is genuinely still off,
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

The provenance scan compares against the committed fingerprint indexes in
[`provenance-index/`](provenance-index/), so it needs no upstream checkout. It
**fails** when either index is missing rather than passing, because a scan with
nothing to compare against is not a clean result.

## Layout

```
simqx/
  core/       app factory, environment, config registry, DI, logging, errors,
              security primitives (hashing, tokens, crypto)
  platform/   identity · audit, and, as later sub-projects land: storage,
              events + outbox, realtime, tasks, graph, privacy, inference,
              extensions (MCP + Hooks), observability
  api/        router assembly only; this stays small on purpose
migrations/   Alembic; exactly one head, applied under an advisory lock
docs/
  specs/        approved designs, P0 through P8
  plans/        implementation plans
  requirements/ behavioural requirements extracted from SIM: the clean-room
                input for every fresh-authored subsystem
  verification/ per-sub-project exit evidence
tests/        mirrors the package
```

## Security

See [`SECURITY.md`](SECURITY.md) to report a vulnerability.

## Licence

Source-available for reading only; all rights reserved. See [`LICENSE`](LICENSE).
Third-party attributions are in [`NOTICE`](NOTICE), regenerated from resolved
dependency metadata on every build.
