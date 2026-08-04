# P2 — Platform services: behavioral requirements extracted from SIM

Scope: file/object storage, realtime socket gateway, background scheduling, POPIA redaction,
sales graph projection, observability, cross-feature events. Requirements and behavior only —
no code, schema, routes, or configuration identifiers are reproduced.

---

## 1. Storage (file/object)

### Provider abstraction

- One process-wide storage singleton chosen at boot from a deployment setting; four backends:
  local filesystem, S3-compatible, Google Cloud Storage, Azure Blob. Unknown provider = refuse to start.
- Interface is exactly four operations: upload (returns raw bytes + a canonical location string),
  fetch-to-local-path, delete-one, delete-all. Everything else in the product builds on these.
- **Cloud providers always write through the local disk first**: upload stages the file in the local
  upload directory, then pushes to the cloud; fetch downloads into the same local directory and returns
  a local path (all downstream consumers — extraction, transcription, serving — only ever read local
  paths). Delete removes both the cloud object and the local staging copy.
- Empty uploads are rejected at the provider layer.
- Location strings are scheme-prefixed URIs per backend (cloud) or plain local paths (local); the
  provider knows how to parse its own scheme back into an object key.
- S3 specifics worth preserving: optional key prefix (delete-all only touches objects under the
  prefix — never someone else's objects in a shared bucket); optional per-object tagging with the
  uploader's identity (email, user id, display name, file id), values sanitized to the tag-safe
  character set; optional transfer-acceleration and addressing-style knobs; checksum calculation set
  to "when required" (compat with non-AWS S3 implementations); credentials optional — falls back to
  ambient workload identity. GCS: inline service-account JSON or ambient credentials. Azure: account
  key or managed identity.
- After background processing of a cloud-stored file completes, the local staging copy is deleted
  unless a "keep local cache" deployment flag is set (default keeps cache; local provider never cleans).

### File lifecycle (upload → process → serve → delete)

- Upload: filename is basename-sanitized; stored under `<uuid>_<original-name>` for admin readability,
  with a fallback to `<uuid>.<ext>` when the filesystem rejects an over-long name (retry once, seek(0)).
- Extension allowlist enforced only when processing is requested; size cap (MB) enforced _after_
  write by inspecting actual bytes — an oversized file is deleted from storage and rejected with 413.
- A SHA-256 of the raw bytes is recorded (client may supply a precomputed hash) — used for
  incremental-sync diffing.
- A DB record holds: owner, display name, storage path, processing status, metadata (content type,
  size, hash, arbitrary client metadata). Uploads default to a "pending" processing status.
- Processing (optionally in background via request background-tasks): content-type routing —
  audio/STT-supported types are transcribed then indexed; images/videos are sniffed for mislabeled
  text (e.g. transport streams); videos without an external extraction engine are stored as-is and
  marked complete (no text extraction); images only extract when the configured engine can OCR,
  else processing fails with a clear error; everything else goes through document extraction + RAG
  indexing. Failures set status "failed" with the error message; a status endpoint streams
  processing status (SSE) so the UI can await completion.
- If upload metadata names a knowledge collection, the file is auto-linked and indexed into that
  collection server-side — but only after re-checking the uploader's write access to the collection
  (a client-supplied collection id must not let a non-writer attach files). Same for channel uploads.
- A domain event ("file uploaded", actor + filename + content type) is published on every upload.
- Admin delete-all wipes storage and DB; per-file delete checks ownership/access.
- Separate "workspace" file area: per-user (or shared-area) directory browse/upload/download
  (zip for folders)/mkdir/delete, with strict path-containment resolution against the area root.

---

## 2. Realtime gateway (Socket.IO)

### Topology & scaling

- Single Socket.IO server mounted on the ASGI app under a websocket path; websocket transport with
  polling fallback controlled by a deployment flag; configurable ping interval/timeout and CORS.
- Two deployment modes: in-process (single worker) and Redis-backed. In Redis mode:
  - Pub/sub message manager so any instance can emit to rooms on any other instance
    (supports Redis, Redis Sentinel with master resolution + retry proxy, and Redis Cluster).
  - **Local-recipient filtering**: before re-encoding an incoming pub/sub emit, an instance checks
    whether the target room has any local participants and drops the message if not — a fleet-size
    CPU optimization worth carrying over.
  - Shared state moves into Redis-backed dicts: session pool (sid → sanitized user snapshot +
    last-seen heartbeat), usage pool (model id → live sessions using it), model registry cache.
    The dict-set operation is fingerprinted so identical writes are skipped, and updates are done
    as upsert-then-remove-stale (never delete-whole-hash) so concurrent readers never observe an
    empty registry.
  - Distributed locks (SET NX/EX, token-checked release) guard the periodic cleanup loops so only
    one instance runs them.

### Sessions, auth, presence

- Connect/join requires a bearer token; the verified user (minus sensitive profile fields: images,
  phone, position, department, start date) is cached in the session pool with a last-seen timestamp.
- Each session joins a per-user room (`user:<id>` concept); all user-directed events are emitted to
  that room, so multi-tab delivery is free.
- Client heartbeat refreshes last-seen and bumps the user's "last active" in the DB. A reaper evicts
  sessions with no heartbeat for ~2 minutes (crashed instance / dead tab).
- Usage pool: clients report which model they are actively using; entries expire after a few seconds
  without refresh; a cleanup loop prunes expired sids and empty models. Product surface: "models
  currently in use".
- On role change or user deletion, all of a user's sockets are force-disconnected so stale cached
  role/permission data is invalidated (clients auto-reconnect and re-auth).

### Rooms and feature dependencies

- **Chat streaming**: the chat pipeline's event emitter pushes completion/status/message/file/citation
  events to the requesting user's room, and (unless a local-only chat) mirrors selected event types
  into the persisted chat (status entries, appended/replacement content, embeds, files, sources).
  There is also a _caller_ variant (request/response over the socket with a timeout) used for
  client-side execution requests — it must verify the target session id belongs to the requesting
  user (session ids are client-supplied) and return a clear error if the tab is gone or times out.
- **Channels**: users with the channels permission join a room per channel membership at login;
  typing indicators are relayed to the room; read-position updates are persisted. A channel-bound
  pipeline emitter converts streaming completion events into throttled (~6/sec) channel message
  updates persisted to the message store, with a final "done" flag merge and error surfacing.
- **Notes realtime collaboration (CRDT)**: notes use Yjs/CRDT documents. Server keeps an
  append-only update log per document (in memory or Redis), with rolling compaction (squash oldest
  half into a snapshot at ~500 updates). Join = read-authz check → room join → full state sent to
  the joiner → presence broadcast (name/color). Updates: sender must be in the room AND pass a
  write-authz check per update; update is appended, broadcast to the room (excluding sender), and a
  debounced (~0.5 s) save persists the materialized note. Awareness (cursors/selections) relayed
  room-wide with the _authenticated_ identity, never a client-claimed one. Leave/disconnect removes
  membership; last member out clears the document state. Redis mode maintains a per-session reverse
  index of joined documents so disconnect cleanup is proportional to the session's footprint (no SCAN).
- **Document-id canonicalization invariant**: storage normalizes separators in document ids, so two
  spellings can alias one document; ids must be canonicalized before authorization so the check
  always fires (a known auth-bypass shape).
- **Revocation eviction invariant**: rooms are authorized at join time only. When a note's access
  grants change (including via group membership loss or the note becoming private), the server must
  sweep BOTH the saved-note room and the live-CRDT room, re-resolving access per distinct user
  (admin / owner / grant), evicting unauthorized sockets _before_ broadcasting the change — the live
  keystroke room is the bigger leak. Sessions with no pool entry are evicted (fail closed).
- **Calendar alerts, automation results, chat-list refresh** are delivered to per-user rooms from
  the background scheduler (see below).

---

## 3. Background jobs inventory

### Ad-hoc task registry (cancellable work)

- Every long-running chat/completion task is registered in a process-local map and, when Redis is
  configured, mirrored into Redis (task id → optional item id, plus a per-item set). Enables:
  list active tasks, list tasks per item (chat), "does this chat have active work", stop-one,
  stop-all-for-item.
- Cross-instance cancellation: a stop request publishes a command on a pub/sub channel; every
  instance cancels the task if it owns it; Redis bookkeeping is cleaned idempotently by the
  requester regardless (safe against double-cleanup from the owner's done-callback).
- Long-lived maintenance loops must be spawned with strong references held (a bare fire-and-forget
  task can be garbage-collected out from under the loop).

### Leader election

- A single-holder Redis lease (atomic acquire-or-renew Lua; compare-and-delete release) gates work
  that is not safe to run twice. **Failure policy: no Redis or Redis unreachable ⇒ everyone is
  leader** — duplicated work is preferred over silently stopped work. TTL must comfortably exceed
  one work cycle. Leadership is checked once per cycle; the lease is released on shutdown so peers
  don't wait out the TTL. Leadership transitions are logged.
- A second, startup-scoped lease serializes plugin/tool dependency installation across workers
  (concurrent pip against shared site-packages is a corruption risk); non-leaders skip and rely on
  the leader's on-disk result.

### The unified scheduler (no APScheduler — a simple poll loop)

- One poll loop per instance (default 10 s interval + 0–2 s jitter), leader-gated. Each cycle runs
  three independent branches, each with its own error isolation so one failing subsystem never
  skips the others:
  1. **Automations** (if enabled): atomically claim up to N due rows and execute each as a
     fire-and-forget task.
  2. **Calendar alerts** (if enabled): find events starting within the alert window (per-event
     lookahead with a default, plus a grace window of one poll cycle so "at time of event" alerts
     aren't missed); de-duplicate via a persisted "alerted at" marker on the event (survives
     restarts / multi-instance); emit a socket alert to the owner; if the owner has no active
     session, send a Web-Push notification; optionally post to the user's personal webhook.
  3. **Sales data sync**: run any sync source whose schedule is due.

### Automations (user-scheduled AI runs)

- Entity: owner, name, payload (prompt, model, recurrence rule, optional terminal config, optional
  sales-report config), active flag, last/next run timestamps (nanosecond precision). Run history
  entity: status (success/error), optional resulting chat id, truncated error text.
- Scheduling is RRULE-based, evaluated **in the owner's IANA timezone** (unknown tz → server time
  with a logged warning). Sub-daily frequencies snap to clock boundaries (every 5 min = :00, :05…)
  by anchoring to a fixed epoch. Validation rejects malformed or exhausted rules ("no future runs"),
  using the user's clock as "now". UI preview shows the next N occurrences.
- **Atomic claim**: due rows are selected and their next-run advanced in one transaction; on
  Postgres, row-locking with skip-locked so multiple instances can never double-claim. Rescheduling
  during claim batch-fetches owner timezones.
- Execution semantics: re-fetch the owner and **re-gate at run time** (deactivated, demoted, or
  de-permissioned owners must not run — record an error run). Build a real chat (title = automation
  name, linked back to the automation), resolve model-attached defaults the frontend would normally
  resolve (tools, feature toggles that are both model-capable and admin-enabled — web search, image
  generation; code interpreter deliberately excluded headless), terminal and DB-connection bindings;
  mint a short-lived scoped auth token (configurable expiry, typed as automation) so headless tool
  servers can authenticate the run as the owner; invoke the full chat-completion pipeline via a
  synthetic internal request; notify the owner over the socket (chat-list refresh, then a result
  event); record the run; publish completed/failed domain events.
- Sales-report variant: runs against a hidden/archived chat with a report system prompt and a
  validated date range, polls the chat until the assistant message is done or errored (bounded
  attempts/interval), then persists the markdown as a Report row and (best-effort — must never fail
  the run) a linked Note.

### Sales sync orchestrator

- Per-source (file drop / Xero / Sage) config with: an RRULE schedule, a cursor (high-water mark),
  a running flag, next-run time, and a last-result record (status, counts, timestamps, message).
- One run: skip if already running; set running; dispatch to the source's collector against the
  graph store; on success advance the cursor; on ANY failure (including a collector-_returned_
  error) do NOT advance the cursor (a transient misconfig must not force a full reprocess), but
  always recompute next-run so a broken source retries, always clear the running flag, and never
  raise — failures become an error result. One source's failure must not affect the others.

### Other periodic loops

- Session-pool reaper and usage-pool cleaner (see realtime; lock-guarded in multi-instance).
- Hourly retention sweep: expired long-form transcription jobs, expired meetings + on-disk
  artifacts, expired voiceprints, and abandoned live meetings (finalized through the real
  transcription path). Orphaned transcription jobs are recovered at startup; per-process
  transcription concurrency is bounded by a semaphore.
- Config-cache invalidation listener (multi-worker: a config write on one worker invalidates the
  others' snapshots via pub/sub).

---

## 4. POPIA redaction (crown jewel — detailed)

### Purpose and gating

- When chat context/document text is bound for an **external** (internet) model, PII is replaced
  with placeholders before egress and restored in the reply so the user never sees a placeholder.
  Local models are never touched (redacting them would cost quality to protect data that never
  leaves the box). The policy applies purely by the target connection's external/local
  classification, decided at the single dispatch choke point.
- Detection runs fully in-process (Presidio + a small spaCy model, explicitly configured so the
  large default model is never auto-downloaded) — a DLP control must not phone home.

### Policy surface (admin-configurable, functionally)

- Master enable; mode = reversible vs one-way mask; audit-only pilot mode; fail-closed toggle
  (default ON); image policy = block / strip / allow; per-request timeout (default ~8 s); audit-log
  toggle; entity list; confidence threshold (default 0.5); per-entity actions; custom regex
  patterns; allowlist terms; spaCy model choice; and two independent egress locks: force-local OCR
  and force-local embeddings.
- Admin section gating: the whole config + reporting surface is gated by a scoped "privacy" admin
  section so a DPO/compliance role can own it without full admin; super-admins bypass the section
  check. Config changes publish a domain event.

### Placeholders and reversibility

- Placeholder shape: entity type + per-entity ordinal + a 4-hex-char nonce, bracketed. The nonce
  distinguishes placeholders this request minted from placeholder-shaped text the engine did NOT
  mint (templates, users discussing the feature) so restore never rewrites those.
- **Nonce is derived from the chat id** (2-byte hash) rather than random per request: every turn
  re-redacts the whole history, and a stable nonce keeps the redacted prompt prefix byte-identical
  across turns so provider prompt-prefix caching still hits. Background calls with no chat scope
  get a random nonce.
- Same value (case/whitespace-normalized, per entity type) always maps to the same placeholder
  within a request, so the model can reason coherently about repeated entities.
- Per-entity actions: redact (reversible, default), hash (stable non-reversible token, shaped so it
  can NEVER match the restore pattern — structural safety, not bookkeeping), allow (leave in place).
- Mask mode: originals are never retained; restore becomes a no-op; audit counts still accumulate.
- Restore: swaps every known placeholder back; unknown placeholders untouched; counts how many were
  actually substituted (the compliance-relevant number is what the _reply_ carried, not what was
  minted outbound).
- **Split-safe streaming restore**: a placeholder can be split across SSE deltas. The stream
  restorer holds back any trailing fragment that could be a placeholder prefix and emits it on the
  next chunk or at flush. The SSE rewrapper works line-oriented over a rolling byte buffer (chunk
  boundaries are network artifacts), passes non-parseable lines through byte-for-byte (never
  corrupt/drop on a parse hiccup), emits any held-back tail BEFORE the stream-done sentinel, and
  flushes unconditionally at stream end (streams can end without the sentinel). Both content and
  reasoning-content deltas are restored; non-streaming responses are restored structurally
  (choices, tool-call arguments, and the alternative response-API shape).

### Detection semantics

- What is walked: message string content, multi-part text blocks, assistant tool-call arguments,
  and tool definitions (function + parameter descriptions). Payloads are deep-copied — the user's
  stored chat is never mutated. Image parts are flagged: under "block" policy the request errors
  with a user-actionable message ("use a local model for image content"); "strip" removes image
  parts; "allow" passes them.
- Windowed analysis: ~50k-char windows with ~512-char overlap (NLP cost is super-linear; overlap
  ensures boundary-straddling entities are seen whole; duplicates collapse in the non-overlap pass).
- **Hard ceiling (~2M chars): refuse rather than analyze a prefix** — silently partial redaction is
  the one failure mode this control cannot have; the caller fails closed.
- Overlapping spans resolved greedily by score.
- Allowlist semantics: structured identifiers (email, IDs, cards, phones, IPs, URLs…) must match an
  allowlist entry IN FULL (substring matching would let a company-name entry exempt every address
  on its domain); free-text NER entities match by containment (NER boundaries are imprecise) but
  only for terms ≥3 chars (shorter terms would disable detection wholesale).
- Custom patterns: bounded length (512 chars), must compile, and nested-quantifier shapes
  (catastrophic backtracking) are rejected **at save time** with a clear message — a timeout frees
  the request (fail-closed) but cannot cancel the analyzer thread, so hostile patterns must be
  rejected at entry. Invalid stored patterns are skipped with a warning at use time.
- Analysis cache: results memoized on (settings fingerprint, text hash) with LRU eviction (~2048
  entries). The fingerprint covers every input that changes analyzer output (entities, threshold,
  model, allowlist, custom patterns) so a settings change never serves stale spans. Cached values
  are span tuples only — never the text (no second copy of the PII).

### South-Africa-specific detection (differentiator — preserve)

- SA ID number: 13-digit pattern _validated_ (embedded date validity + Luhn check digit) —
  validation slashes the false-positive rate; validator outcome drives score to max/min.
- SA phone numbers: national and international forms with flexible separators, context-boosted.
- **Common-word given names**: a curated list (~70) of SA given names that are ordinary English
  words ("Precious", "Blessing", "Lucky", "Gift", "Peace"…) which no NER model catches (measured).
  Case-sensitive matching; positional scoring: mid-sentence occurrences stand on their own at the
  threshold, sentence-initial occurrences score below it and only clear with nearby person-referring
  context ("email …", "meet …", honorifics — a lemma-based context list that deliberately excludes
  business nouns like "client"/"invoice" which caused over-redaction). Context matching must look
  a few tokens FORWARD as well as back (default backward-only misses "Blessing signed the quote");
  measured to add no false positives.

### Fail-closed egress invariants (the core guarantees)

1. **Redaction failure blocks the send** (when fail-closed is on): any detection/substitution
   failure or timeout on an external-bound request raises; the dispatcher converts it into an HTTP
   error. With fail-closed off, the failure is logged loudly and the payload goes unredacted
   (explicit admin opt-out). Audit-only mode never blocks and never alters the payload, but still
   detects, audits, and reports "would have been removed".
2. **No raw PII in the audit trail**: audit rows and logs carry entity-type counts, totals,
   restored counts, durations, ids (user/chat/message/model) — never values. The audit-persist is
   scheduled fire-and-forget (a compliance write must never add latency to or fail a request); the
   log line is emitted regardless so DB trouble degrades, not loses, the trail.
3. **Direct provider routes cannot bypass the choke point**: raw provider endpoints refuse (403,
   with guidance to use the dispatching endpoint) any request whose destination the policy covers,
   unless the dispatcher already applied redaction and marked the request state. Audit-only mode
   records the bypass instead of blocking (a pilot should surface real usage, not break callers).
   The "applied" mark is set BEFORE redaction runs, so an exception means blocked, not exempt.
4. **Force-local OCR**: extraction engines that ship raw document bytes to third-party clouds are
   refused and coerced to the local default. Self-hostable engines are classified **by
   destination, not by name**: every configured endpoint must resolve to a local/private address;
   unconfigured endpoint = cannot prove locality = refuse. Refusals are audited.
5. **Force-local embeddings**: enforced at the point the embedding call is made (not just at
   config time — a pre-existing cloud engine must not keep embedding after the policy turns on);
   in-process engine always allowed; others allowed only when their endpoint is provably local;
   violations raise (blocking ingest/query) with a user-actionable message, and are audited.
6. **Endpoint-locality classification is itself hardened**: the host actually dialed by the HTTP
   client is what gets classified; multiple URL parsers plus the prepared-request encoding must all
   agree on the host or the URL is refused outright (parser-differential attacks: backslash
   authority tricks, NUL truncation, percent-encoding of dots, whitespace). IP literals (including
   IPv4-mapped/6to4/Teredo-embedded IPv6) are unwrapped and checked against global address space;
   hostnames are resolved and ALL addresses must be non-global (catches hex/dotless IP literals and
   single-label public delegations, still allows private-network FQDNs). Resolution failure,
   malformed labels, or any parse failure = refuse (fail closed, never 500 an upload). Verdicts are
   cached ~60 s only (a stale "local" verdict must not outlive a DNS change for long). DNS-rebinding
   TOCTOU is explicitly out of scope/documented. DNS work runs off the event loop.

### User- and admin-facing reporting

- Per-request user notification: when anything was (or in audit-only, would have been) removed, a
  status event on the chat surface reports the count and audit-only phrasing — counts only, same
  shape the audit stores ("if it's not safe to log it's not safe to render"). A control that acts
  invisibly loses trust; a pilot needs the "would have removed" figure. Notification failure must
  never fail the request.
- Admin dry-run preview: submit sample text (bounded ~20k chars so it can't peg an analyzer thread)
  with optional setting overrides; returns the redacted text and the placeholder list — a tuning
  aid on the settings page.
- Compliance report over a bounded window (1–365 days, default 30), all count-derived: total
  events; entities removed vs detected-audit-only (kept separate — merging would let a pilot read
  as if it had been protecting data); restored total; blocked count; route-bypass count; per-entity
  breakdown; top-10 models and top-10 users by entity volume; per-day series; p95 redaction
  latency (nearest-rank). Event taxonomy persisted per row: redact / audit-detect / restore /
  blocked (with reason: image, direct route, or error class) / route-bypass; plus audit-only flag
  per row so enforcement can be distinguished retroactively.
- First-class retention pruning: delete audit rows older than N days (bounded 1–3650) — an audit
  trail kept forever is its own POPIA liability.
- Two dedicated test suites exist for the engine and dispatch gating; CI does NOT run them — the
  rebuild should make these CI-enforced.

---

## 5. Graph read-model needs (sales performance)

### History and verdict

- A removal analysis (kept on record) showed the v1 workload was a star schema in Cypher — fixed-
  depth joins, tiny data, a ~1 GB dedicated database not earning its keep. It was superseded, not
  refuted: the v2 field-capture roadmap hits all four conditions that justify a graph store:
  arbitrary-depth reporting-line traversal, path-shaped visit→quotation→invoice analytics,
  co-purchase recommendation, and entity resolution over similarity edges. The honest position
  recorded: at these volumes Postgres + recursive CTEs could still do most of it; the case is model
  fit and query expressiveness, not performance. **SIMQX should treat "graph" as a read-model
  requirement, free to choose its own store, but must support the query shapes below.**

### Conceptual entities

Rep (optionally linked 1:1 to a platform user), Client (with optional confirmed geolocation),
Product (catalogue), Deal, Visit (geo- and time-stamped, may attach a recording/meeting), Quotation
(line items priced from the catalogue), Invoice (may originate externally), Territory, Target
(per rep, period, metric), Evaluation (projected from the evaluations feature). Relationships:
rep-reports-to-rep (arbitrary depth), rep-owns-deal, deal-with-client, deal/quotation/invoice
line-items with quantity + line amount, rep-made-visit-at-client, visit-produced-quotation,
quotation-converted-to-invoice, rep-billed-invoice, rep-covers-territory, client-in-territory,
rep-has-target.

### Integrity invariants

- Unique identity per entity type, enforced by the store (idempotent, ensured at startup with a
  bounded timeout, non-fatal — an unreachable graph must not stop boot; graph routes degrade to
  503 individually). Each constraint/index statement is applied in isolation so one failure never
  silently skips the rest; unreachable-store vs data-violates-constraint are logged at different
  severities. Upserts are only race-safe because uniqueness backs them — multi-worker replay of
  phone-queued captures makes concurrent same-id upserts an ordinary event.
- The rep↔platform-user link must be unique per user (store-level guarantee; the friendly
  pre-check is advisory and racy). Unlinking removes the property so the value is reusable;
  unlinked reps are unconstrained.
- Range indexes on the date fields the scorecard filters (visit start, quotation/invoice issue)
  and the name fields the pickers sort.

### Access model

- Admins see everything. Any other user sees exactly the subtree of reps reporting up to their own
  rep node at any depth, **including themselves** (zero-length traversal), applied as one uniform
  filter on every rep-owned read. Traversal must terminate even on a cyclic reporting edge.

### Query shapes the product actually needs

- Rep scorecard per period: visits made / distinct clients visited; quotations issued (count,
  value); visit→quotation attach rate; quotation→invoice conversion (count, value, median lag);
  revenue billed; territory coverage (clients covered vs visited); target attainment (vs revenue
  target for the period, prorated by days elapsed); assembled per rep, batched over all visible
  reps via a single parameterized multi-rep query set.
- Trend: the same scorecard across the previous N periods.
- Explorer: paginated list/filter/sort over reps/clients/products/deals — sort keys resolved
  through an allowlist (user input must never be interpolated into a query), case-insensitive
  contains-search, pre-cap totals reported.
- Field capture: start/end visit (geo, accuracy), attach recording, build/convert quotations
  (line pricing computed server-side against the catalogue; products must exist), invoices,
  ownership lookups for authz, convertible-quotation listing per rep+client.
- Geo confirmation queue: clients awaiting a confirmed pin, with accuracy-ranked candidate
  locations from their visit history.
- Hard server-side caps, centralized as policy (pickers ~500 rows, visit listings ~500, location
  queue ~200 clients × 5 candidates): rep surfaces run on phones on mobile data; callers may narrow
  but never widen; truncated pages always report the true total.
- Money handling and geo distance helpers are isolated modules (rounding and haversine semantics
  should be pinned by tests in the rebuild).
- Ingestion side: dedup/entity-resolution over similarity, cursor-based sync collectors (see §3),
  evaluation projection, and a queue-health record write.
- Driver behavior: store client is optional (unconfigured ⇒ feature reports itself unavailable,
  everything else runs), process-cached, closed on shutdown (a reload must not leak pools).

---

## 6. Observability

- **Health endpoints (three distinct semantics):** liveness (always-200, no dependencies);
  readiness (200 only when startup finished AND the DB answers a ping AND Redis — if configured —
  answers a ping; each failure logged and returned as 503 with a cause); DB-only health probe.
- Readiness gating: a "startup complete" flag is set only after config seeding/migration, admin
  bootstrap, dependency install, model/tool-server prefetch, and graph-schema ensure (itself
  time-boxed so a misconfigured graph URI can't stall readiness fleet-wide).
- DB ping uses a fresh pooled connection, NOT any request-scoped session — session-commit
  middleware skips health paths, so a session opened on a probe thread would never be cleaned and a
  transient failure would poison every later probe (a real incident class; preserve the isolation).
- **OTel, opt-in via env**: traces and metrics independently toggleable; OTLP gRPC or HTTP exporter,
  endpoint + service name + insecure flag + optional basic-auth header pair, batch span processing.
- Auto-instrumentation set: ASGI/HTTP server, SQLAlchemy engine, Redis (with request hooks; must
  tolerate sync/async cluster clients), outbound HTTP (requests, httpx, aiohttp with hooks),
  logging correlation, system metrics.
- Span attributes deliberately pinned to the legacy semconv key spellings so dashboards don't break
  when the semconv library renames keys — the rebuild should pin its own attribute contract.
- Metrics: HTTP request counter + duration histogram (with tuned bucket views) via middleware, and
  observable gauges for total users / recently-active users / active-today, computed by DB queries
  that must be non-blocking-safe (observable callbacks run synchronously in the SDK).
- Reference dev stack: an all-in-one Grafana LGTM container receiving OTLP, with the app pointed at
  it via env — worth reproducing as a compose profile.
- Structured audit logger for redaction events (separate named logger) in addition to the DB trail.

---

## 7. Cross-feature domain events

- A frozen, centrally-defined **event catalog** (~hundreds of names, dot-namespaced
  resource.operation style: system startup/shutdown, config-section updates, auth lifecycle,
  API-key lifecycle, file upload, automation run completed/failed, provider request failures, …).
  Publishing an unknown event name raises — the catalog is the contract.
- Event envelope: schema/version, unique id, name, resource, operation, timestamp, instance id,
  source (api/system), sanitized actor (safe fields only + type), optional subject (type + id),
  data payload, human message. Defaults for description/message derived from the name.
- **Sanitization at build time**: keys matching a sensitive-name set or suffix patterns
  (tokens/secrets/keys) are stripped recursively; strings truncated at 1000 chars; model objects
  dumped. Actors are reduced to an explicit safe-field allowlist.
- Two sinks, both fire-and-forget (a sink failure or scheduling failure is logged, never breaks the
  publisher): (1) **admin-configured webhooks** — multiple endpoints, each with enable flag, event
  filters (exact, prefix-wildcard `x.*`, or all — validated against the catalog at save), and
  optional audience targeting (deliver only when the event concerns given users or groups; events
  with no associated users match only untargeted hooks); URLs validated at save; a legacy single-
  webhook setting is migrated into the list once. (2) **event functions** — admin-installed plugin
  handlers of type "event" receive the payload with rich context kwargs, sync or async, each
  isolated.
- Provider-failure helper: classifies upstream model-provider errors (model-not-found / auth /
  rate-limit / server / other), logs at severity by class, redacts the API key to a 4-char suffix,
  and publishes a catalogued event — because sinks are opt-in, the server log line is the
  guaranteed record.

---

## 8. Rebuild recommendations (P2)

1. **Keep the four-op storage interface** but make the local-staging behavior explicit and tested;
   consider streaming uploads (SIM buffers whole files in memory) and content-addressed dedup via
   the existing hash. Preserve: post-write size enforcement, prefix-scoped delete-all, identity tags.
2. **Realtime**: reproduce the room model (per-user, per-channel, per-note×2) and the three
   security invariants — canonicalize ids before authz, verify write permission per CRDT update,
   and evict on grant change before broadcasting. Keep local-recipient filtering and the
   no-empty-window registry write pattern if multi-instance is in scope.
3. **Scheduling**: the poll-loop + Redis lease + atomic row claim design is simple and proven;
   keep "no Redis ⇒ everyone leads" and per-branch error isolation. Re-gate automation owners at
   run time; keep owner-timezone RRULE evaluation and clock-aligned sub-daily rules.
4. **Redaction is the differentiator**: port behavior 1:1 — chat-scoped stable nonces (prefix-cache
   economics), split-safe stream restore with pre-DONE tail flush, refuse-over-partial analysis
   ceiling, exact-vs-containment allowlists, save-time ReDoS rejection, SA gazetteer with
   positional scoring + forward context, destination-based (not name-based) egress classification
   with multi-parser host agreement, counts-only audit + user notification, separate
   removed/would-have-removed reporting, retention pruning. Make the two invariant suites
   (fail-closed, no-raw-PII) CI-blocking from day one.
5. **Graph**: define it as a read model with the scorecard/trend/explorer/field query contracts and
   the subtree access rule; choose the store on those shapes (a graph DB is justified by
   REPORTS_TO*, conversion paths, similarity dedup — but the volumes allow Postgres+CTE if
   operational simplicity wins). Whichever store: startup-ensured uniqueness, allowlisted sort
   keys, centralized response caps, optional-store degradation to 503-per-route.
6. **Observability**: keep the liveness/readiness/db-probe split and probe-session isolation;
   opt-in OTel with a pinned attribute contract; counts gauges for users.
7. **Events**: keep the validated catalog + sanitizing envelope + filtered/targeted webhooks; it is
   the natural backbone for SIMQX's inter-feature integration and for the redaction config-change
   audit trail.
