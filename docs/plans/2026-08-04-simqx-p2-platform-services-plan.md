# SIMQX P2 — Platform Services: Implementation Plan (execution granularity)

> **Stopped here (2026-12-01).** Work stopped after Task 2.3: Tasks 2.1 to 2.3 are
> done, Tasks 2.4 to 2.16 were never started. This plan never left "draft for
> approval". It was superseded first by the
> [S0 foundation design](../superpowers/specs/2026-08-09-simqx-s0-foundation-design.md),
> and SIMQX as a whole is now superseded by Meridian; the repository is archived. See
> the STATUS section of the [README](../../README.md).

> **For agentic workers:** implement this plan task-by-task, in order. Every task
> follows the same cycle — _write the failing test → run it and see it fail →
> implement minimally → run to green → `ruff format` → `/gates` → commit_ —
> abbreviated below as "TDD cycle" (ENGINEERING.md §9 makes seeing the failure
> binding, not optional).

**Status:** draft for approval — this document is **Task 2.0** of
[`2026-08-04-simqx-full-implementation.md`](2026-08-04-simqx-full-implementation.md).
Phase 2's build does not start before it is accepted.
**Date:** 2026-08-04
**Spec (authority):** [`2026-08-04-simqx-p2-platform-services-design.md`](../specs/2026-08-04-simqx-p2-platform-services-design.md)
**Behaviour detail (normative):** [`p2-platform.md`](../requirements/p2-platform.md)
**Predecessor:** P1, shipped at `v0.1.0` ([`docs/verification/p1.md`](../verification/p1.md))

**Goal:** the shared machinery every later domain stands on — object storage, the
realtime gateway, the domain event bus with a transactional outbox, the Taskiq
task and scheduling tier, the graph read-model projector, POPIA redaction as a
platform service, and observability. The test of P2 is negative: after it, a
domain team adds a feature by writing models, services and controllers and
_declaring_ its events, tasks, rooms and storage use, and never by building
infrastructure.

---

## What this expansion adds to the spec

The spec locks ten decisions and lists components. This document adds the three
things a spec deliberately leaves out: **order** (what unblocks what, since half
of P2 is consumers of the other half), **seams into P1** (which existing modules
each task touches, named), and **the boundary of each commit** (which migration,
which dependency, which provenance-ledger line). Where it makes a call the spec
does not, that call is listed under *Decisions this expansion makes* and is part
of what approval covers.

## Standing constraints

Binding on every task; not repeated per task.

- **Clean-room (§1).** Every P2 subsystem except `platform/privacy` is *Authored
  fresh* from `docs/requirements/p2-platform.md`. No inherited schema, route
  path or configuration key name. `platform/privacy` is the programme's only
  *Refactored (owner)* subsystem in this phase — see Task 2.11's preconditions.
  Any task that adds or moves a subsystem updates `PROVENANCE.md` **in the same
  commit** (`/subsystem`).
- **No dynamic execution (§2).** Relevant here because two P2 surfaces invite it:
  custom redaction patterns (`re.compile` on a *stored* string is permitted —
  it is not `exec`, and Task 2.11 rejects hostile patterns at save time) and
  webhook/event handlers (out-of-process only; the inherited system's in-process
  `exec()` plugin loader is replaced by P3's hooks).
- **Free-threading (§4).** No module-global mutable state: the Socket.IO server,
  the Taskiq broker, the Valkey client and every cache live on `Container` as
  `cached_property`, exactly as P1's services do. Caches take an explicit lock.
  No blocking call on the event loop — cloud SDKs, DNS resolution and password-
  grade CPU work go through `asyncio.to_thread` on an explicitly sized executor.
  No NER, embedding, parsing or transcription in the web process (Task 2.10
  makes that a gate, not a convention).
- **Schema (§5).** Every relation a declared `ForeignKey` with explicit
  `ondelete` *and* a mapped `relationship()`; UUIDv7 keys via `simqx.core.db.uuid7`;
  `TimestampMixin` for `created_at`/`updated_at`. Every JSON column below carries
  a written justification in its model docstring — P2 legitimately stores opaque
  payloads (event data, outbox rows) and each one has to argue for itself.
  Migrations are linear: `0004_audit` is the current head and the chain below
  extends it one task at a time. Exactly one head at every commit.
- **Privacy (§6).** Redaction fails closed. Audit rows and log lines carry entity
  **counts** only. A disabled feature returns 404 *before* a permission check
  returns 403 — P2's own surfaces (webhooks, graph, privacy reporting) are the
  first real test of that ordering.
- **Naming (§7).** `simqx`, `SIMQX_*`. New environment variables are
  infrastructure wiring only (broker URL, OTLP endpoint, worker identity);
  anything an administrator tunes at runtime is a `ConfigKey` in the P1 registry
  instead, because that is what gives it typing, audit, secret handling and lock
  classification for free.
- **Shape (§8).** A module past ~500 lines needs justification at review. The two
  at real risk are the redaction engine and the socket gateway; both are split
  below before the fact rather than after.
- **Green per commit.** `ruff format`, `ruff check`, `/gates` and `pytest` before
  every commit. Tests needing a real PostgreSQL carry the `postgres` marker;
  tests needing another container (MinIO, fake-gcs, Azurite, Neo4j) carry a
  marker of their own and register it in `pyproject.toml`, so a developer without
  Docker sees skips rather than failures while CI runs them for real.
- **Dependencies.** Added in the commit that first imports them, never ahead of
  it — the zero-import gate reads `[project] dependencies` and an unused
  dependency still ships in the image. A new dependency means: `uv lock`, then
  `scripts/zero_import_gate.py` (add the distribution→module mapping when the
  names differ), then `scripts/licence_gate.py --write` to regenerate `NOTICE`,
  in that commit. A licence spelling the gate cannot classify is a gate change
  with a reason, not a suppression.

## Sequencing

The programme plan lists P2 as tasks 2.1–2.10 by subsystem. Half of those
subsystems are consumers of the other half — the outbox relay is a Taskiq
consumer, webhook delivery is a Taskiq task, the session reaper is a scheduled
task, storage publishes a domain event, and the redaction policy surface is a
set of config keys — so building in the listed order means building against
three things that do not exist yet. This expansion reorders to a dependency
order and keeps a map so nothing is lost.

```
2.1  Valkey + shared HTTP       ─┬─→ 2.2 Taskiq tier (app, io-worker)
                                 │        │
                                 │        ├─→ 2.3 Events (catalog, envelope, sinks, webhooks)
                                 │        │        └─→ 2.4 Outbox + relay
                                 │        │                 └─→ 2.14 Graph projector + queries
                                 │        ├─→ 2.5 Storage providers → 2.6 File service
                                 │        ├─→ 2.9 Scheduler, cancellable registry, run tokens
                                 │        └─→ 2.10 ml-worker skeleton + boundary gate
                                 │                 └─→ 2.11 Redaction engine
                                 │                          └─→ 2.12 Egress enforcement
                                 │                                   └─→ 2.13 Policy + reporting
                                 └─→ 2.7 Realtime gateway → 2.8 CRDT service
                                                    2.15 Observability (needs 2.1, 2.9)
                                                    2.16 Exit verification
```

| Programme task | Becomes                              |
| -------------- | ------------------------------------ |
| 2.1 Storage    | 2.5 (providers) + 2.6 (file service) |
| 2.2 Events + outbox | 2.3 (events, sinks, webhooks) + 2.4 (outbox + relay) |
| 2.3 Realtime gateway | 2.7                            |
| 2.4 CRDT service | 2.8                                |
| 2.5 Tasks tier | 2.2 (app factory, io-worker) + 2.9 (registry, scheduler, run tokens, sweeps) |
| 2.6 ml-worker  | 2.10                                 |
| 2.7 Redaction refactor | 2.11 + 2.12 + 2.13           |
| 2.8 Graph projector | 2.14                            |
| 2.9 Observability | 2.15                              |
| 2.10 Exit verification | 2.16                         |
| _(new)_        | 2.1 — Valkey client, shared HTTP client, endpoint-locality classifier |

Task 2.1 is new. P1 declared the shared-state URL, refuses `workers > 1` without
it, and left `ConfigStore` an unwired `publish` callable — but no client was
ever built, and P1's planned `core/security/fetch.py` was not built either, so
there is no shared `httpx` client (P0 §4 asks for exactly one) and no
endpoint-locality classifier. Four later tasks need all three. Building them
once, first, is cheaper than three partial versions.

## Decisions this expansion makes

Approving this plan approves these. Each is reversible at the cost named.

| #     | Decision | Rationale | Cost if overruled |
| ----- | -------- | --------- | ----------------- |
| E1 | **One event catalog, not two.** P1's `platform/audit/catalog.py` already validates names and drops undeclared fields. Task 2.3 *moves* it to `platform/events/catalog.py`, widens the declaration with `projectable` and message defaults, and updates P1's call sites. No compatibility shim. | Two registries would drift, and the spec's "publishing an unknown name raises" only holds if there is one list. A shim is the drift it is trying to avoid. | A P1 file churn of ~12 call sites, done once. |
| E2 | **Cloud SDKs are the vendor's synchronous clients behind `asyncio.to_thread`,** on one explicitly sized executor owned by the storage provider, with chunked reads so nothing buffers a whole file. Not `aiobotocore`. | Three async client stacks for three backends is three sets of failure semantics; §4 already requires explicit pools and permits `to_thread`. Streaming is a file-object contract, not an async-client one. | Rewrite S3 provider internals; the four-op interface does not change. |
| E3 | **Cloud SDKs are optional extras** (`s3`, `gcs`, `azure`), imported lazily by the provider the configuration selects. An unknown provider, or a selected provider whose extra is absent, refuses startup with the reason. | An airgap image must not carry three cloud SDKs (P8 profiles). The requirements already demand refuse-to-start on unknown provider. | Move three lines into base dependencies. |
| E4 | **The endpoint-locality classifier lives in `simqx/core/security/netloc.py`,** not inside `platform/privacy`. | P5's SSRF policy is specified as reusing it, and a privacy-owned module would invert that dependency. Redaction's force-local locks are then a *caller* of a core primitive. | Move one module. |
| E5 | **CRDT compaction runs off the request path** as a Taskiq task; the update log append and broadcast stay inline. | Squashing updates is CPU-bound merge work and §4 keeps that out of the web process. Appends are not. | Compaction latency becomes visible in the room; no interface change. |
| E6 | **The usage pool ("models currently in use") is deferred to P3.** The session pool, heartbeat and reaper are built here. | It keys on model identifiers that do not exist until P3's registry. Building it now means inventing a key space twice. | P3 gains a small task. |
| E7 | **No leadership lease.** Spec D3 deletes it; the periodic loops the requirements describe as lock-guarded become ordinary scheduled tasks with skip-locked claims. The startup-scoped install lease is not built at all — extensions are out-of-process from P3, so no worker installs packages. | The queue makes single-runner work a claim, not an election. | Reintroducing a lease is a Task 2.9 addition. |
| E8 | **Redaction is three tasks, and the middle one is a `core` primitive.** Engine (2.11), egress enforcement (2.12), policy and reporting (2.13). | One task would be a ~1,500-line change to the one subsystem where behaviour drift is a legal problem, and its invariant suites must be green from the first commit rather than the last. | None; ordering only. |
| E9 | **`Section.INTEGRATION` is added to the P1 config registry** for event/webhook keys; realtime and task knobs go under `Section.GENERAL`. | The enum has no home for integration settings, and inventing per-subsystem sections would multiply the admin surface. | One enum line. |
| E10 | **User-count gauges read a cached count refreshed by a scheduled task,** not the database. | OTel observable callbacks run synchronously inside the SDK; a DB query there is a blocking call on whatever thread the SDK picked. | Accept staleness bounded by the refresh interval, which is the point. |
| E11 | **The ml-worker ships in this repository** with its own entrypoint and dependency group, and the boundary becomes a seventh programme gate. | Spec D4 puts it in the same repo; a convention that the web package must not import the ml stack is worth nothing unless CI fails on it. | `/gates` and `CLAUDE.md` say seven, not six. |
| E12 | **The shared-state store is Valkey, not Redis** — `valkey-py` as the client, `SIMQX_VALKEY_URL` as the setting, a `redis://` URL still accepted because the protocol is identical. | Redis left BSD in 2024 and current Redis is AGPL, the tier §3 prohibits in-process. A server reached over a socket is not linked code, so an AGPL server is *permissible* under P0 §3.5 — but shipping one inside a proprietary product's deployment profiles is an argument this project gains nothing from having, and Valkey is BSD-3 under the Linux Foundation with the same wire protocol. `valkey-py` is also pure Python, so it installs on 3.14t; a Rust-backed client would repeat the `psycopg-binary` problem that already shapes the dependency groups. | Substituting the client back is a one-module change, since everything above it speaks RESP either way. |

| E13 | **The queue is `taskiq-redis`, which brings redis-py alongside valkey-py.** First-party code keeps using valkey-py; the broker is a third-party implementation speaking RESP to the same Valkey server. | No `taskiq-valkey` exists, and `taskiq-redis` requires `redis>=8`. The alternatives were reimplementing consumer groups, acknowledgement and redelivery (not a P2 deliverable), or moving first-party code onto redis-py and undoing E12. Both clients are MIT and pure Python, so the cost is image size, not licence or free-threading risk. | Swap the broker, or write one, whenever a Valkey-native taskiq broker exists. |

> **E12 leaves approved documents behind.** The P0 foundation design (§5.5), the
> P1 and P2 specs, and the programme plan all say "Redis", and they are approved
> artifacts this plan does not rewrite. Read them as naming the RESP-compatible
> store; the substitution is recorded here and in `ENGINEERING.md` §4. Third-party
> package names that contain "redis" (`taskiq-redis`, `fakeredis`) stay as they
> are — they are the names of the packages, and they speak the protocol Valkey
> serves.

## Tasks

### Task 2.1: Valkey client, shared HTTP client, endpoint-locality classifier

**Status: done.** Deviations from this task as planned are recorded in the steps.

**Files:**

- Create: `simqx/core/valkey.py` (async client factory from `env.valkey_url`, `None` when unconfigured; `ping()` returning a verdict rather than raising; `Publisher`, the sync fire-and-forget callable the config store holds; `Subscriber`, holding a strong reference to its listener task), `simqx/core/http.py` (one shared `httpx.AsyncClient` with timeouts and `follow_redirects=False`, closed on shutdown), `simqx/core/security/netloc.py` (host extraction agreed across multiple parsers plus the prepared-request encoding, IP-literal unwrapping including IPv4-mapped/6to4/Teredo, all-addresses-non-global, refuse on any parse or resolution failure, ~60 s verdict cache under an explicit lock, resolution via `asyncio.to_thread`)
- Modify: `simqx/core/container.py` (`valkey`, `http`, `endpoints`, `publisher`, `invalidation` cached properties; `ConfigStore(publish=...)` wired to real cross-worker invalidation; `start_subscriptions()`; `stop()` releasing only what was built), `simqx/core/config/store.py` (`notifies_peers`, so the wiring is observable without reaching into the store), `simqx/platform/identity/services/oidc.py` — **not needed**: P1 already accepted an injected client and wrapped it in `_Borrowed` so it is not closed by the borrower, so the container passes `self.http` and nothing in the service changed.
- Test: `tests/core/test_valkey.py`, `tests/core/test_http.py`, `tests/core/test_container.py`, `tests/core/security/test_netloc.py` (79 tests, all runnable without a database or a container)
- Dependencies: `valkey` (valkey-py, MIT — pure Python, so unlike a Rust-backed
  client it installs on 3.14t and cannot repeat the `psycopg-binary` problem); the
  test groups move to `fakeredis[valkey]`, which fakes a Valkey server directly.

**Interfaces:**

- Produces: `create_client(env) -> Valkey | None`, `ping(client) -> bool`, `Publisher.__call__(channel)` / `.drain()`, `Subscriber.listen(channel, handler)` / `.stop()`, `Container.{valkey,http,endpoints,publisher,invalidation}`, `Container.start_subscriptions()`, and `Classifier.classify(url) -> Verdict` with `.is_local`, `.host` and a refusal `.reason`.

- [x] Step 1 (TDD cycle): a config write on one store instance invalidates a second instance's snapshot through a real pub/sub channel (the fake Valkey server), replacing P1's caller-supplied callable. **Done as two tests rather than one:** the publisher and subscriber round-trip against the fake server without a database, and the container-level test proves a peer notification reaches `ConfigStore.invalidate`. The store's own snapshot behaviour is already covered next to the database.
- [x] Step 2 (TDD cycle): the subscriber survives a garbage-collection pass (the requirements' "strong references held" defect) — assert the listener still delivers after `gc.collect()`. Also covered for the publisher, whose in-flight task is equally collectable, and for a handler that raises: one bad notification must not deafen the worker to every later one.
- [x] Step 3 (TDD cycle): the classifier's parser-differential corpus — backslash authority, NUL truncation, percent-encoded dots, whitespace, hex and dotless literals, IPv4-mapped IPv6, single-label public delegation, private-network FQDN. Every disagreement and every failure refuses. Verdicts expire.
- [x] Step 4: no DNS on the event loop — a test asserts resolution is dispatched through `to_thread`. Commit.

**What the work changed about the plan:**

- **No scheme normalisation.** `valkey-py` accepts `valkey://`, `valkeys://`,
  `redis://`, `rediss://` and `unix://`, parsing the Redis spellings identically,
  and rejects anything else with a clear error. So there is nothing to translate;
  what the module adds instead is a loud boot-time refusal naming
  `SIMQX_VALKEY_URL`, because the alternative is discovering a typo as a stale
  snapshot on one worker with no error anywhere.
- **`Classifier.classify` is a method, not the planned module-level
  `classify_endpoint`.** The verdict cache has to live somewhere, and a module-level
  function means a module-level cache, which §4 forbids. The instance lives on
  `Container.endpoints` so the cache is shared where it is useful.
- **Every address a literal denotes is checked, not just the embedded one.** The
  standard library reports `2002:0808:0808::` — 6to4 carrying 8.8.8.8 — as private
  and not global, so a check of the outer address alone would call a public resolver
  local. Outer *and* embedded must be non-global.
- **Loopback is decided before reserved space.** `::1` is both loopback and, in the
  standard library's model, reserved; a reserved-refusing rule placed first refuses
  the most legitimate local endpoint there is. Found by a failing test.

### Task 2.2: Taskiq tier — broker, app factory, io-worker entrypoint

**Status: done.**

**Files:**

- Create: `simqx/platform/tasks/__init__.py`, `simqx/platform/tasks/broker.py` (stream-backed broker with a consumer group so a killed worker's message is redeliverable, in-process broker when there is no shared store, retry middleware, queue and group named for this product rather than the library default), `simqx/platform/tasks/declare.py` (dotted-name validation, msgspec payload as the contract, retry policy per task, undeclared names unreachable), `simqx/worker.py` (io-worker entrypoint with startup and shutdown events)
- Modify: `simqx/core/valkey.py` (`resp_url`), `simqx/core/container.py` (`broker`, `tasks`), `scripts/licence_gate.py` (read a licence from the file a distribution ships when its metadata states none), `README.md`
- Test: `tests/platform/tasks/test_broker.py`, `test_declare.py` (26 tests), plus two in `tests/gates/test_gates.py` for the licence fallback
- Dependencies: `taskiq`, `taskiq-redis` (both MIT) — see E13.

**Interfaces:**

- Produces: `build_broker(env) -> AsyncBroker`, `TaskRegistry.declare(name, payload, handler, *, retries)` returning a `DeclaredTask` with `.send(payload)`, `TaskRegistry.get(name)` / `.names`, `Container.broker`, `Container.tasks`, and `taskiq worker simqx.worker:broker`.

- [x] Step 1 (TDD cycle): a declared task round-trips through the in-memory broker; an undeclared name cannot be sent (the payload type is the contract). Also: a name cannot be declared twice, a name must be dotted and lower case, a wrong payload type is refused *before* anything is queued, and the payload travels as builtins rather than as a pickled object (§2).
- [x] Step 2 (TDD cycle): the io-worker entrypoint builds a container and runs `start()`. **Redelivery is a property of the broker, not of our code**, so it is asserted by pinning the choice — a stream broker with a consumer group and an idle timeout — rather than by killing a worker in a unit test. The kill-and-recover run belongs to Task 2.16's verification against a real deployment, where it means something.
- [x] Step 3: assert no module-global broker — two brokers built in one process are independent (§4). The one module-level broker is `simqx.worker:broker`, which exists because a CLI needs an importable object, exactly as `simqx.core.app:app` does for the ASGI server.

**What the work changed about the plan:**

- **The scheme translation moved here, and is needed after all.** Task 2.1 found that
  valkey-py accepts `redis://` natively, so no normalisation was needed for our own
  client. redis-py is the mirror image: it *refuses* `valkey://` outright, and the
  broker is built on it. So `resp_url` translates at that one boundary, rather than
  asking an operator to configure two URLs for one server.
- **A licence gate change, with its reason.** `taskiq-dependencies` publishes no
  licence expression and no Trove classifier, and ships an MIT licence file in its
  `dist-info`. The gate now reads that file as a last resort. The alternative was a
  hand-maintained table of package names in the script — which is the drift the gate
  exists to prevent, since a name in a table keeps asserting a licence long after the
  version it was checked against.

### Task 2.3: Event catalog, sanitizing envelope, publisher, sinks

**Status: done.**

**Files:**

- Create: `simqx/platform/events/{__init__,envelope,publisher,sinks,filters,models,repository,webhooks,delivery}.py`, `simqx/api/webhooks.py`
- Move: `simqx/platform/audit/catalog.py` → `simqx/platform/events/catalog.py` (per E1), widened with `projectable`, the `resource`/`operation` split, and a derived message; P1's four call sites repointed and nothing else changed
- Migration: `0005_events.py` — `event_webhook` plus filter, account and group rows
- Modify: `simqx/core/config/registry.py` (`Section.INTEGRATION`), `core/config/keys.py` (`integration.webhooks_enabled`, `integration.webhook_timeout_seconds`), `core/container.py` (`instance`, `events`, `webhooks`, `webhook_delivery`, `webhook_sink`), `core/env.py` (`SIMQX_INSTANCE_ID`), `platform/models_for_migrations.py`, `api/__init__.py`, `tests/conftest.py`
- Test: `tests/platform/events/{test_catalog,test_envelope,test_publisher,test_sinks,test_filters,test_webhooks,test_delivery}.py`, `tests/api/test_webhook_endpoints.py` (105 tests)

**Interfaces:**

- Produces: `catalog.get(name)`, `envelope.build(...)`, `EventBus.publish(...)` / `.add_sink(...)`, `AuditSink`, `LogSink`, `WebhookSink`, `filters.validate_pattern` / `.matches`, `WebhookRepository`, `deliver(payload, …)`, and `/api/v1/webhooks`.

- [x] Step 1 (TDD cycle): the catalog move is behaviour-preserving — P1's audit tests pass unchanged, and the forbidden-fragment walk still fails a planted event declaring a value-bearing field.
- [x] Step 2 (TDD cycle): envelope sanitization — sensitive keys stripped recursively (including inside lists), strings truncated, actors reduced to the allowlist. A nested provider key is the test that matters.
- [x] Step 3 (TDD cycle): a sink that raises does not break the publisher, and a sink *after* the failing one is still reached.
- [x] Step 4 (TDD cycle): webhook filters — exact, `prefix.*`, all; a filter naming no declared event is refused at save; targeting delivers to matching accounts and to group members, and an event concerning nobody reaches only untargeted endpoints.
- [x] Step 5 (TDD cycle): the surface returns 404 before 403 when the feature is disabled, asserted from a request that has no right to be there — the only vantage point from which the ordering is observable.

**What the work changed about the plan:**

- **A blanket `*_key` sanitizer rule was wrong**, and a failing test caught it: it strips
  `config_key`, the field P1's configuration events use to say *which* setting changed. The
  catalog's design-time rule had already made that judgement by listing `secret` and `token`
  and deliberately not `key`, so credential-shaped names are enumerated instead.
- **The 404-before-403 ordering lives in one guard**, not in each handler. A guard runs
  before handler dependencies, and the ordering is the part worth reading at a glance.
- **A client error is permanent, not retried.** A 4xx means the endpoint will never accept
  this payload; retrying it four times is four requests that were never going to work and it
  buries the signal an administrator needs.
- **The master switch is read at delivery, not at publish**, so turning webhooks off stops a
  queued backlog instead of draining it into somebody's endpoint. It is also checked before
  the endpoint query, so a deployment with the feature off — the default — pays nothing per
  published event.
- **`tests/conftest.py` grew `SIMQX_TEST_DATABASE_URL`.** The database tests required Docker,
  and without a daemon ~190 of them skipped while the suite reported itself green. That is
  how an unrun migration reaches CI. With a local PostgreSQL the full suite runs: 551 passed.
- **`PROVENANCE.md` was owed three entries** from Tasks 2.1–2.3 and did not get them in those
  commits, which §1 requires. Recorded here, with the omission named rather than quietly
  fixed.

### Task 2.4: Transactional outbox and relay

**Files:**

- Create: `simqx/platform/events/outbox.py` (row insert in the caller's transaction; ordering key per aggregate; claim with skip-locked; attempt count, dead-letter state), `simqx/platform/events/relay.py` (Taskiq consumer, exponential retry, lag metric), `simqx/api/outbox.py` (sysadmin dead-letter listing and replay)
- Migration: `0006_outbox.py`
- Test: `tests/platform/events/test_outbox.py`, `test_relay.py` (`postgres`)

**Interfaces:**

- Produces: `enqueue(session, envelope, *, aggregate)` — same transaction as the domain write; `relay_once() -> int`; `outbox_lag_seconds()`.

- [ ] Step 1 (TDD cycle): a rolled-back domain transaction leaves no outbox row (this is the entire point of the pattern).
- [ ] Step 2 (TDD cycle): two relays running concurrently deliver each row once and preserve order within an aggregate while interleaving across aggregates.
- [ ] Step 3 (TDD cycle): a permanently failing row lands in dead-letter after its retries, is visible to a sysadmin, and is replayable; the lag metric reflects the backlog.
- [ ] Step 4 (TDD cycle): kill the relay mid-batch — no loss, no duplicate effect at the consumer (spec verification 4). Commit.

### Task 2.5: Storage providers

**Files:**

- Create: `simqx/platform/storage/{__init__,provider,local,s3,gcs,azure,executor}.py`
- Modify: `simqx/core/config/keys.py` (provider selection under `Section.STORAGE`, bucket/prefix/credential keys with `LockClass.CREDENTIAL` and `LockClass.ENDPOINT` as appropriate)
- Test: `tests/platform/storage/test_provider_matrix.py` (marker `objectstore`: MinIO, fake-gcs, Azurite), `test_local.py`, `test_selection.py`
- Dependencies: extras `s3` → `boto3`, `gcs` → `google-cloud-storage`, `azure` → `azure-storage-blob` (Apache-2.0, Apache-2.0, MIT).

**Interfaces:**

- Produces: exactly four operations — `upload(stream, name) -> Stored`, `fetch_to_path(location) -> Path`, `delete(location)`, `delete_all(prefix)`; `build_provider(config) -> Provider` refusing an unknown provider or an absent extra at startup.

- [ ] Step 1 (TDD cycle): the four operations against the local backend, including empty-upload rejection at the provider layer.
- [ ] Step 2 (TDD cycle): cloud writes stage through the local upload directory and fetch returns a **local path** — every downstream consumer reads local paths only; delete removes both copies; the staging copy survives or is cleaned per the keep-cache flag.
- [ ] Step 3 (TDD cycle): streaming — uploading a file larger than the chunk size never holds the whole file in memory (assert on chunk count, the defect the spec names).
- [ ] Step 4 (TDD cycle): S3 specifics — prefix-scoped `delete_all` leaves a foreign object under another prefix in the same bucket untouched (spec verification 1); uploader-identity tags sanitized to the tag-safe set; credentials optional, falling back to ambient identity.
- [ ] Step 5 (TDD cycle): unknown provider refuses startup with the reason; the SDK call path runs on the provider's own bounded executor, and a test asserts the event loop is not blocked. Commit; `PROVENANCE.md` records `platform/storage`.

### Task 2.6: File service

**Files:**

- Create: `simqx/platform/storage/files.py` (sanitized `<uuid>_<name>` naming with over-long fallback and one retry, SHA-256, post-write size enforcement, content-type routing registry), `simqx/platform/storage/models.py` (`stored_file`: owner FK with `ondelete` and relationship, display name, location, processing status, metadata JSON with its justification), `simqx/api/files.py` (upload, download, delete, SSE status stream)
- Migration: `0007_files.py`
- Test: `tests/platform/storage/test_files.py`, `tests/api/test_file_endpoints.py`

**Interfaces:**

- Produces: `FileService.store(...)`, `register_content_handler(pattern, handler)` (P5 extraction and P7 transcription register here), `status_stream(file_id)`.

- [ ] Step 1 (TDD cycle): naming and the over-long-name fallback (retry once, seek(0) — a stream already partly consumed is the bug this hides).
- [ ] Step 2 (TDD cycle): the size cap is enforced *after* write by inspecting stored bytes; an oversized file is deleted from storage **and** rejected with 413. Assert the object is gone.
- [ ] Step 3 (TDD cycle): a client-supplied collection or channel id does not attach a file without a **server-side** re-check of the uploader's write access — the requirements' named privilege-escalation shape.
- [ ] Step 4 (TDD cycle): a `file.uploaded` event is published on every upload, carrying metadata only; processing failure sets status `failed` with a message and the SSE stream reports it.
- [ ] Step 5 (TDD cycle): a registered handler receives the routed content type; no handler for a type is a stored-as-is completion, not an error. Commit.

### Task 2.7: Realtime gateway

**Files:**

- Create: `simqx/platform/realtime/{__init__,gateway,sessions,rooms,caller}.py` (Socket.IO ASGI mount; auth through P1's `TokenService` with the same revocation semantics; session pool holding a sanitized user snapshot plus last-seen; per-user and per-channel rooms; request/response caller with timeout and session-ownership check; the RESP pub/sub manager with local-recipient filtering and fingerprinted upsert-then-remove-stale registry writes)
- Modify: `simqx/core/app.py` (mount), `simqx/core/container.py` (`gateway`), `simqx/platform/identity/services/accounts.py` (invoke the force-disconnect callback P1 reserved, on role and state change and on deletion)
- Test: `tests/platform/realtime/test_auth.py`, `test_sessions.py`, `test_rooms.py`, `test_caller.py`, `test_two_instance.py`
- Dependency: `python-socketio` (MIT).

**Interfaces:**

- Produces: `Gateway.emit_to_user(user_id, event, data)`, `Gateway.disconnect_user(user_id)`, `Gateway.call(session_id, event, data, timeout)`, `SessionPool.reap(older_than)` (registered as a scheduled task in 2.9).

- [ ] Step 1 (TDD cycle): connect requires a bearer token; a revoked token is refused with the same semantics as the HTTP plane; the cached snapshot excludes the sensitive profile fields the requirements list.
- [ ] Step 2 (TDD cycle): multi-tab delivery is free — two sessions for one account both receive a user-room emit.
- [ ] Step 3 (TDD cycle): the caller refuses a session id that belongs to another user (session ids are client-supplied — this is an authorization check, not a lookup), and reports a gone tab distinctly from a timeout.
- [ ] Step 4 (TDD cycle): heartbeat refreshes last-seen; the reaper evicts a silent session; a role change force-disconnects every socket of that account.
- [ ] Step 5 (TDD cycle): two gateway instances over one Valkey — an emit on A reaches a room member on B (spec verification 2); an instance with no local participant for the room drops the message without re-encoding; a registry update never leaves an empty window for a concurrent reader. Commit; `PROVENANCE.md` records `platform/realtime`.

### Task 2.8: CRDT collaboration service

**Files:**

- Create: `simqx/platform/realtime/crdt.py` (append-only update log per document, rolling compaction at ~500 updates dispatched as a Taskiq task per E5, ~0.5 s debounced persistence through a registered callback, per-session reverse index of joined documents, saved and live rooms), `simqx/platform/realtime/documents.py` (id canonicalization)
- Test: `tests/platform/realtime/test_crdt.py`, `test_crdt_invariants.py`
- Dependency: `pycrdt` (MIT).

**Interfaces:**

- Produces: `join(document_id, session)`, `apply_update(document_id, session, update)`, `register_persister(fn)` (P7 notes supplies the materialized write), `sweep_document_access(document_id)`.

- [ ] Step 1 (TDD cycle): join sends full state to the joiner and broadcasts presence with the **authenticated** identity, never a client-claimed one; last member out clears document state.
- [ ] Step 2 (TDD cycle): **invariant 1** — two spellings of one document id that storage normalizes to the same document both hit the authorization check. Written as a regression test naming the bypass shape.
- [ ] Step 3 (TDD cycle): **invariant 2** — write access is re-checked per update, not at join; a participant demoted mid-session has its next update refused.
- [ ] Step 4 (TDD cycle): **invariant 3** — a grant change sweeps **both** rooms, re-resolves access per distinct user, and evicts unauthorized sockets *before* the change broadcasts; a session with no pool entry is evicted (fail closed).
- [ ] Step 5 (TDD cycle): compaction squashes the oldest half into a snapshot without changing the materialized document, and runs off the request path; the reverse index makes disconnect cleanup proportional to the session's footprint with no key scan. Commit.

### Task 2.9: Cancellable registry, scheduler, run tokens, retention sweeps

**Files:**

- Create: `simqx/platform/tasks/registry.py` (task id → item id and per-item set; list-active, active-for-item, stop-one, stop-all-for-item; cross-worker cancellation by broker command; idempotent cleanup safe against a double from the owner's done-callback; shielded persistence callbacks run on cancellation), `simqx/platform/tasks/schedules.py` (RRULE source in the owner's IANA timezone, unknown zone → server time with a logged warning, sub-daily frequencies snapped to clock boundaries by fixed-epoch anchoring, malformed or exhausted rules rejected at save with a next-N preview, due rows claimed atomically with skip-locked, owners re-gated at run time), `simqx/platform/tasks/models.py` (`schedule`, `schedule_run`), `simqx/platform/tasks/sweeps.py` (registration API)
- Migration: `0008_schedules.py`
- Modify: `simqx/core/security/tokens.py` (a typed `purpose` claim for scoped run tokens, audited on issue)
- Test: `tests/platform/tasks/test_registry.py`, `test_schedules.py` (`postgres`), `test_run_tokens.py`, `test_sweeps.py`
- Dependency: `python-dateutil` (dual Apache-2.0/BSD-3 — confirm the licence gate classifies the metadata spelling; extend `_PATTERNS` with a reason if not).

**Interfaces:**

- Produces: `TaskRegistry` (the P4 streaming tier depends on its stop semantics and shielded callbacks), `claim_due(now) -> list[Schedule]`, `issue_run_token(owner, purpose, ttl)`, `register_sweep(name, rrule, fn)`.

- [ ] Step 1 (TDD cycle): stop-one cancels a task owned by **another** worker, via broker command; the shared bookkeeping is cleaned exactly once when both the requester and the owner's callback clean it (spec verification 3).
- [ ] Step 2 (TDD cycle): a cancelled task still runs its shielded persistence callback — P4 stakes partial-response durability on this.
- [ ] Step 3 (TDD cycle): owner-timezone RRULE — a schedule owned by an account in a non-server zone fires at the owner's local time across a DST boundary; a 5-minute rule lands on :00/:05 by epoch anchoring, not on creation time; a rule with no future occurrence is rejected at save with the preview empty.
- [ ] Step 4 (TDD cycle): two io-workers claim one occurrence exactly once (skip-locked, no leadership machinery per E7).
- [ ] Step 5 (TDD cycle): run-time re-gating — a deactivated, demoted or de-permissioned owner produces an **error run** and the work never executes.
- [ ] Step 6 (TDD cycle): a scoped run token acts as its owner, expires, is typed to its purpose so it cannot be replayed at a different surface, and its issue is audited.
- [ ] Step 7 (TDD cycle): the sweep registry's first two customers — P1 audit pruning (`AuditService.prune`) and the session-pool reaper from 2.7 — run on schedule. Commit; `PROVENANCE.md` records `platform/tasks`.

### Task 2.10: ml-worker skeleton, sidecar contract, boundary gate

**Files:**

- Create: `mlworker/__init__.py`, `mlworker/main.py` (own entrypoint; bearer-authenticated local RPC; health reporting model, device and warm state), `mlworker/contract.py` (msgspec request/response structs shared with the web package — the contract is shared, the implementation is not), `scripts/ml_boundary_gate.py`
- Modify: `pyproject.toml` (dependency group `ml`; the `ml-worker` image target is P8's, referenced not built), `.github/workflows/ci.yml` (seventh gate), `.claude/skills/gates/SKILL.md` and `CLAUDE.md` (six gates → seven)
- Test: `tests/gates/test_ml_boundary.py` (planted violation fails the gate), `tests/mlworker/test_health.py`

**Interfaces:**

- Produces: `MlClient.analyse(...)`, `MlClient.embed(...)` with a bounded latency budget and a fail-closed timeout; `GET /health` reporting model, device, warm.

- [ ] Step 1 (TDD cycle): the boundary gate fails when a module under `simqx/` imports the ml stack, and passes on the tree as it stands — planted violation first, per the pattern the other gates use.
- [ ] Step 2 (TDD cycle): health reports model, device and warm state; an unreachable worker is a bounded failure at the client, never a hang.
- [ ] Step 3: wire the gate into CI and update the two documents that count the gates. Commit; `PROVENANCE.md` records `mlworker` as authored fresh.

### Task 2.11: Redaction engine (refactored — owner code)

**Preconditions (do these before writing code):** confirm with the owner that
the SIM sources named in `PROVENANCE.md`'s planned entry (`utils/redact.py`,
`routers/redaction.py` and their suites) are owner-authored and are not sitting
on upstream-derived scaffolding — the `/subsystem` skill §3 requires that check
for a *Refactored (owner)* subsystem, and it is the one mistake a later commit
cannot fix. Carry the two invariant suites' **fixtures** across so behaviour
parity is measurable. Run `clean-room-reviewer` on the result.

**Files:**

- Create: `simqx/platform/privacy/{__init__,engine,placeholders,detect,gazetteer,cache,stream}.py` (split deliberately: the engine module would otherwise pass 500 lines on its own)
- Test: `tests/platform/privacy/test_engine.py`, `test_placeholders.py`, `test_detect.py`, `test_gazetteer.py`, `test_stream_restore.py`
- Dependencies (group `ml`, ml-worker only): `presidio-analyzer`, `spacy` (both MIT), with the small model pinned and never auto-downloaded — a DLP control must not phone home.

**Interfaces:**

- Produces: `redact(payload, policy, *, chat_id) -> Redacted` (deep-copied payload, placeholder map, per-entity counts), `restore(text, map) -> str`, `StreamRestorer.feed(chunk)/flush()`.

- [ ] Step 1 (TDD cycle): placeholder shape and **chat-scoped stable nonces** — the same chat redacts to a byte-identical prompt prefix across turns (this is prompt-cache economics, not cosmetics); a background call with no chat scope gets a random nonce; placeholder-shaped text the engine did not mint is never rewritten by restore.
- [ ] Step 2 (TDD cycle): same value → same placeholder within a request, normalized for case and whitespace; per-entity actions redact, hash (shaped so it can never match the restore pattern) and allow; mask mode retains no originals, makes restore a no-op, and still counts.
- [ ] Step 3 (TDD cycle): **split-safe streaming restore** — a placeholder split across deltas is held back and emitted on the next chunk; the held tail is emitted **before** the stream-done sentinel; flush is unconditional at stream end because streams end without sentinels; unparseable lines pass through byte-for-byte; both content and reasoning deltas are restored; non-streaming responses are restored structurally.
- [ ] Step 4 (TDD cycle): windowed analysis (~50k with ~512 overlap, duplicates collapsed) and the **~2M-char ceiling refuses rather than analysing a prefix** — silently partial redaction is the one failure this control cannot have.
- [ ] Step 5 (TDD cycle): allowlists — structured identifiers must match in full, free-text NER entities match by containment but only at ≥3 characters; overlapping spans resolved greedily by score.
- [ ] Step 6 (TDD cycle): the SA gazetteer — 13-digit ID numbers validated by embedded date and check digit driving score to max or min; SA phone forms; the ~70 common-word given names with positional scoring, sentence-initial occurrences clearing only on nearby person-referring context, and context matched **forward** as well as back. Fixture parity with the carried suite.
- [ ] Step 7 (TDD cycle): the spans-only LRU cache keyed on settings fingerprint plus text hash — a settings change never serves stale spans, and the cache never holds a second copy of the text. Thread-safe under an explicit lock (§4).
- [ ] Step 8: custom patterns bounded at 512 chars, must compile, nested-quantifier shapes rejected **at save time** (a timeout frees the request but cannot cancel the analyser thread, so hostile patterns must never be stored); invalid stored patterns skipped with a warning at use. Commit; `PROVENANCE.md` moves `platform/privacy` into the main table as *Refactored (owner)* with the sources named.

### Task 2.12: Egress enforcement — the fail-closed invariants

**Files:**

- Create: `simqx/platform/privacy/egress.py` (the fail-closed gate and the "redaction applied" request mark, set **before** redaction runs so an exception means blocked and not exempt), `simqx/platform/privacy/locks.py` (force-local OCR and force-local embeddings, enforced at call time by destination through `core/security/netloc.py`), `simqx/platform/privacy/client.py` (bounded-latency ml-worker call, ~8 s default)
- Test: `tests/platform/privacy/test_invariant_fail_closed.py`, `test_invariant_no_raw_pii.py`, `test_locks.py` — **both invariant suites CI-blocking from this commit**
- Modify: `.github/workflows/ci.yml` (the two suites named explicitly so they cannot be skipped by a selection change)

**Interfaces:**

- Produces: `guard_external(payload, policy, *, chat_id)` raising `RedactionBlockedError`; `require_local_ocr(engine, endpoint)`, `require_local_embeddings(engine, endpoint)`; `mark_applied(state)` / `assert_applied(state)` (P3's dispatcher and direct provider routes call these).

- [ ] Step 1 (TDD cycle): **invariant 1** — a detection failure or timeout on an external-bound request blocks the send; fail-closed off logs loudly and sends unredacted (an explicit admin opt-out); audit-only never blocks and never alters, but still detects, audits and counts.
- [ ] Step 2 (TDD cycle): **invariant 2** — no raw value reaches any audit row or log line, asserted by walking every artifact a redaction of a PII-laden payload produces. Audit persistence is fire-and-forget; the log line is emitted regardless, so database trouble degrades the trail rather than losing it.
- [ ] Step 3 (TDD cycle): **invariant 3** — the applied-mark is set before redaction; a raised exception leaves a request that a direct route refuses. The P3-facing assertion is written here even though the dispatcher arrives in P3, so P3 inherits a test it must satisfy.
- [ ] Step 4 (TDD cycle): force-local OCR and embeddings are classified **by destination, not engine name** — an unconfigured endpoint cannot prove locality and is refused; a pre-existing cloud embedding engine stops embedding the moment the policy turns on; refusals are audited and raise a user-actionable message rather than a 500.
- [ ] Step 5 (TDD cycle): the ml-worker call is bounded and its timeout is a *block*, not a pass. Commit.

### Task 2.13: Policy surface and reporting

**Files:**

- Create: `simqx/platform/privacy/models.py` (`redaction_event`: taxonomy of redact / audit-detect / restore / blocked-with-reason / route-bypass, audit-only flag per row, counts and durations, ids — never values), `simqx/platform/privacy/reporting.py`, `simqx/api/privacy.py` (config surface, dry-run preview, compliance report, retention pruning — all under the `privacy` subadmin section, sysadmin bypassing the section check)
- Migration: `0009_privacy.py`
- Modify: `simqx/core/config/keys.py` (the policy surface: enable, mode, audit-only, fail-closed, image policy, timeout, entity list, threshold, per-entity actions, custom patterns, allowlist, model choice, the two force-local locks — config changes publish domain events)
- Test: `tests/platform/privacy/test_reporting.py`, `tests/api/test_privacy_endpoints.py`

**Interfaces:**

- Produces: `compliance_report(days) -> Report`, `preview(text, overrides) -> Preview`, `prune(days) -> int`, per-request counts-only notification event.

- [ ] Step 1 (TDD cycle): the whole surface is gated by the `privacy` section so a compliance owner holds it without full admin; a sysadmin bypasses; a subadmin without the section gets 403 and a disabled feature 404 first (§6).
- [ ] Step 2 (TDD cycle): the compliance report keeps **removed** and **would-have-removed** separate — merging them would let a pilot read as if it had been protecting data. Per-entity, per-day, top-10 model and user breakdowns, blocked and bypass counts, p95 latency by nearest rank, window bounded 1–365 days.
- [ ] Step 3 (TDD cycle): the user notification reports counts only, in audit-only phrasing when in that mode, and a notification failure never fails the request.
- [ ] Step 4 (TDD cycle): dry-run preview bounded at ~20k characters so it cannot peg an analyser thread; retention pruning bounded 1–3650 days. Commit.

### Task 2.14: Graph projector and query contracts

**Files:**

- Create: `simqx/platform/graph/{__init__,driver,projector,schema,queries,caps}.py` (optional-store degradation — unconfigured means the feature reports itself unavailable and everything else runs; uniqueness ensured at startup with a bounded, non-fatal timeout, each statement isolated, unreachable-store and constraint-violation logged at different severities; outbox consumer performing idempotent upserts; full-rebuild command replaying from Postgres; allowlisted sort keys and centralized response caps)
- Test: `tests/platform/graph/test_driver.py`, `test_projector.py`, `test_schema.py`, `test_caps.py` (marker `neo4j`)
- Dependency: `neo4j` (Apache-2.0).

**Interfaces:**

- Produces: `Projector.consume(envelope)`, `rebuild()`, `subtree_filter(rep_id)` (cycle-safe, includes the caller's own node at zero depth), `CAPS` (pickers ~500, listings ~500, geo queue ~200×5 — callers narrow, never widen), `sort_key(name)` raising on anything not allowlisted. The scorecard, trend and explorer *contracts* are defined and tested against fixtures; P7 fills their bodies.

- [ ] Step 1 (TDD cycle): an absent graph store degrades the graph routes to 503 individually and stops nothing else — including boot (spec D7).
- [ ] Step 2 (TDD cycle): uniqueness ensure is idempotent, time-boxed and non-fatal; one failing statement does not silently skip the rest.
- [ ] Step 3 (TDD cycle): concurrent same-id upserts from a replayed capture batch converge — upserts are race-safe only because uniqueness backs them, so the test asserts both.
- [ ] Step 4 (TDD cycle): full rebuild from empty equals incremental state (spec verification 4); projector lag is exported as a metric.
- [ ] Step 5 (TDD cycle): the subtree rule returns exactly the reps reporting up to the caller's node at any depth including itself, and terminates on a cyclic reporting edge; a sort key from user input is refused rather than interpolated; a truncated page reports the true total. Commit; `PROVENANCE.md` records `platform/graph` with the split origin the planned entry names.

### Task 2.15: Observability

**Files:**

- Create: `simqx/core/observability/{__init__,attributes,metrics,tracing}.py` (attribute keys pinned in one module as the dashboard contract), `deploy/observability/compose.lgtm.yml` (provisional until P8 owns compose)
- Modify: `simqx/api/health.py` (readiness: startup-complete flag AND database ping AND Valkey ping when configured, causes in the 503 body; db-probe endpoint), `simqx/core/container.py` (startup-complete flag; cached user counts refreshed by a scheduled task per E10), `simqx/core/app.py` (metrics middleware)
- Test: `tests/core/observability/test_metrics.py`, `test_attributes.py`, `tests/api/test_health_endpoints.py`
- Dependencies: extra `otel` → `opentelemetry-sdk`, `opentelemetry-exporter-otlp` and the instrumentation packages actually imported (Apache-2.0).

**Interfaces:**

- Produces: `GET /health/live` (unchanged), `/health/ready`, `/health/db`; `ATTR` constants; HTTP counter and tuned duration histogram; user gauges.

- [ ] Step 1 (TDD cycle): readiness flips 503↔200 as the database and Valkey are dropped and restored, with the cause named in the body (spec verification 6); liveness never consults a dependency.
- [ ] Step 2 (TDD cycle): **probe-session isolation** — the DB ping uses a fresh pooled connection, never a request-scoped session. Fail one probe and assert later probes recover; this is a real incident class and the test is the whole reason the endpoint is separate.
- [ ] Step 3 (TDD cycle): OTel is opt-in, traces and metrics independently toggleable, and absent configuration costs nothing; the pinned attribute keys are asserted by name so a library rename cannot silently break dashboards.
- [ ] Step 4 (TDD cycle): the gauge callbacks do no I/O — they read the cached counts (E10), asserted by failing the database and observing that scraping still succeeds. Commit; `PROVENANCE.md` records `core/observability`.

### Task 2.16: P2 exit verification

- [ ] Step 1: run the spec's six verification checks against a real deployment, not only the suite — (1) storage matrix across four providers including oversize rejection and prefix-scoped delete-all, (2) two-instance socket test plus the three CRDT invariants, (3) Taskiq claim-once on two io-workers, de-permissioned owner error run, cross-worker cancel, (4) outbox kill/restart and full rebuild equivalence with the lag metric visible, (5) both redaction invariant suites green **in CI** with the parser-differential corpus and SA fixtures, (6) readiness flipping and probe-session isolation.
- [ ] Step 2: confirm the non-functional acceptance — the boundary gate proves the web process imports no ml stack; kill any single web or io-worker process and no capability is lost; outbox lag under 5 s at normal load; every module within the size rule or justified.
- [ ] Step 3: record results, and anything the verification *found* rather than confirmed, in `docs/verification/p2.md` — P1's verification earned its keep by finding two real defects on a live deployment, and the format should stay that honest.
- [ ] Step 4: refresh `CLAUDE.md`'s repository map and module count; confirm `PROVENANCE.md` has no P2 rows left under *Planned entries*.
- [ ] Step 5: tag `v0.2.0`; **request user review before Phase 3.**

## What P2 deliberately does not build

Recorded so the omissions are visible rather than accidental.

- **Automations, calendar alerts and sales sync** (requirements §3's three
  scheduler branches) are P7 domains. P2 builds the tier they register on — that
  is why Task 2.9's acceptance uses audit pruning and the session reaper as its
  customers instead.
- **The usage pool** — deferred to P3 with its model registry (E6).
- **The leadership lease and the dependency-install lease** — deleted by
  spec D3 and made unnecessary by out-of-process extensions (E7).
- **Graph query bodies** — P2 defines and tests the contracts, caps and access
  rule; P7 Task 7.4 fills the scorecard, trend and explorer implementations
  against its reference dataset.
- **Compose topology and image targets** — P8. The LGTM overlay and the
  ml-worker image target are referenced here and owned there.
- **Chat, channel and note surfaces** that consume the rooms — P4 and P7. P2
  builds the room model and the emitter seam only.

## Self-review record (plan vs spec)

- Every spec component has a task: `platform/storage` → 2.5/2.6;
  `platform/events` + outbox → 2.3/2.4; `platform/realtime` → 2.7/2.8;
  `platform/tasks` → 2.2/2.9; `platform/graph` → 2.14; `platform/privacy` →
  2.11/2.12/2.13; `platform/observability` → 2.15. Spec D1–D10 are all landed:
  D1→2.5, D2→2.7, D3→2.9, D4→2.10, D5→2.3, D6→2.4, D7→2.14, D8→2.11/2.12,
  D9→2.15, D10→2.8.
- Every spec verification check maps to a step: 1→2.5 Step 4, 2→2.7 Step 5 and
  2.8 Steps 2–4, 3→2.9 Steps 1/4/5, 4→2.4 Step 4 and 2.14 Step 4, 5→2.12 Steps
  1–2, 6→2.15 Steps 1–2. All are re-run end-to-end in 2.16.
- Each of the requirements report's named defects is carried as a test, not a
  note: whole-file upload buffering (2.5 Step 3), document-id aliasing (2.8 Step
  2), join-time-only authorization (2.8 Steps 3–4), garbage-collected maintenance
  loops (2.1 Step 2), probe-session poisoning (2.15 Step 2), client-supplied
  collection ids (2.6 Step 3), and audit-only figures merged into enforcement
  figures (2.13 Step 2).
- Migration chain is linear and single-headed throughout: `0004_audit` →
  `0005_events` → `0006_outbox` → `0007_files` → `0008_schedules` →
  `0009_privacy`.
- Three P1 modules are modified by P2, named here so the review expects them:
  `services/accounts.py` (force-disconnect, 2.7), `core/security/tokens.py`
  (typed run-token purpose, 2.9), and `platform/audit/catalog.py` (moved, 2.3).
- P1 spec D1 named `advanced-alchemy` as the repository layer and P1
  hand-rolled repositories instead; the dependency was therefore unused and has
  been removed. P2 does not reintroduce it. If the repository layer is still
  wanted, that is a P1 follow-up task, not a silent P2 adoption.
