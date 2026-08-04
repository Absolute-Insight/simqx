# SIMQX Full Programme Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Plan shape:** This is the programme master plan for all eight SIMQX sub-projects. Per P0 §11, each sub-project runs its own spec→plan→implement cycle: **Phase 1 (P1) is planned here to execution granularity**; Phases 2–8 are planned to task granularity against their approved specs, and each phase's first task is to expand its spec into a per-task plan of this same format. Do not skip that expansion step.

**Goal:** Build SIMQX — a clean-room, proprietary enterprise AI platform (no Open WebUI code) — from `git init` to deployable product, per the P0 foundation design and the eight sub-project specs dated 2026-08-04.

**Architecture:** Litestar + msgspec on Granian; async SQLAlchemy 2.0/Alembic on Postgres (+pgvector) with strict FKs and normalized messages; Redis for shared state; Taskiq workers + a separate ml-worker for CPU/GPU work; transactional outbox projecting a Neo4j read model; MCP + out-of-process SIMQX Hooks for extensibility; SvelteKit 2/Svelte 5/Tailwind 4 frontend; three deployment profiles (online/localnet/airgap).

**Tech Stack:** Python 3.14 (3.14t in CI), Litestar 2.x, msgspec, SQLAlchemy 2.0 async, Alembic, advanced-alchemy, Granian, Taskiq, python-socketio, httpx, Presidio+spaCy, Docling (service), pgvector, Neo4j (Bolt, read-model), SvelteKit 2, Svelte 5, Tailwind 4, TypeScript, vitest, Playwright.

## Specs this plan implements

| Phase | Spec                                                                                                      |
| ----- | --------------------------------------------------------------------------------------------------------- |
| P0    | `docs/superpowers/specs/2026-07-30-simqx-foundation-design.md` (binding: §3 licence/provenance, §10 NFRs) |
| P1    | `2026-08-04-simqx-p1-core-runtime-identity-design.md`                                                     |
| P2    | `2026-08-04-simqx-p2-platform-services-design.md`                                                         |
| P3    | `2026-08-04-simqx-p3-inference-extensions-design.md`                                                      |
| P4    | `2026-08-04-simqx-p4-conversation-design.md`                                                              |
| P5    | `2026-08-04-simqx-p5-knowledge-retrieval-design.md`                                                       |
| P6    | `2026-08-04-simqx-p6-frontend-shell-design.md`                                                            |
| P7    | `2026-08-04-simqx-p7-vertical-domains-design.md`                                                          |
| P8    | `2026-08-04-simqx-p8-deployment-design.md`                                                                |

The per-domain behavioral requirements reports (`docs/superpowers/requirements/p1-identity.md` … `p8-deployment.md` in the SIM fork repo) are the normative behavior detail behind each spec; Task 1.2 copies them into the new repository under `docs/requirements/`.

## Global Constraints (binding on every task in every phase)

- **Clean-room (P0 §3.2):** no file, function, block or expression copied or transliterated from Open WebUI, any licence era; no reproduction of inherited DB schema, API paths, or config key names. Owner-authored SIM code (P7 domains, redaction engine, deployment designs) may be refactored in; `PROVENANCE.md` records origin per subsystem.
- **Licence tiers (P0 §3.5):** Tier C (GPL/AGPL in-process) prohibited; LGPL unmodified + replaceable only; GPL binaries subprocess/network only. CI licence gate blocks violations; `NOTICE` regenerated from resolved metadata.
- **No `exec`/`eval` at any privilege level; no `compile` on non-repository strings.**
- **No blocking calls on the event loop; one async HTTP client (httpx); no CPU-bound ML in web or io-worker processes** — NER/embeddings/parsing/transcription live on the ml-worker.
- **Free-threading-ready:** no module-global mutable state, no GIL-atomicity reliance, explicit thread pools; suite runs on 3.14t in CI (non-blocking gate).
- **Schema:** every relation a `ForeignKey` with explicit `ondelete` **and** mapped `relationship()`; JSON columns need written justification in the model docstring; messages normalized (no conversation blobs); UUIDv7 PKs.
- **State:** web nodes stateless; shared state only in Redis/Postgres; never >1 worker without Redis.
- **Naming:** package `simqx`; env vars `SIMQX_*`; no "webui"/"open_webui"/"Open WebUI" in any identifier, string, comment, log or doc.
- **Size:** modules ≳500 lines (backend) / ≳400 lines (frontend components) need review justification.
- **Security invariants (P2):** redaction fail-closed on external egress; audit rows carry entity counts only, never values; direct provider routes refuse un-dispatched policy-covered calls; force-local OCR/embeddings classified by destination.
- **Gate order:** disabled feature → 404 before permission → 403.
- **TDD:** every task writes its failing test first; commits are per-task, formatted (`ruff format` / prettier), and leave CI green.
- **Exactly one Alembic head at all times.**

## Milestones & sequencing

```
M1  P1 walking skeleton ships (auth + config + audit under Granian, all CI gates live)
M2  P2 platform services ship (storage, sockets, taskiq, outbox+projector, redaction-as-service, observability)
M3  P3 inference & extensions ship (dispatcher, hooks, MCP, workshop API)
M4  P4 conversation ships (normalized chats, streaming, channels)      ─┐ P4 → P6 chat
M5  P5 knowledge ships (docling, pgvector hybrid RAG)                   ├─ P5 ∥ P6 (P0 §11)
M6  P6 frontend shell ships (usable product end-to-end)                ─┘
M7  P7 vertical domains ship (meetings/simate, sales, calendar, notes, insight, automations)
M8  P8 deployment ships (profiles, offline media, backups, runbooks) → v1.0
```

P1→P2→P3 strictly ordered (the spine). P4 starts once P3's dispatcher contract freezes. P5 and P6 may run in parallel after P4's event protocol freezes. P7 domains are independently shippable in the order: meetings → sales → notes/calendar → insight/automations (Simate after meetings). P8 hardening runs alongside P7 with final verification last.

---

# Phase 1 — P1 Core Runtime & Identity (execution granularity)

Work in the **new private repository** (working name `simqx`; do NOT reuse the SIM fork repo — P0 requires `git init`). Every task below follows the same step cycle — _write failing test → run to see it fail → implement minimally → run to green → run `ruff format` → commit_ — abbreviated in tasks as "TDD cycle".

### Task 1.1: Repository bootstrap & governance files

**Files:**

- Create: `pyproject.toml` (project `simqx`, Python `>=3.14`, deps: litestar[standard], msgspec, sqlalchemy[asyncio], alembic, advanced-alchemy, granian, httpx, argon2-cffi, psycopg[binary], redis, structlog)
- Create: `LICENSE` (proprietary EULA), `NOTICE` (placeholder header; generated content arrives Task 1.9), `ENGINEERING.md` (clean-room rule verbatim from P0 §3.2–3.3), `PROVENANCE.md` (table: subsystem | origin | SIM source refs), `README.md`, `.gitignore`, `.python-version`
- Create: `simqx/__init__.py`, `simqx/core/__init__.py`, `simqx/platform/__init__.py`, `simqx/api/__init__.py`, `tests/__init__.py`

**Interfaces:**

- Produces: importable `simqx` package; `uv sync` reproducible env.

- [ ] Step 1: `git init`; author files; `uv sync`; commit `chore: bootstrap simqx repository and governance files`.

### Task 1.2: Requirements import & engineering docs

**Files:**

- Create: `docs/requirements/p1-identity.md` … `p8-deployment.md` (copied from the SIM fork repo's `docs/superpowers/requirements/`), `docs/specs/` (copies of P0–P8 specs)

- [ ] Step 1: Copy the eight requirement reports + nine specs; commit `docs: import behavioral requirements and approved specs`.

### Task 1.3: App factory, settings, error taxonomy, logging

**Files:**

- Create: `simqx/core/app.py` (`create_app() -> Litestar`), `simqx/core/env.py` (msgspec-typed `SIMQX_*` env settings), `simqx/core/errors.py` (problem-details exception hierarchy + handler), `simqx/core/logging.py` (structlog config)
- Test: `tests/core/test_app.py`, `tests/core/test_errors.py`

**Interfaces:**

- Produces: `create_app()`, `Env` struct (`env.database_url`, `env.redis_url`, `env.secret_key`, …), `SimqxError` base with `status`, `code`; RFC 9457 responses.

- [ ] Step 1 (TDD cycle): test `create_app()` serves `GET /api/v1/health/live` → 200; test an endpoint raising `NotFoundError` returns problem-details JSON with 404.
- [ ] Step 2: `granian --interface asgi simqx.core.app:app` smoke documented in README; commit.

### Task 1.4: Database layer & Alembic under advisory lock

**Files:**

- Create: `simqx/core/db.py` (async engine/session factory, UUIDv7 helper, timestamp mixin, naming conventions), `migrations/env.py`, `migrations/versions/0001_baseline.py` (empty baseline), `simqx/core/migrate.py` (advisory-lock `upgrade_to_head()`, fail-fast)
- Test: `tests/core/test_db.py`, `tests/core/test_migrate.py`

**Interfaces:**

- Produces: `get_session()` DI provider; `Base`, `uuid7()`, `TimestampMixin`; `upgrade_to_head(engine)`.

- [ ] Step 1 (TDD cycle): concurrent `upgrade_to_head()` from two connections applies once (advisory lock); failed migration raises and aborts.
- [ ] Step 2: single-head check script `scripts/check-heads.py`; commit.

### Task 1.5: Config registry & store

**Files:**

- Create: `simqx/core/config/registry.py` (`ConfigKey[T]` declaration: dotted name, msgspec type, default, section, secret flag, lock class; `register()`, unregistered-write rejection), `simqx/core/config/store.py` (snapshot cache, stampede lock, deep-copy reads, Redis pub/sub invalidation, on-conflict seeding, `locked_update()` row-lock helper), `simqx/core/config/crypto.py` (AEAD for secret values)
- Model: `config_entry` table in `migrations/versions/0002_config.py`
- Test: `tests/core/config/test_registry.py`, `test_store.py`, `test_crypto.py`

**Interfaces:**

- Produces: `await config.get(key)`, `await config.set(key, value, actor)`, `await config.export_all()`, `await config.import_all(payload)`, `ConfigLockedError` (→409 with reasons), invalidation channel name constant.

- [ ] TDD cycle per behavior: typed validation; secret encrypt/strip; snapshot invalidation across two store instances (fakeredis); seed race (two concurrent seeders, true insert count); locked write raises with all reasons; export includes stored truth, import names skipped keys. Commit per green suite.

### Task 1.6: Identity schema & repositories

**Files:**

- Create: `simqx/platform/identity/models.py` (account, credential, api_key, session_revocation, group, group_member, access_grant, oidc_provider_session, subadmin_section — per P1 spec data model, partial unique index on sysadmin), `repositories.py`
- Migration: `0003_identity.py`
- Test: `tests/platform/identity/test_models.py` (DB-level: second sysadmin rejected by the database; FK cascades; unique 5-tuple grants)

**Interfaces:**

- Produces: `Account`, `Role` enum (`sysadmin|subadmin|user`), `AccountState` enum, repository classes with typed finders.

- [ ] TDD cycle; the second-sysadmin test runs against real Postgres (testcontainers). Commit.

### Task 1.7: Password auth, tokens, sessions, revocation

**Files:**

- Create: `simqx/core/security/passwords.py` (argon2id, placeholder-hash timing defense, policy validation, `to_thread` hashing), `simqx/core/security/tokens.py` (JWT issue/verify, jti, revocation via Postgres + Redis read-through; usable outside HTTP DI), `simqx/platform/identity/services/auth.py` (sign-in with two-dimension rate limiting, sign-out, session info), `simqx/platform/identity/controllers/auth.py`, `simqx/platform/identity/guards.py` (authenticated → active → subadmin(section) → sysadmin)
- Test: `tests/platform/identity/test_auth.py`, `test_tokens.py`, `test_guards.py`

**Interfaces:**

- Produces: `POST sign-in`, `POST sign-out`, `GET session` endpoints; `issue_token(account) -> str`, `resolve_token(raw) -> Account`; guard factories `requires_section(name)`, `requires_sysadmin`.

- [ ] TDD cycle per behavior: unknown-account timing (placeholder verify called — assert via spy); per-email and per-IP budgets recorded independently, 429; revoked jti rejected after sign-out; revoked-before rejects older iats; httpOnly cookie flags. Commit.

### Task 1.8: Bootstrap, accounts admin, groups, permissions, grants

**Files:**

- Create: `simqx/platform/identity/services/bootstrap.py` (TOCTOU-safe first-sysadmin; recovery-token re-key path, audited), `services/accounts.py` (CRUD, state/role changes revoke sessions, fail-closed ordered pre-delete hooks registry), `services/groups.py`, `services/permissions.py` (registry-generated default document, OR-merge resolution, dotted point checks), `services/grants.py` (the platform grant filter: preserve-pre-existing, share-permission caps, shareable-group scoping), controllers for each
- Migration: none (uses 0003)
- Test: mirrored test modules incl. property tests for OR-merge (merge is monotone: adding a group never removes a permission)

**Interfaces:**

- Produces: `resolve_permissions(account) -> dict`, `check(account, "dotted.path") -> bool`, `filter_grant_replacement(actor, resource, proposed) -> list[Grant]`, `register_pre_delete_hook(fn)`; admin endpoints under the `users` section guard.

- [ ] TDD cycle; grants filter gets the full SIM-derived case matrix (autosave replay preservation, foreign-group strip, public-share cap). Commit per service.

### Task 1.9: CI pipeline & programme gates

**Files:**

- Create: `.github/workflows/ci.yml` (ruff, pytest 3.14 blocking, 3.14t tracked, svelte placeholder), `scripts/provenance-scan.py` (similarity of changed files vs local `upstream/v0.11.0` + `v0.6.5` checkouts; threshold config; PR-comment output), `scripts/licence-gate.py` (resolve + classify all deps; Tier C or unknown fails; regenerates `NOTICE`), `scripts/zero-import-gate.py`, `scripts/no-exec-gate.py` (AST walk), `.github/workflows/gates.yml`
- Test: `tests/gates/` (each gate fails on a planted violation fixture)

- [ ] TDD cycle per gate: plant an upstream file → provenance fails; add `pymupdf` to a fixture lockfile → licence gate fails; unused dep → zero-import fails; `eval` in fixture → no-exec fails. Wire into CI. Commit per gate.

### Task 1.10: OIDC + back-channel logout

**Files:**

- Create: `simqx/platform/identity/services/oidc.py`, `controllers/oidc.py`, SSRF-safe avatar fetch in `simqx/core/security/fetch.py`
- Test: `tests/platform/identity/test_oidc.py` against a dockerized dex/keycloak fixture

**Interfaces:**

- Produces: authorize/callback/backchannel endpoints; JIT provisioning per spec D-rules (never sysadmin via claims); provider session storage (encrypted).

- [ ] TDD cycle: full round-trip; JWKS rotate retry; domain allowlist; group sync with blocked patterns; backchannel logout invalidates a live session. Commit.

### Task 1.11: SCIM 2.0 subset

**Files:**

- Create: `simqx/platform/identity/scim/` (auth, filter grammar, users, groups, errors)
- Test: `tests/platform/identity/test_scim.py`

- [ ] TDD cycle: provision→rename→deactivate (state, never role)→delete cascade; admin-demotion guard; uniform SCIM errors; pagination clamps. Commit.

### Task 1.12: Audit plane

**Files:**

- Create: `simqx/platform/audit/` (event catalog for auth/account/group/config families, `audit_event` model + migration `0004_audit.py`, HTTP audit middleware, structlog sink, webhook sink interface stub)
- Test: `tests/platform/audit/`

**Interfaces:**

- Produces: `publish(event, actor, subject, source, data)` (raises on unknown event name); middleware wired into `create_app()`; query endpoint under the `audit` section.

- [ ] TDD cycle: always-audit auth endpoints; password masking; metadata-only payload lint (a test walks every catalogued event's schema for banned keys). Commit.

### Task 1.13: P1 exit verification

- [ ] Run the nine P1 spec verification checks (Granian N-worker auth smoke, 3.14t suite, concurrent migrations, DB-level second-sysadmin rejection, subadmin refused sysadmin surfaces, gate self-tests, OIDC round-trip, SCIM smoke, audit completeness).
- [ ] Record results in `docs/verification/p1.md`; tag `v0.1.0`; **request user review before Phase 2**.

---

# Phase 2 — P2 Platform Services (task granularity)

- [ ] **Task 2.0**: Expand the P2 spec into a per-task plan (this format) and get it approved.
- [ ] **Task 2.1 Storage**: four-op provider interface + local/S3/GCS/Azure backends (streaming uploads, staging, post-write size enforcement, identity tags, prefix-scoped delete-all) + file service (naming, hash, status SSE, type-routing hooks, re-auth before auto-link). Provider matrix tests (minio/fake-gcs/azurite).
- [ ] **Task 2.2 Events + outbox**: catalog module conventions, sanitizing envelope, outbox table + migration, Taskiq relay with per-aggregate ordering, dead-letter surface, webhook sink with filters/targeting.
- [ ] **Task 2.3 Realtime gateway**: python-socketio mount, P1 token resolution, session pool + reaper, per-user rooms, Redis manager with local-recipient filtering, force-disconnect wiring into P1 role/state changes, socket caller with session-ownership check.
- [ ] **Task 2.4 CRDT service**: Yjs update log, compaction, debounced persistence, reverse index, the three security invariants with regression tests (canonicalize-before-authz, per-update write check, evict-before-broadcast).
- [ ] **Task 2.5 Tasks tier**: Taskiq app factory, distributed cancellable registry (stop-one/all, cross-worker), RRULE scheduler source (owner timezone, clock alignment, atomic claim, run-time re-gating), scoped run tokens via P1, retention-sweep registration API.
- [ ] **Task 2.6 ml-worker**: service skeleton (same repo, own entrypoint + image target), sidecar contract (bearer, health with model/device/warm), embeddings + NER hosting; CI boundary test (web package importing ml stack fails).
- [ ] **Task 2.7 Redaction refactor**: port SIM's engine (owner code) onto the ml-worker; preserve the behavior list in P2 spec D8 verbatim; carry both invariant suites into CI as blocking; policy surface on the `privacy` subadmin section; counts-only user notification event; compliance report + retention pruning.
- [ ] **Task 2.8 Graph projector**: Neo4j driver module (optional-store degradation), uniqueness ensure, outbox consumer with idempotent upserts, full-rebuild command, lag metric; query-service skeleton with allowlisted sort keys + response caps (contracts filled by P7).
- [ ] **Task 2.9 Observability**: liveness/readiness/db-probe (probe-session isolation test), OTel opt-in with pinned attribute module, HTTP metrics, user gauges, LGTM compose overlay.
- [ ] **Task 2.10**: P2 exit verification per spec (two-instance socket tests, outbox kill/rebuild, redaction suites in CI, readiness flips) → `docs/verification/p2.md`; tag `v0.2.0`; user review.

# Phase 3 — P3 Inference & Extensions (task granularity)

- [ ] **Task 3.0**: Expand P3 spec into a per-task plan; approve.
- [ ] **Task 3.1 Connections + adapter**: connection records CRUD + verify probes; canonical completion DTO; OpenAI-compatible adapter with provider quirk modules (Anthropic, Azure, reasoning params, Responses-API conversion, llama.cpp); error contract with provider-failure events.
- [ ] **Task 3.2 Model registry**: aggregation + overlay (override/preset), metadata defaults, capabilities, params application with template variables, grant ACL with base-chain checks, params stripping, Redis-backed multi-worker cache.
- [ ] **Task 3.3 Dispatcher core**: the choke point (resolve → ACL → redact → route → restore), direct-route refusal wiring, task-model selection (local/external slots, substitution-only ACL bypass), Responses-mode restore path. Extend the P2 choke-point suite.
- [ ] **Task 3.4 Pre-dispatch pipeline**: ordered named stages per spec (params, DB reload, compaction, item→message conversion with reasoning replay, variables, folder/model knowledge stubs, hook inlets, feature flags, skills, tool resolution, RAG seam for P5, hygiene).
- [ ] **Task 3.5 Stream handler**: output-item builder (delta batching, reasoning capture incl. tag dialects, usage merge, cancellation shield persistence, mid-stream errors), completion side effects (outlets, generated-task background jobs, push/webhook seam).
- [ ] **Task 3.6 Hooks**: contract document + msgspec schemas (manifest/inlet/stream/outlet/pipe), registry + health + ordering + failure policy + per-invocation audit, reference Python hook + SDK package, conformance suite, compose profile.
- [ ] **Task 3.7 Tool registry + loop**: unified spec/callable/source interface; native FC loop (iteration cap, JSON-split workaround, lenient args, RAG restore-and-reapply); prompt-mode fallback; result normalization + citation extraction; builtin gating (declarative four-way AND); client-side direct tools over the socket caller.
- [ ] **Task 3.8 MCP + OpenAPI servers**: pooled MCP sessions (streamable-HTTP + stdio, OAuth 2.1 dynamic/static, list-changed), content normalization; OpenAPI tool-server ingestion/execution/auth per spec; per-server grants + filters.
- [ ] **Task 3.9 Images + skills**: engine registry (generate/edit), capability veto at config resolution (never-write, export-truth), chat integration silent no-op; skills documents + mention resolution.
- [ ] **Task 3.10 Workshop API**: sysadmin-only controllers for all sections, import/export, audit on every mutation; subadmin-403 matrix test.
- [ ] **Task 3.11**: P3 exit verification per spec → `docs/verification/p3.md`; tag `v0.3.0`; user review. **Freeze: dispatcher + event contracts.**

# Phase 4 — P4 Conversation (task granularity)

- [ ] **Task 4.0**: Expand P4 spec into a per-task plan; approve.
- [ ] **Task 4.1 Message store**: chat/message/chat_file/tag models + migrations; tree service with property-tested invariants (D2); merge-union autosave semantics; edge sanitization.
- [ ] **Task 4.2 Chat lifecycle**: CRUD, archive/pin, folders (hierarchy, sharing, subtree delete rules), clone, import/export (NDJSON streaming), compaction endpoint, admin-access switch with audit.
- [ ] **Task 4.3 Streaming integration**: task registry wiring (chat-active events, multi-model fan-out, stop semantics), event protocol v1 module (typed vocabulary + persistence semantics), persistence modes, cancel-shield partials, push/webhook on inactive.
- [ ] **Task 4.4 Sharing**: snapshot store, refresh, grant-gated viewer endpoint, unshare-revokes-all.
- [ ] **Task 4.5 Channels**: types with DM dedup, membership + last-read unread counts, one-level threads, reactions, batched sidebar query, realtime rooms + temp-id echo, webhooks (manager-gated, tokened public post), AI participation via the dispatcher bridge.
- [ ] **Task 4.6 Search + tags**: FTS/trigram search with filter-prefix parsing and snippets; tag vocabulary with GC; 100%-of-messages reachability test.
- [ ] **Task 4.7 Prompts + memories**: prompt library with version history (diff/rollback/protected-active); memories (personal + org, vector sync via ml-worker, batch ops, relevance threshold, 404-before-403).
- [ ] **Task 4.8**: P4 exit verification per spec (worker-kill mid-stream, tab-close survival, channel AI turn, share snapshot, search) → `docs/verification/p4.md`; tag `v0.4.0`; user review. **Freeze: event protocol v1.**

# Phase 5 — P5 Knowledge & Retrieval (task granularity; may run parallel to Phase 6)

- [ ] **Task 5.0**: Expand P5 spec into a per-task plan; approve.
- [ ] **Task 5.1 pgvector store**: chunk table + migrations, collection naming + prefix access policy module (deny-unknown), native hybrid query, at-rest encryption option.
- [ ] **Task 5.2 Ingestion**: loader dispatcher (Docling service client, native fallbacks, auto hybrid PDF/vision-OCR with reachability probes + one-loud-log + native retry), chunking (recursive default, markdown pre-split + min-merge, hash dedup), embedding via ml-worker (prefixes, batching), processing tasks + SSE status.
- [ ] **Task 5.3 Knowledge bases**: KB service (grants, directories, meta-embedding, batch add with warnings, update stale-beats-empty, reindex, reset, delete contract), pending files SSE, sync-diff + cleanup API, admin export.
- [ ] **Task 5.4 Retrieval + RAG contract**: query service (hybrid, rerank via ml-worker, threshold), the typed-item RAG stage plugged into P3's seam (modes, query generation, dedup, citation template, per-item failure isolation).
- [ ] **Task 5.5 Web**: SSRF policy module (P2 classifier reuse), search dispatch (SearXNG/Tavily/DDG), loaders (safe HTTP, Playwright, Crawl4AI), site crawl with frontier re-validation, YouTube transcripts, bypass modes, ephemeral collections.
- [ ] **Task 5.6 External knowledge + external DB tool**: per spec D11/D12 with all carried audit fixes.
- [ ] **Task 5.7**: P5 exit verification per spec → `docs/verification/p5.md`; tag `v0.5.0`; user review.

# Phase 6 — P6 Frontend Shell (task granularity; may run parallel to Phase 5)

- [ ] **Task 6.0**: Expand P6 spec into a per-task plan; approve.
- [ ] **Task 6.1 Scaffold**: SvelteKit app, Tailwind 4 tokens, pre-hydration theme script, generated API client from Litestar OpenAPI, lint rules (no raw fetch, component size), CI (svelte-check, vitest, i18n parse, a11y gate, bundle budget).
- [ ] **Task 6.2 Design system**: primitives library + icon set + toasts + dynamic schema form; axe smoke harness.
- [ ] **Task 6.3 Auth + shell**: `/auth` flows (password, OIDC, first-boot setup), app layout with three-tier nav, sidebar (folders/pins/paginated chats), dock slot contract, overlay manager, shortcuts registry, global search modal.
- [ ] **Task 6.4 Chat core TS**: session controller (DAG property tests), transport (protocol v1 client, delta assembly, queues, reconnect), capability resolver — all headless-tested.
- [ ] **Task 6.5 Chat UI**: rendering stack (markdown/KaTeX/mermaid/code-run/artifacts/citations/follow-ups/multi-model), message actions, input core + command providers + attachment pipeline, model selector, controls drawer, share/export.
- [ ] **Task 6.6 Settings + admin**: settings registry (user modal + admin sections from one definition), Administration sections (Users, Audit), System (Settings from config registry policy incl. lock advisories, Workshop UIs for P3 surfaces).
- [ ] **Task 6.7 Realtime + PWA**: socket client (heartbeat, reconnect toasts, tab election, session-targeted checks), push service worker, manifest, mobile behaviors.
- [ ] **Task 6.8**: P6 exit verification per spec (Playwright E2E matrix, a11y ≥95, budgets) → `docs/verification/p6.md`; tag `v0.6.0` — **first end-to-end usable SIMQX**; user review.

# Phase 7 — P7 Vertical Domains (task granularity; domains independently shippable)

- [ ] **Task 7.0**: Expand P7 spec into per-domain plans (meetings+audio, simate, sales+connectors, calendar, notes, insight+evaluations+analytics, automations); approve each before its build.
- [ ] **Task 7.1 Shared services**: chunked durable upload service (audit invariants, property tests), headless completion API, ML sidecar contract module, agent-worker trust tokens.
- [ ] **Task 7.2 Meetings + audio platform**: entities/migrations, three capture paths, LiveKit integration with server-side finisher, processing pipeline (STT ∥ diarization → align → speaker map), pyannote + MOSS sidecars, voiceprints with POPIA consent lifecycle (P1 pre-delete hook), presets, minutes/translation/email, retention sweeps, TTS/STT registries + resolver, transcription jobs, Kokoro G2P route per D6 (subprocess floor + benchmark), frontend surfaces (Comms section, recorder with mobile invariants, dock call view).
- [ ] **Task 7.3 Simate**: worker deployable (VAD/turn/STT/TTS local, bench harness), backend brain endpoints (1:1 + meeting-scoped), session store, dispatch, floating panel + meeting mode UI, two-phase confirm writes.
- [ ] **Task 7.4 Sales**: Postgres entities + migrations, outbox events, projector contracts filled (P2 D8), graph query parity fixtures vs SIM reference dataset, field capture (PWA flows, offline queue), ingestion wizard, sync collectors (folder/Xero) on Taskiq, dashboard, AI reports + forecasting tool + reports-as-notes, explorer, evaluations projection; Xero + ERPNext connectors (encrypted credentials, builtin tools, triple gating); Field/Insight/Datahub frontend sections.
- [ ] **Task 7.5 Calendar + notes**: calendar (RRULE events, RSVP, reminders via P2 alerts, LLM tools); notes (editor, folders, versions, exports, AI enhance, per-note chat, CRDT via P2 with revocation eviction, note tools); Desktop section UI.
- [ ] **Task 7.6 Insight + evaluations + analytics + automations**: analyze modes via headless completion; client evaluation token links + dashboards; usage analytics from the normalized store; automations (RRULE, limits, run history, notifications) + UI.
- [ ] **Task 7.7**: P7 exit verification per spec (domain-by-domain) → `docs/verification/p7.md`; tag `v0.7.0`; user review.

# Phase 8 — P8 Deployment (task granularity; hardening runs alongside Phase 7)

- [ ] **Task 8.0**: Expand P8 spec into a per-task plan; approve.
- [ ] **Task 8.1 Images**: multi-stage Dockerfile (layer order per D4), model prefetch, wheel-provenance gate, profile bake + self-verification, profile-aware build script (cache cap, free-space preflight, HF BuildKit secret).
- [ ] **Task 8.2 Compose topology**: production compose + profile overlays (airgap internal network + edge proxy, localnet), sidecar services with VRAM budget table, network-per-risk for the crawler, RTC/ERPNext/imagegen/LGTM overlays.
- [ ] **Task 8.3 Profile enforcement**: runtime mismatch refusal, boot self-healing audit, airgap env-template + grep gate, `verify-airgap` + `verify-image` scripts, dual-language endpoint-rule vector suite.
- [ ] **Task 8.4 CI completion**: full backend pytest in CI (sharded; redaction suites blocking), release-from-CHANGELOG, GHCR multi-arch + SBOM attestation, verify-image matrix in release pipeline.
- [ ] **Task 8.5 Ops**: startup contract (secret rotation, port refusal, worker/Redis enforcement), backups (scheduled pg_dump + off-volume copy + restore drill + sysadmin health surface), host installer (systemd, proxy vhosts, drift check), security headers with enforced CSP, break-glass runbook + drill.
- [ ] **Task 8.6 Offline media**: bundle tool (real compose, seeded volumes, checksums, generated installer, profile-mismatch refusal).
- [ ] **Task 8.7**: P8 + P0 §13 full verification sweep → `docs/verification/p8.md`; tag **`v1.0.0`**.

---

## Self-review record (plan vs specs)

- Every P0 §13 verification check maps to a task: 1→1.13, 2→1.9/1.13, 3→1.4, 4→1.6, 5→3.10/1.13, 6→1.9, 7→1.9, 8→1.9, 9→1.9/8.4.
- Every P0 §11 deliverable line is covered by its phase; P0 §14 (Kokoro G2P) is resolved in P7 Task 7.2 per spec D6.
- Sage Business Cloud connector deliberately dropped (P7 spec D11) — recorded here so the omission is visible, not accidental.
- LDAP and trusted-header auth deferred by P1 spec decision (OIDC covers target deployments) — revisit when a client requires them.
- Jetson/edge deferred per P8 spec D15; SIM continues to serve edge installs.

## Execution notes

- One phase = one review gate with the user; do not start phase N+1's build before phase N's verification doc is accepted (P5/P6 parallelism excepted).
- Each phase-expansion task (N.0) produces a plan in `docs/plans/` of the new repo following this same format at full bite-size granularity.
- Provenance discipline: any task refactoring SIM-authored code updates `PROVENANCE.md` in the same commit; the provenance CI scan runs regardless.
