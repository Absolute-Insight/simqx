# SIMQX P2 — Platform Services (Design Spec)

**Status:** draft for approval
**Date:** 2026-08-04
**Sub-project:** P2 of the SIMQX programme. Foundation: [2026-07-30-simqx-foundation-design.md](2026-07-30-simqx-foundation-design.md) (P0).
**Depends on:** P1 (identity, config registry, audit, access grants). **Blocks:** P3–P8 (everything consumes these services).

---

## Goal

The shared machinery every domain stands on: object storage, the realtime
socket gateway, the domain event bus with a transactional outbox, the Taskiq
task/scheduling tier, the graph projector, POPIA redaction as a platform
service, and observability. After P2, a domain team adds a feature by writing
models + services + controllers and _declaring_ its events, tasks, rooms and
storage use — never by building infrastructure.

## Clean-room note (binding)

Storage, socket and scheduling code in SIM is Open WebUI-derived → authored
fresh here from the P2 requirements report. **POPIA redaction is SIM-authored
(owner copyright)** → refactored in, behavior-preserving, with its two
invariant test suites carried and made CI-blocking. The graph query contracts
are SIM-authored requirements; the projector is new machinery decreed by P0.

## Locked decisions

| #   | Decision           | Choice                                                                                                                                                                                                                                                                            | Rationale                                                    |
| --- | ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------ |
| D1  | Storage            | One provider interface with exactly four operations (upload, fetch-to-local-path, delete-one, delete-all); backends: local, S3-compatible, GCS, Azure; cloud writes stage through local disk; **streaming uploads** (no whole-file buffering); SHA-256 recorded for sync diffing  | SIM's proven shape + its known memory defect fixed           |
| D2  | Realtime           | **python-socketio (MIT) mounted on the ASGI app**; Redis pub/sub manager with local-recipient filtering; per-user, per-channel and per-document rooms; heartbeat-reaped session pool in Redis                                                                                     | P0 §2.7 carries this forward as a principle                  |
| D3  | Background work    | **Taskiq** (Redis broker + result backend): ad-hoc tasks, a distributed cancellable task registry, and a scheduler source evaluating **RRULE in the owner's timezone** with atomic skip-locked claims. The Redis leadership lease is deleted — the queue makes it unnecessary     | P0 §5.5                                                      |
| D4  | Worker topology    | Two worker classes: **io-workers** (same image as web, run Taskiq consumers for orchestration jobs) and the **ml-worker service** (separate deployable owning CPU/GPU-bound work: NER, embeddings, document parsing, transcription) reached only through task queues or local RPC | P0 §4.2 rule 2: no CPU-bound work in the web process         |
| D5  | Event bus          | Frozen, validated event catalog (publishing an unknown name raises); sanitizing envelope (sensitive-key stripping, actor allowlist, 1000-char truncation); sinks: audit table (P1), filtered/targeted admin webhooks, and the outbox                                              | Report §7; the integration backbone                          |
| D6  | Outbox             | **Transactional outbox table**: domain writes that must project (graph, future search/BI) insert an outbox row in the same transaction; a Taskiq-driven relay dispatches rows at-least-once with ordering per aggregate; consumers are idempotent                                 | P0 §5.3                                                      |
| D7  | Graph              | **Postgres is the source of truth; Neo4j (Community, over Bolt — Tier D) is a projected read model** built by an outbox consumer; fully rebuildable from scratch; graph routes degrade to 503 individually when the store is absent; strict-consistency reads go to Postgres      | P0 §5.3; inverts SIM's direct-write graph                    |
| D8  | Redaction          | Refactor SIM's engine behavior-preserving; analysis executes on the **ml-worker** behind a bounded-latency call (default ~8 s timeout) so NER never runs on the web event loop; fail-closed default; both invariant suites CI-blocking                                            | P0 §8 "carried, refactored"; fixes CI-never-runs-the-suites  |
| D9  | Observability      | Liveness / readiness / db-probe endpoints with probe-session isolation; opt-in OTel traces+metrics with a **pinned attribute contract**; user-count gauges; Grafana LGTM compose profile                                                                                          | Report §6 incl. its incident lessons                         |
| D10 | CRDT collaboration | Yjs update-log service (append-only, rolling compaction at ~500 updates, debounced persistence, per-session reverse index) as a platform capability consumed by P7 notes                                                                                                          | Report §2; live rooms are the bigger leak — invariants below |

## Components

### `platform/storage`

- Provider selection at boot from the config registry; unknown provider
  refuses startup. Post-write size enforcement (413 + delete on breach),
  uploader-identity object tags (sanitized), prefix-scoped delete-all,
  optional local-cache retention flag, empty-upload rejection.
- File service on top: sanitized `<uuid>_<name>` naming with over-long
  fallback, content-hash, processing-status records with SSE status stream,
  content-type routing hooks (registered by later sub-projects: STT in P7,
  extraction/RAG in P5), server-side re-authorization before auto-linking
  uploads to any collection or channel, file-uploaded domain event.

### `platform/events` + outbox

- Catalog module per domain (dot-namespaced `resource.operation`), envelope
  builder with build-time sanitization, publish API that is fire-and-forget to
  sinks but **transactional to the outbox** when the event is marked
  projectable.
- Outbox relay: Taskiq consumer, per-aggregate ordering key, exponential
  retry, dead-letter surface visible to the sysadmin, lag metric exported.
- Webhook sink: multiple endpoints, enable flag, exact/prefix/all event
  filters validated against the catalog at save, audience targeting (user/
  group), URL validation at save; delivery is a Taskiq task with retries.

### `platform/realtime`

- Auth: gateway resolves users through P1's token service (same revocation
  semantics); session pool stores a sanitized user snapshot + last-seen;
  reaper evicts ~2-minute-silent sessions; role change / deletion force-
  disconnects all of a user's sockets (P1 reserved this interface).
- Rooms: per-user (all user-directed events; multi-tab free), per-channel,
  and two per-document rooms for CRDT (saved + live).
- Socket "caller" (request/response over the socket with timeout) verifies
  the target session belongs to the requesting user.
- Security invariants (each closed a real hole in SIM — regression-tested):
  1. Document ids are **canonicalized before authorization**.
  2. CRDT updates re-check write access **per update**, not just at join.
  3. On any grant change, **both** rooms are swept and unauthorized sockets
     evicted _before_ the change broadcasts; sessions without a pool entry
     are evicted (fail closed).
- Local-recipient filtering and fingerprinted no-empty-window registry writes
  in Redis mode.

### `platform/tasks`

- Taskiq app factory; typed task definitions per domain; distributed registry
  (task id → item id + per-item set) supporting list-active, active-for-items,
  stop-one, stop-all-for-item, with cross-worker cancellation via broker
  commands and idempotent cleanup; cancelled tasks run their shielded
  persistence callbacks (P4 depends on this).
- Scheduler: RRULE schedule source (owner IANA timezone, unknown tz → server
  time logged; sub-daily frequencies snap to clock boundaries via fixed-epoch
  anchoring; malformed/exhausted rules rejected at save with next-N preview).
  Due rows claimed atomically (skip-locked) — no double-fire without any
  leadership machinery. Owners are **re-gated at run time** (deactivated /
  demoted / de-permissioned owners produce an error run, never execute).
- Scoped run tokens: short-lived typed tokens minting "acts as owner" for
  headless runs (automations, scheduled reports) — P1 token service issues
  and audits them.
- Retention sweeps registered per domain (P5 vectors, P7 meetings/voiceprints,
  redaction audit) as ordinary scheduled tasks.

### `platform/graph`

- Projector: outbox consumer translating domain events (P7 sales entities:
  rep, client, product, deal, visit, quotation, invoice, territory, target,
  evaluation; plus reporting-line edges) into idempotent graph upserts;
  uniqueness constraints ensured at startup (bounded timeout, non-fatal,
  per-statement isolation); full rebuild command replays from Postgres.
- Query service contracts (consumed by P7): rep scorecard per period (visits,
  distinct clients, quotation count/value, attach rate, conversion count/
  value/median lag, revenue, territory coverage, prorated target attainment)
  batched across visible reps; trend over N periods; explorer
  (paginate/filter/sort with **allowlisted sort keys**, pre-cap totals);
  subtree access rule: non-admins see exactly the reps reporting up to their
  own node at any depth including themselves, cycle-safe; centralized response
  caps (pickers ~500, listings ~500, geo queue ~200×5) — callers narrow, never
  widen.
- Eventual consistency on the order of seconds; projector lag is a metric
  with an alert threshold; strict-consistency reads (authorization, ownership)
  always answered from Postgres.

### `platform/privacy` (redaction)

- Engine refactored from SIM (owner-authored), preserving verbatim: chat-
  scoped stable placeholder nonces (prompt-prefix-cache economics), same-value
  → same-placeholder within a request, per-entity actions
  (redact/hash/allow — hash shaped to never match the restore pattern),
  mask mode (originals never retained), split-safe streaming restore with
  pre-DONE tail flush and unconditional end-of-stream flush, ~50k-char
  windows with overlap, **~2M-char refuse-over-partial ceiling**, exact-match
  allowlists for structured identifiers vs containment (≥3 chars) for NER
  spans, save-time ReDoS rejection of custom patterns, spans-only LRU
  analysis cache keyed on settings fingerprint + text hash, and the SA
  gazetteer (validated 13-digit ID numbers, SA phone forms, ~70 common-word
  given names with positional scoring and forward context).
- Egress invariants (CI-blocking suites):
  1. Redaction failure or timeout on an external-bound request **blocks the
     send** (fail-closed default; explicit admin opt-out; audit-only mode
     never blocks, never alters, still counts).
  2. Audit rows and logs carry **entity counts only, never values**; audit
     persistence is fire-and-forget; the log line is emitted regardless.
  3. Direct provider routes refuse policy-covered destinations unless the
     dispatcher marked redaction applied — the mark is set _before_ redaction
     runs, so an exception means blocked, not exempt.
  4. Force-local OCR and force-local embeddings enforced **at call time by
     destination, not engine name**: multi-parser host agreement, IP-literal
     unwrapping, all-resolved-addresses-non-global, refuse on any parse or
     resolution failure, ~60 s verdict cache, DNS off the event loop.
- Policy surface owned by the P1 "privacy" subadmin section: enable, mode,
  audit-only, fail-closed, image policy (block/strip/allow), timeout, entity
  list + threshold + per-entity actions, custom patterns, allowlist, model
  choice, force-local locks. Config changes publish domain events.
- Reporting: per-request counts-only user notification ("removed N" /
  audit-only phrasing); admin dry-run preview (bounded ~20k chars); compliance
  report over 1–365 days (removed vs would-have-removed kept separate,
  blocked/bypass counts, per-entity/per-day/top-model/top-user breakdowns,
  p95 latency); retention pruning 1–3650 days.

### `platform/observability`

- Liveness (no dependencies), readiness (startup-complete flag AND DB ping
  AND Redis ping when configured; causes in the 503 body), db-probe — probe
  connections never use request-scoped sessions.
- OTel opt-in: OTLP gRPC/HTTP, traces + metrics independently toggleable,
  auto-instrumentation (ASGI, SQLAlchemy, Redis, httpx, logging correlation),
  HTTP counter + tuned duration histogram, user gauges via non-blocking
  callbacks, **attribute keys pinned in one module** as the dashboard
  contract.

## Non-functional acceptance

- Web process performs zero NER, embedding, parsing or transcription work
  (asserted: importing the ml stack from the web package fails CI).
- All shared state in Redis or Postgres; kill any single web or io-worker
  process and no capability is lost (P0 §10 State).
- Outbox relay lag under normal load < 5 s; projector rebuild from empty
  completes idempotently.
- Modules ≲500 lines; every dependency imported and licence-classified
  (python-socketio MIT, taskiq MIT, presidio MIT, spaCy MIT, neo4j driver
  Apache-2.0).

## Verification

1. Storage matrix test: all four providers × upload/fetch/delete/delete-all,
   oversize rejection, prefix-scoped delete-all leaves foreign objects.
2. Two-instance socket test: emit from instance A reaches a room member on B;
   grant revocation evicts a live CRDT participant before the broadcast; the
   three security invariants each have a regression test.
3. Taskiq: schedule an owner-timezone RRULE job on two io-workers — exactly
   one claim per occurrence; de-permission the owner — next run records an
   error without executing; cancel a task from a worker that doesn't own it.
4. Outbox/projector: kill the projector mid-stream, restart — no loss, no
   duplicate effects (idempotency); full rebuild equals incremental state;
   lag metric visible.
5. Redaction invariant suites green **in CI**: fail-closed blocking, no raw
   PII in any audit artifact, direct-route choke, force-local locks with the
   parser-differential corpus, split-placeholder stream restore, SA gazetteer
   fixtures.
6. Readiness flips 503↔200 correctly when DB/Redis are dropped; probe-session
   isolation test (fail a probe, confirm later probes recover).

## Risks

| Risk                                                          | Mitigation                                                                                                             |
| ------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| Outbox/projector is new machinery (P0 risk table)             | Read-model only, rebuildable, lag-monitored; strict reads never depend on it                                           |
| Taskiq scheduler semantics differ from SIM's proven poll loop | The claim/re-gate/timezone semantics are specified independent of engine and tested as behavior, not implementation    |
| ml-worker adds a network hop to redaction's request path      | Bounded-latency budget measured in P2 perf tests; fail-closed on timeout is the existing, accepted posture             |
| Behavior drift while refactoring the redaction engine         | The carried invariant suites run against the refactored engine from the first commit; fixture parity with SIM's suites |
