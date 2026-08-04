# SIMQX P1 — Core Runtime & Identity (Design Spec)

**Status:** draft for approval
**Date:** 2026-08-04
**Sub-project:** P1 of the SIMQX programme. Foundation: [2026-07-30-simqx-foundation-design.md](2026-07-30-simqx-foundation-design.md) (P0). Everything in P0 §3 (licence & provenance policy) and §10 (non-functional requirements) is binding here and is not restated in full.
**Depends on:** nothing (this is `git init`). **Blocks:** P2–P8.

---

## Goal

A running, authenticating SIMQX and nothing else — the walking skeleton. `simqx`
starts under Granian with N workers, serves authenticated requests through
Litestar, persists through async SQLAlchemy/Alembic, and enforces the P0 role
model (exactly one sysadmin, scoped subadmins, group-resolved users). The
framework bet (Litestar + msgspec) is validated on real auth, config and
persistence before anything else depends on it.

## Clean-room note (binding)

SIM's identity, auth and config code is **Open WebUI-derived** (auths.py,
users.py, groups.py, scim.py and config.py all descend from upstream). None of
it may be refactored into SIMQX. P1 is therefore **authored fresh**, against
behavioral requirements extracted from SIM (recorded in the P1 requirements
report). SIM's _runtime behaviors_ — timing defenses, TOCTOU-safe bootstrap,
rate-limit shape, config cache semantics — are carried as requirements; its
schema, API paths and config key names are explicitly not.

## Locked decisions

| #   | Decision         | Choice                                                                                                                                                                                                                                                                                                                          | Rationale                                                                            |
| --- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| D1  | Framework        | **Litestar 2.x + msgspec**, controllers + layered DI, `advanced-alchemy` repositories                                                                                                                                                                                                                                           | P0 §4.4                                                                              |
| D2  | Server           | **Granian, ASGI mode**, workers = cores, no gunicorn layer                                                                                                                                                                                                                                                                      | P0 §4.1                                                                              |
| D3  | ORM              | **SQLAlchemy 2.0 async + Alembic**; every relation a real `ForeignKey` with explicit `ondelete` **and** a mapped `relationship()`; JSON columns need written justification in the model docstring                                                                                                                               | P0 §5.1                                                                              |
| D4  | Python           | **3.14**, free-threading-ready code; CI also runs the suite on **3.14t** (non-blocking gate at first)                                                                                                                                                                                                                           | P0 §4.2                                                                              |
| D5  | Roles            | `sysadmin` / `subadmin` / `user` as a role enum on the account; **exactly one sysadmin enforced by a partial unique index**, not by convention                                                                                                                                                                                  | P0 §6; kills SIM's env-email super-admin and earliest-row "primary admin" heuristics |
| D6  | Account state    | Separate `state` field (`active` / `pending` / `disabled`) orthogonal to role — SIM's `pending` role becomes a state                                                                                                                                                                                                            | Role ≠ lifecycle; fixes role/state conflation                                        |
| D7  | Sessions         | JWT (HS256, jti+iat, configurable lifetime) in **httpOnly** cookies on every flow including OIDC callback; revocation persisted in **Postgres** (Redis as read-through cache), never silently degraded                                                                                                                          | Fixes SIM's XSS-readable OAuth cookie and Redis-only revocation                      |
| D8  | Passwords        | **argon2id only** (no bcrypt legacy); placeholder-hash timing defense; length/policy validation; hashing via `asyncio.to_thread`                                                                                                                                                                                                | Clean slate; keeps CWE-208 defense                                                   |
| D9  | API keys         | Multiple named keys per user, **hashed at rest** (argon2id, prefix+checksum lookup), expiry and last-used enforced, optional endpoint allowlist matched on raw ASGI path                                                                                                                                                        | Fixes SIM's single plaintext retrievable key                                         |
| D10 | OIDC             | First-class: role/group claim mapping, domain allowlist, merge-by-email opt-in, encrypted server-side token sessions, back-channel logout, RP-initiated logout                                                                                                                                                                  | Parity with SIM's mature OAuth surface                                               |
| D11 | SCIM             | SCIM 2.0 subset (users + groups, filter grammar parsed properly), static-token auth (constant-time), admin-demotion guard, fail-closed deprovisioning                                                                                                                                                                           | Enterprise fit (P0 §6)                                                               |
| D12 | Permissions      | Instance default **permission document** + per-group overrides, deep boolean OR-merge, most-permissive wins — kept as SIM has it, but generated from **one** typed registry (single source of truth), and documented as a hard invariant: groups can only grant, never revoke                                                   | Fixes triple-definition drift; keeps a model admins already understand               |
| D13 | Subadmin scoping | Named admin sections (initially: `users`, `audit`; later sub-projects register their own). Every admin controller declares its section; a Litestar guard enforces it. Customisation/extensibility surfaces (Workshop, MCP, Hooks, providers, system settings) accept **sysadmin only**                                          | P0 §6, §8 governing rule                                                             |
| D14 | Config           | DB-backed per-key dotted store with process-wide snapshot cache, Redis pub/sub cross-worker invalidation, conflict-safe seeding, per-key row locks — behind a **declarative config registry** (key, msgspec type, default, section, secret flag, lock class) that generates validation, the admin API surface and the UI policy | Keeps SIM's proven runtime; fixes its ~30 hand-written form↔key tables               |
| D15 | Audit            | Two planes from day one: structured HTTP audit log (levels, always-audit auth endpoints, password masking) **and a queryable Postgres audit table** for domain events (actor, subject, source, metadata-only payload — counts and field names, never content)                                                                   | Fixes SIM's log-file-only trail; POPIA-grade accountability                          |
| D16 | Signup           | Closed by default. Users arrive via sysadmin creation, SCIM, or OIDC JIT-provisioning (each independently switchable). No public self-signup surface at all in P1                                                                                                                                                               | Enterprise deployments; removes SIM's signup-gating maze                             |
| D17 | Bootstrap        | First start with an empty DB: sysadmin created from env-supplied email+password (or printed one-time setup token), TOCTOU-safe (insert, then count-check, then promote); refuses to run setup if any account exists                                                                                                             | Keeps SIM's race-safe bootstrap without its stale-config traps                       |
| D18 | IDs              | UUIDv7 primary keys throughout                                                                                                                                                                                                                                                                                                  | Sortable, index-friendly, no upstream resemblance                                    |

## Structure delivered by P1

Per P0 §9, P1 creates the repository skeleton everything else fills in:

```
simqx/
  core/        app factory, settings/env, config registry + store, DI providers,
               logging, error taxonomy, security primitives (hashing, JWT, crypto)
  platform/
    identity/  models, repositories, services, controllers, guards
               (users, credentials, groups, grants, sessions, oidc, scim, apikeys)
    audit/     audit models, event catalog, sinks (db, log, webhook stub)
  api/         router assembly only — thin, one wiring point that stays small
  migrations/  alembic env + versions (advisory-lock serialised)
tests/         mirrors the package; suite runs on 3.14 and 3.14t
ENGINEERING.md PROVENANCE.md LICENSE NOTICE
```

Repository governance files land in the first commit: proprietary `LICENSE`,
`NOTICE` (generated), `ENGINEERING.md` (clean-room rule, P0 §3.3),
`PROVENANCE.md` (per-subsystem origin ledger — P1 entries all read "authored
fresh; behavioral requirements from SIM").

## Conceptual data model

All tables: UUIDv7 PK, created/updated timestamps (UTC, server-side), real FKs.

- **account** — email (citext unique), display name, role enum, state enum,
  avatar ref, timezone, locale, profile fields, last-active (throttled,
  written out-of-request). Partial unique index: `role = 'sysadmin'`.
- **credential** — 1:1 account FK (cascade), argon2id hash, rotated-at.
  Created in the same transaction as the account.
- **api_key** — account FK, name, key-prefix (lookup), key-hash, expiry,
  last-used, optional endpoint allowlist, revoked flag.
- **session_revocation** — jti, account FK, reason, expires-at (self-purging);
  plus per-account revoked-before timestamp for back-channel logout.
- **group** — name, description, owner FK, share mode, permission document
  (JSON — justified: it is a document by nature, validated against the
  registry-generated schema on write).
- **group_member** — group FK + account FK, unique pair, cascade both ways.
- **access_grant** — the platform-wide ACL P2+ resources will use:
  resource type, resource id, principal (user/group/public), permission
  (read/write), unique 5-tuple. Ships in P1 because identity owns it; first
  consumers arrive in P2. Grant-write filtering rules (preserve pre-existing
  grants on replay; share-permission caps; group grants only from the caller's
  shareable groups) are implemented here as **one** service every future
  resource controller must use.
- **oidc_provider_session** — account FK, provider, encrypted token payload
  (AEAD, key from dedicated env var), expiry; per-(account, provider) cap;
  undecryptable rows self-delete on read.
- **subadmin_section** — account FK + section name, unique pair (subadmin
  scoping is data, not a permission-document leaf — it must be assignable only
  by the sysadmin and never reachable through group OR-merge).
- **config_entry** — dotted key PK, JSON value (justified: heterogeneous typed
  registry values), updated-at.
- **audit_event** — event name, actor FK (nullable for system/scim), subject
  type+id, source enum, metadata JSON (justified: shape varies per event;
  content-free by rule), request id, occurred-at. Indexed on (event, occurred-at)
  and (actor, occurred-at).

## Behaviors

### AuthN

- Password sign-in: two-dimension rate limiting (per-email tight, per-IP loose,
  both always recorded, never short-circuited), placeholder-hash verify on
  unknown/disabled accounts, generic error to client.
- Session issue: JWT in httpOnly cookie (SameSite=Lax default, secure
  configurable); session-info endpoint returns identity + resolved effective
  permissions + role; sign-out persists jti revocation.
- Every request: bearer header or cookie; API-key prefix routes to the API-key
  path (re-checking the global toggle, per-user feature permission, expiry, and
  endpoint allowlist); revocation checked from cache-through-Postgres.
- WebSocket handshakes (arriving in P2) resolve users through the same token
  service with the same revocation semantics — the service is designed for
  callers outside the HTTP dependency chain.
- OIDC: authorization-code flow; JWKS cache with one-shot evict-and-retry on
  signature failure; sub required, email required + lowercased + domain
  allowlist; account resolution by (provider, sub) then opt-in merge-by-email;
  JIT provisioning (state `active`, role `user`) only when enabled; role-claim
  mapping may never demote or promote to sysadmin; group-claim sync with
  blocked-pattern exemptions; avatar fetch through an SSRF-safe pipeline.
  Back-channel logout validated per OIDC BCL 1.0 (issuer→JWKS→aud→events→no
  nonce), revokes provider sessions and stamps revoked-before.
- No LDAP and no trusted-header auth in P1. Both are deferred until a client
  deployment needs them; the token service leaves room for additional
  verifiers. (SIM parity gap accepted deliberately — OIDC covers the target
  enterprise deployments.)

### AuthZ

- Dependency ladder as Litestar guards: authenticated → active → subadmin
  (section) → sysadmin.
- Effective permissions: registry defaults ⊕ OR-merge of the account's group
  documents, backfilled so every registry key exists; dotted-path point checks;
  missing path = deny. Sysadmin bypasses point checks; subadmin does **not**
  (sections gate admin surfaces; feature permissions still resolve normally).
- Role changes and state changes revoke live sessions (revoked-before stamp)
  and will disconnect sockets once P2's gateway exists (interface reserved).
- Account deletion is fail-closed and ordered: future domains register
  pre-delete hooks (P7's voiceprint erasure will be one); any hook failure
  aborts the deletion.

### SCIM

- Bearer static token (constant-time compare) + enable flag + provider name.
- Users: list/filter (real filter grammar: eq on userName/externalId), create
  (409 on duplicates; active↔state mapping — never role), replace/patch, delete
  → the fail-closed deletion cascade. Admin-demotion guard: SCIM can never
  change a sysadmin/subadmin role.
- Groups: CRUD + membership diff patches, publishing membership audit events
  with `source=scim`.
- Uniform SCIM error bodies everywhere, correct status codes (404 for missing).

### Config

- Registry declares every key: dotted name, msgspec type, default, section,
  secret flag, lock class. Unregistered keys cannot be written.
- Store: whole-table snapshot cache per process (deep-copied containers on
  read), cold-start stampede lock, Redis pub/sub invalidation on committed
  writes (Redis failure never fails a write), insert-on-conflict seeding,
  per-key SELECT-FOR-UPDATE read-modify-write helper.
- Secret-flagged values AEAD-encrypted at rest, stripped from API responses.
- Export returns the full raw table (backups record what the admin configured);
  import upserts and _names_ skipped keys rather than failing the restore.
- Lock classes exist in the registry from P1 (deployment profiles arrive in
  P8); a locked write is a typed 409 carrying every reason — never a silent
  skip.

### Audit

- HTTP middleware: levels none/metadata/request/request+response; auth
  endpoints always audited; bodies size-capped; secrets masked; reuses the
  request's resolved identity.
- Domain events: typed catalog (P1 ships the auth/account/group/config
  families); every event → `audit_event` row + structured log; webhook sink
  interface defined but delivery deferred to P2 (needs the task runner).
- Payload rule (binding, from SIM's redaction discipline): metadata only —
  counts, field names, ids; never message content, never PII values.

## API shape

Versioned base path (`/api/v1/…`), msgspec DTOs everywhere, RFC 9457 problem
details for errors, correct status codes (404 for absent resources, 403 for
authorisation failures, 401 only for authentication failures). OpenAPI schema
generated by Litestar and treated as the contract for P6's typed client. Exact
route names are the plan's concern; the binding rule is P0 §3.2 — no inherited
path shapes.

## Non-functional acceptance (from P0 §10, P1-scoped)

- No blocking call on the event loop: one async HTTP client (httpx) for OIDC;
  hashing in threads; no `requests`, no `time.sleep`.
- No module-global mutable state; caches are explicit and thread-safe (the
  config snapshot is the reference implementation).
- Modules stay under ~500 lines or carry a review justification.
- Every direct dependency imported by first-party code; licence tiers per P0
  §3.5 (P1's stack is Tier A throughout except `psycopg` Tier B).

## CI delivered by P1 (gates for the whole programme)

1. `ruff format --check` + `ruff check` (full ruleset, not just F).
2. pytest on 3.14 (blocking) and 3.14t (non-blocking, tracked).
3. **Provenance scan**: similarity of changed files against local checkouts of
   `upstream/v0.11.0` and `v0.6.5`; threshold breach fails; override requires a
   written justification recorded in the PR.
4. **Licence gate**: resolve + classify every direct and transitive dependency;
   Tier C or unclassified fails; `NOTICE` regenerated and diff-checked.
5. **Zero-import gate**: a direct dependency no first-party module imports
   fails the build.
6. **No-exec gate**: any `exec`/`eval`, or `compile` on non-repository strings,
   fails (`re.compile` on literals exempt).
7. Alembic single-head check; migration up-and-down smoke from empty DB under
   two concurrent starters (advisory lock).

## Verification (P0 §13, restated as P1 exit criteria)

1. Granian serves authenticated requests with N workers; kill -9 of a worker
   is survived (stateless check).
2. Suite green on 3.14; 3.14t suite runs and its result is visible in CI.
3. Migrations from empty→head under concurrent worker start.
4. The database — not application code — rejects a second sysadmin.
5. A subadmin holding every section is still refused every sysadmin-only
   surface (config write, future Workshop/extension mounts return 403).
6. Provenance gate demonstrably fails on a deliberately introduced upstream
   file; licence gate demonstrably fails on a deliberately added `pymupdf`.
7. OIDC round-trip against a test IdP (dex or keycloak in compose): login,
   JIT-provision, group sync, back-channel logout invalidating a live session.
8. SCIM conformance smoke: provision → rename → deactivate → delete, with the
   deactivate mapping to state and never touching role.
9. Audit: every auth mutation in the run above appears in `audit_event` with
   content-free payloads.

## Risks

| Risk                                                                 | Mitigation                                                                                                                                                                                       |
| -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Litestar unfamiliarity slows the skeleton                            | P1 is deliberately small; controllers/DI/guards are exercised on ~10 endpoints before anything scales                                                                                            |
| One-sysadmin constraint too rigid for operations (vacation, lockout) | Break-glass: env-supplied recovery token path that can re-key the sysadmin credential, itself audited                                                                                            |
| OR-only permission merge proves insufficient for a client            | Accepted for parity; the registry design leaves room for deny-precedence later without schema change                                                                                             |
| Fresh-authored auth is security-critical                             | The P1 requirements report's "keep" list is a review checklist; pen-test style tests (timing, rate-limit, revocation, SCIM demotion, grant filtering) are part of the suite, not an afterthought |
