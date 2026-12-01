# SIMQX

## STATUS: superseded by Meridian, archived

**SIMQX is superseded by Meridian (a private successor project) and this
repository is archived.** No further work happens here. Read it as a record and a
parts bin, not as a product in progress.

**State it was left in** (tag `v0.2.0`; `main` green on CI):

- **P1, core runtime and identity: complete** (`v0.1.0`). Evidence in
  [`docs/verification/p1.md`](docs/verification/p1.md).
- **P2, platform services: stopped after Task 2.3.** Tasks 2.1 to 2.3 (shared-state
  client, one outbound HTTP client, endpoint-locality classifier, task tier, event
  catalog and publisher, sinks, and webhooks with filters, targeting, delivery and an admin
  API) landed; Tasks 2.4 to 2.16 were never started. The P-series
  specs were then superseded by the S0 re-founding design.
- **S0 and S1:** the [S0 foundation design](docs/superpowers/specs/2026-08-09-simqx-s0-foundation-design.md)
  re-founded the product as a sealed appliance. S1 plans 1 (offline licence core, in
  Rust) and 2 (NixOS A/B appliance image) landed in PR #3. S1 plan 3 (TPM measured boot
  and full-disk encryption) is written but was never started.
- **CI** runs on GitHub-hosted runners. The 3.14t suite and the appliance (Nix) job are
  manual (`workflow_dispatch`) to spare shared hosted minutes. `deny.toml` ignores two
  RustSec advisories by id (RUSTSEC-2026-0620 for curve25519-dalek, RUSTSEC-2026-0543
  for chrono), each with its reason.

**Worth carrying over to Meridian:**

1. **The offline signed licence core**: `crates/licence`, `crates/licence-issuer` and
   `crates/envelope`. Meridian's design calls for licence files but has no
   implementation; this one verifies Ed25519 signatures fully offline over the exact
   stored bytes and has a tested expiry ladder that ends in a read-only floor, never a
   brick. When carrying it over, replace `chrono` (unmaintained) and move to
   an ed25519-dalek release built on curve25519-dalek 5, which clears both ignored
   advisories.
2. **The signed A/B update with rollback**: `crates/update`, `crates/update-signer` and
   the NixOS VM tests `nix/tests/ab-update.nix` and `nix/tests/ab-rollback.nix`, plus
   the reproducibility gate, which proves itself with
   `scripts/repro_check.sh --self-test` (it must trip on a planted non-deterministic
   canary). Carry the first-boot fix with it: the initrd `/nix/store` and `/var`
   mounts and the `/var` fsck are ordered after `systemd-repart.service`
   (`nix/modules/image.nix`), since without that they can race repart on the same disk
   and send first boot (or a boot that grows the data partition) to emergency mode.
3. **The unbuilt S1 plan 3** ([TPM/FDE](docs/superpowers/plans/2026-08-10-s1-plan3-tpm-fde.md)),
   as a ready design for an air-gapped edition.
4. **A coverage floor set just under the measured figure** (`fail_under = 90` against a
   measured 91%, branch mode), so any drop fails the build instead of producing a number
   nobody reads.
5. **The dependency-licence-tier gate with `NOTICE` regeneration**
   (`scripts/licence_gate.py`, `--write` to regenerate) and the **zero-import gate**
   (`scripts/zero_import_gate.py`: a declared dependency nothing imports fails the build).
6. **The 3.14t free-threading suite approach**: a separate `.venv-ft` built by
   `scripts/test-free-threading.sh`, SQLAlchemy built without C extensions, and
   `tests/core/test_free_threading.py` asserting the GIL is genuinely still off.
7. **The P2 Task 2.1 URL-parsing trick corpus** in
   `tests/core/security/test_netloc.py` (IPv4-mapped, 6to4 and Teredo embeddings,
   whitespace and tab injection, percent-encoded dots, NUL truncation, backslash
   authorities, credentials disguising the host), to run against Meridian's
   `common/urlsafety.py`.
8. **The planted-violation pattern for gates that fail closed**: the no-exec, naming,
   licence, zero-import and provenance gates each have tests in
   `tests/gates/test_gates.py` that plant a violation and assert the gate fails, and
   `scripts/repro_check.sh --self-test` must trip on a planted canary. A gate with
   nothing to compare against fails rather than passes. (`check-heads.py` never got a
   planted two-heads test; add one when porting.)

An independent, proprietary enterprise AI platform. Private repository.

SIMQX is not a fork. It shares no code with Open WebUI and no history with SIM,
which continues to run unchanged and is not a migration source. Read
[`ENGINEERING.md`](ENGINEERING.md) before your first commit — its rules are
enforced in CI, not by convention.

## Status before archiving

**P1 — Core runtime & identity is complete** (`v0.1.0`): the walking skeleton serves
authenticated requests under Granian with multiple workers, with password and single-sign-on
authentication, SCIM provisioning, permission resolution, the platform access-grant filter, and
a queryable audit trail. Evidence for every exit check is in
[`docs/verification/p1.md`](docs/verification/p1.md).

**P2, platform services, stopped after Task 2.3** of
[its per-task plan](docs/plans/2026-08-04-simqx-p2-platform-services-plan.md). Landed: the
shared-state client with cross-worker configuration invalidation, one outbound HTTP client, the
endpoint-locality classifier, the task tier (broker, declaration registry, io-worker entrypoint),
the event catalog with its sanitizing envelope and publisher, and sinks and webhooks (filters,
targeting, delivery, admin API). Tasks 2.4 to 2.16 were not
started. See [`docs/plans/`](docs/plans/) for the programme plan and [`docs/specs/`](docs/specs/)
for the design of each sub-project, both superseded by S0 and then by Meridian (see STATUS
above).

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

The provenance scan compares against the committed fingerprint indexes in
[`provenance-index/`](provenance-index/), so it needs no upstream checkout. It
**fails** when either index is missing rather than passing, because a scan with
nothing to compare against is not a clean result.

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
