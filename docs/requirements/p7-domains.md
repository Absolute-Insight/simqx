# P7 — Vertical Domains (SIM-authored features): Behavioral Requirements

Extraction basis: SIM tree at the read-only snapshot root (`scratchpad/sim-full`), routers + models + design specs under `docs/superpowers/specs/`. All content below is requirements/behavior only — no SIM code, schema DDL, API paths, or config key literals are to be copied into SIMQX. Because these domains are SIM-authored (owner's code), they are candidates for **refactor-into-SIMQX** rather than clean reimplementation; each section ends with the SIM source paths that embody it (for PROVENANCE.md).

Cross-cutting platform dependencies used by nearly every domain: file storage (chunked upload to per-resource directories), the fail-closed PII redaction/egress dispatcher (any LLM call that may leave the box), Socket.IO realtime plane (per-resource rooms, join-time auth), the in-process background job runner + RRULE scheduler loop, the generic access-grants model (user/group/public principals with read/write permission), scoped admin sections (per-section admin permission checks rather than a single admin bit), Fernet credential encryption keyed by env secrets, and the Neo4j sales graph.

---

## 1. Meetings

**Purpose.** End-to-end meeting capture: record (in-person, online-internal, online-external), transcribe, diarize, attribute speakers by name, translate, generate AI minutes, email minutes, and manage participants/invitations — all local-first (audio never leaves the deployment; only text passes the redaction dispatcher when an external model is configured).

**Key entities.**

- _Meeting_ — owner, title/agenda, kind (in-person vs virtual/online), channel mode for virtual meetings (internal per-participant audio vs external captured window audio), status lifecycle, progress %, transcript segments (start/end, text, speaker label), speaker map (label → {display name, linked user id, matched voiceprint profile id, recognized flag, match score}), minutes (own sub-status: none/generating/done/failed), retention/expiry metadata, per-meeting consent records and notice records, per-meeting file registry (source audio, per-participant tracks, mixed mp3).
- _MeetingParticipant_ — invited user with pending/accepted/declined status; acceptance grants read access.
- Status vocabulary (shared with transcription jobs): draft → ready → live (coordination statuses for online meetings) and uploading → queued → processing → done/failed/cancelled for the capture/processing pipeline. The flip into "queued" is the atomic worker claim.

**Capture paths (three).**

1. _In-person_: single mic; browser MediaRecorder produces ~5 s chunks streamed via an idempotent, strictly-contiguous, status-gated chunk-upload contract (duplicate index → no-op ack; gap → conflict; wrong status → conflict). Chunk writes must be concurrency-safe (per-meeting lock, in-process + cross-process), must truncate to the server's recorded byte count before appending (crash-consistent resume), and must never fabricate success on a failed byte-count commit (audit remediation D3–D5). Whole-file upload is an alternative.
2. _Online internal_: creator picks registered users; each gets a realtime invite notification with accept/decline; "ready" locks the roster; recording opens a live audio channel on a **self-hosted LiveKit SFU** (Socket.IO remains the app/signaling plane). Recording is **server-side LiveKit egress**, one audio file per participant track → deterministic speaker attribution (no diarization needed). Requires token minting per participant, room creation with auto-egress at RTC start, and explicit RTC stop; abandoned live meetings are swept by a cleanup job. Known audit gap: no egress webhook/reaper — the owner's page is the sole finisher; SIMQX should add a server-side room-finished handler.
3. _Online external_: window capture with audio mandatory (validated, not toggle-forced), mixed with mic via WebAudio, platform name derived from window title; goes through the same chunk pipeline, then pyannote diarization.

**Processing flow (finalize → done).** Finalize enqueues a background meeting job: transcode/segment audio → STT with word timestamps (engine per audio config) run concurrently with diarization → align words to diarization turns by max overlap → re-merge into segments → initial speaker map (labels) → voiceprint recognition pass (cosine-match per-label embeddings against the org voiceprint bank; annotate name/user/profile/score) → optional translation (bilingual/as-spoken language resolution, batch LLM translation) → progress events emitted throughout ("creeping" progress between real checkpoints) → persist segments + speaker map + register produced files. Two diarization engines:

- _Advanced (pyannote)_: separate bearer-token microservice returning speaker turns + per-label embedding vectors (embeddings are load-bearing for the voiceprint features); optional exact/min/max speaker-count hints.
- _Standard (MOSS)_: separate bearer-token microservice wrapping MOSS-Transcribe-Diarize (joint ASR+diarization, 0.9 B, Apache-2.0) returning speaker-labelled segments in one pass; offered as the simple path in a two-tab setup modal; model id fixed by operator env (never request-selectable — a deliberate trust_remote_code containment decision); GPU access serialized by a gate util. MOSS path has no embeddings, so no voiceprint recognition on it.

**Post-processing user operations.** Rename speakers, merge speaker labels, reassign a single segment's speaker (all persisted as segment edits that must preserve recognition metadata, not flatten it), re-transcribe with different settings, translate transcript (background job), generate AI minutes (LLM over assembled transcript with a minutes system prompt; own status; result stored on the meeting), email minutes (SMTP util + PDF/text), clone meeting, cancel/delete (deletes registered files), share via access grants.

**Speaker presets (session enrollment).** A short intro recording ("everyone says their name") is chunk-uploaded like a meeting, then diarized + transcribed; an LLM extracts each detected speaker's name from their intro utterance; names already in the voiceprint bank pre-fill; the user reviews/edits a detected roster and confirms; the confirmed roster is applied to the next recorded meeting, and confirmed speakers may be enrolled into the bank. Preset audio is retrievable for review.

**Global speaker memory (persistent voiceprints).** Org-wide voiceprint bank: per-person profiles with one or more embedding vectors (stored as JSON float arrays; cosine matcher in app code — pgvector deliberately deferred), admin-tunable match threshold, super-admin kill switch. Recognition annotates meeting speakers; a per-speaker "remember globally" correction loop enrolls or reinforces profiles (a renamed recognized speaker enrolls under the new name — never reinforce a wrong profile). Admin surface: list/rename/relink/merge/erase profiles, bank health and threshold analysis views, reconcile references. **POPIA biometric compliance is first-class**: per-speaker opt-in consent (default off), consent records per meeting, a voiceprint notice text, subject self-service ("my voiceprints" list, withdraw consent, object to processing), admin-side consent withdrawal + voiceprint erasure, expiry sweeps for voiceprints, and a biometric-consent entity. Audit logging records entity counts, never raw PII.

**Mobile background recording.** Requirements (browser-only): Android — genuine locked-screen recording; iOS — keep screen alive while visible, detect suspension honestly, lose nothing captured. Shared modules: wake-lock manager (re-acquires on visibility), media-session (lock-screen controls), capture-interruption detector, durable chunk pipeline (local mirror of unsent chunks, resume from server's chunk count), cross-tab recovery (a crashed tab's retained chunks are recoverable, with a guard against false "meeting gone" verdicts on transient network errors), mime-type negotiation (never hardcode a container; WebKit produces mp4), flush on both pagehide and visibilitychange. The recording-audit spec is the checklist of seam bugs SIMQX must design out (atomic chunk accounting, finalize must verify server status, disconnect-reason-aware call teardown, call dock must not unmount with layout changes).

**Permissions/realtime.** A user-level meetings feature permission gates the whole surface; owner has full control; invited participants get read via grants; meeting events (status/progress/invitations/preset events) are emitted over Socket.IO to per-user and per-meeting rooms; invitations appear in a "my invitations" list and as realtime notifications. Consent policy endpoint feeds the client consent gate before any recording.

**Background jobs.** Meeting processing job, minutes job, translation job, cleanup of abandoned live meetings, cleanup of expired meetings (retention), cleanup of expired voiceprints.

**Platform deps.** Storage (chunk dirs, tracks, mp3 mixes), LiveKit util (token mint, room+egress), diarization/MOSS clients, redaction dispatcher for all LLM text calls, Socket.IO, task-model resolution (which LLM performs minutes/translation/name extraction), SMTP.

**Provenance paths.** `backend/sim/routers/meetings.py`, `backend/sim/models/meetings.py`, `backend/sim/models/meeting_participants.py`, `backend/sim/models/speaker_profiles.py`, `backend/sim/models/speaker_presets.py`, `backend/sim/models/speaker_profile_refs.py`, `backend/sim/models/biometric_consent.py`, `backend/sim/routers/speaker_presets.py`, `backend/sim/routers/speaker_profiles.py`, `backend/sim/utils/livekit.py`, `backend/sim/utils/diarization.py`, `backend/sim/utils/moss_client.py`, `backend/sim/utils/moss_gate.py`, `backend/sim/utils/moss_transcribe.py`, `backend/sim/utils/meeting_merge.py`, `backend/sim/utils/speaker_identity.py`, `backend/sim/utils/speaker_lifecycle.py`, `backend/sim/utils/consent_notice.py`, `services/diarization/`, `services/moss/`, `src/lib/components/meetings/`, `src/routes/(app)/office/` (meeting pages), `src/lib/utils/wake-lock.ts`, recording pipeline utils under `src/lib/utils/` (chunkPipeline, recordingRecovery, captureInterruption, media-session), `docker-compose.livekit.yaml`, `docker-compose.diarization.yaml`, specs `2026-07-23-meetings-online-internal-external-audio-channel-design.md`, `2026-07-22-speaker-preset-and-global-memory-design.md`, `2026-07-22-speaker-memory-phase2-design.md`, `2026-07-29-mobile-background-recording-design.md`, `2026-08-01-recording-audit-remediation-design.md`, `2026-08-01-moss-transcribe-diarize-design.md`.

---

## 2. Audio platform (TTS/STT config, long-form transcription jobs)

**Purpose.** Admin-configured speech services for the whole app: TTS engines, STT engines, diarization settings, speaker-memory settings, plus a durable long-form transcription job pipeline reused by dictation/upload surfaces.

**TTS.** Pluggable server-side engine registry — handlers for OpenAI-compatible, ElevenLabs, Azure, local transformers pipeline, Mistral, and **server-side Kokoro-82M** (lazy-loaded singleton pipeline, GPU-if-available, segment audio concatenated, written to a speech cache, admin-selectable and the server-wide default). A distinct _client-side_ Kokoro engine (browser ONNX) coexists; the server must refuse to synthesize for it. Voice listing per engine; speech responses served from cache.

**STT.** Engines: local faster-whisper, OpenAI-compatible, Deepgram, Azure, Mistral, plus client-side web speech. Synchronous transcription endpoint for short clips (with audio compression/splitting for size limits); engine resolution honoring admin config.

**Settings resolution model (frontend requirement).** Two tiers — admin server config and per-user preferences — with two orthogonal axes (where synthesis runs; who decides). Locked rules: per-user overrides may select **client-side engines only** (server engines with credentials/cost are admin-only); a single centralized resolver decides engine/voice and client-vs-server routing; out-of-allowlist stored user values are sanitized at read time to "inherit"; voices are namespaced per engine so a voice never leaks across engines.

**Long-form transcription jobs.** Chunk-upload (same idempotent/contiguous contract as meetings) or file → background job: probe duration, split into fixed-length segments, transcribe segments with bounded concurrency and retries, join; with MOSS engine, output is speaker-labelled segments. Job lifecycle (create/upload/finalize/list/get/cancel/delete + expiry cleanup), progress events over Socket.IO, permission-gated by an STT feature permission, and a "create file from job" step that materializes the transcript as a stored file for chat/notes/knowledge use. Worker-facing runtime-config endpoint for the Simate meeting agent's STT selection, authenticated by a shared worker token (fail-closed when unset).

**Provenance paths.** `backend/sim/routers/audio.py`, `backend/sim/models/transcriptions.py`, `src/lib/components/admin/Settings/Audio.svelte`, `src/lib/components/chat/Settings/Audio.svelte`, `src/lib/utils/audio.ts`, `src/lib/apis/audio/`, specs `2026-07-22-server-side-kokoro-tts-engine-design.md`, `2026-07-21-audio-settings-resolution-refactor-design.md`.

---

## 3. Simate voice agent

**Purpose.** A conversational, multi-modal voice agent — a voice front-end to SIM's existing intelligence. All voice I/O is local (STT/VAD/turn-detection/TTS on-box); every "think" turn goes to the backend, which is the single brain and single POPIA choke point (redaction dispatcher, RAG, model routing, permissions, tools). Raw voice never leaves the deployment.

**Architecture.** A separate LiveKit Agents **worker service** (own container/venv; heavy deps isolated from the backend), registered under an agent name with **explicit dispatch only** (never auto-joins rooms). Dispatch metadata carries user/session identity, a short-lived opaque **callback token**, room name, and backend base URL. The worker's LLM adapter is the only "thinking" component: per turn it POSTs conversation + context reference to a backend brain endpoint (OpenAI-compatible shape) authenticated by the callback token, and streams the reply into TTS.

- Local plugins: Silero VAD, LiveKit turn detector, pluggable STT (faster-whisper; MOSS; **Qwen3-ASR chosen for meetings because its context-biasing hook holds the invented wake word** — Parakeet-TDT was benchmarked and removed for lacking such a hook), Kokoro TTS (Piper fallback), all selected via worker env plus a backend-served runtime STT config.
- An engine-agnostic **STT benchmark harness** (WER + wake-word hit-rate + latency/RTF on own audio) is part of the domain: engine changes must be justified by numbers.

**1:1 sessions (core).** Explicitly-started, open-mic session in a global floating panel: backend creates an ephemeral per-user room, mints user token + callback token, dispatches the worker, returns join info. Sessions are **ephemeral** (Redis-backed store with TTL, in-memory fallback for single-worker dev; token → session → user resolution); no recording by default; the user may save the transcript (voice turns are captured and can be persisted as a rendered transcript). Context injection: the frontend continuously updates the session's context (current page/chat/doc as structured text + file references); the backend composes it as a system-line + attached context, never trusting worker text as system prompt. Capabilities: RAG over the user's own data, general conversation, and in-SIM writes gated by a **two-phase spoken confirmation** state machine. Feature-gated by admin config (enable flag, wake word validation, model selection) and a per-user rate limiter on session creation.

**In-meeting participation (cycle B).** Owner opts in at setup; the worker is dispatched into the existing internal-meeting room at RTC start (best-effort — dispatch failure must never break the meeting). The worker subscribes to **all participants' audio** (a dedicated room-listener fans in per-track VAD-segmented STT, since the framework links only one participant by default), keeps a speaker-labelled rolling transcript in worker memory, and wakes on a leading wake word with **fuzzy/phonetic matching** (STT mangles invented names). On wake it POSTs the recent transcript window + question to a **meeting-scoped brain endpoint**: meeting-only grounding (title/agenda/participant names/prior segments/minutes) — never any individual's private data (POPIA: answers are heard by all); runs as the meeting owner for model routing + redaction only; answer-only (no writes); no VAD barge-in (only a fresh wake word interrupts); Simate's spoken track is egress-recorded and appears in transcript/minutes as a synthetic speaker. Gates: independent meeting-mode kill switch AND audio-channel enabled AND internal virtual meeting; wake word admin-configurable. Turn attribution names the actual speaker (participant identity from the track).

**Permission model.** Admin config controls availability; worker↔backend trust = per-session callback token (short-lived, scoped) plus a static shared worker token for runtime config; user-facing session creation requires the feature enabled and rate limits.

**Provenance paths.** `simate-agent/` (agent.py, meeting_agent.py, meeting_logic.py, room_listener.py, simate_config.py, stt_base.py, stt_faster_whisper.py, stt_moss.py, stt_qwen3_asr.py, tts_kokoro.py, tools.py, bench/), `backend/sim/routers/simate.py`, `backend/sim/utils/simate_session.py`, `backend/sim/utils/simate_meeting.py`, `src/lib/components/simate/`, `docker-compose.simate.yaml`, specs `2026-07-23-simate-core-voice-agent-design.md`, `2026-07-25-simate-in-meetings-design.md`, `2026-07-25-simate-multi-participant-wake-design.md`.

---

## 4. Sales (graph, field capture, performance, ingestion, sync)

**Purpose.** The sales reps' field system of record + management analytics: a Neo4j property graph of commercial entities, PWA field capture that _produces verifiable evidence_ (geo/time-stamped visits, structured quotations, optional service-review recordings), spreadsheet and connector ingestion, dashboards, AI reports, forecasting, scheduled reports, and an admin data explorer.

**Graph model (v2).** Nodes: Rep (linked to SIM user), Client, Product, Deal (opportunity spine: amount/currency/status/stage/created/closed), Visit (geo+time stamped, outcome, optional meeting link), Quotation (number/issued/currency/total/status/valid-until/geo), Invoice (source ∈ sim/xero/sage/upload), Territory, Target (period+metric+value), Evaluation (thin projection of a submission). Relationships: rep-makes-visit-at-client; visit-produced-quotation; rep-issued-quotation-for-client with product line edges (qty/unit price/line amount); quotation-converted-to-invoice; both quotation and invoice hang on Deal; arbitrary-depth rep reports-to hierarchy; rep-covers-territory / client-in-territory; rep-has-target; derived client-similar-to edges; evaluation-rates-rep / about-visit. Money is computed server-side (qty × unit price − discount, rounded to minor unit at write); client-supplied totals never trusted. Neo4j is retained deliberately (path/hierarchy/cohort queries) — a Postgres-removal analysis exists and was superseded; the two stores never join (cross-reference by id only).

**Access model.** Hierarchy-aware: admin sees all; a manager sees their reporting subtree; a rep sees their own. All aggregate reads go through one access filter; explorer (admin) reads are unscoped. Dashboard read endpoints are any-authenticated-user (data self-scopes); ingestion and sync are admin-section-gated.

**Field capture (PWA).** Rep identity resolved from the SIM user↔Rep link. Flows: start/end visit (geo capture with accuracy/source/verification), list visits; build quotation at the client from the product catalogue (line items priced server-side); capture external documents by photo/upload → OCR text extraction → LLM parse → **mandatory human confirm** before graph write (propose→confirm discipline); optional visit recording (off by default, framed as service-quality review) reusing the meetings capture + hybrid consent model, attached to the visit; request client feedback on a visit (ties into evaluations); offline tolerance with a pending-sync queue and client queue-health reporting. Admin/manager operations: client location confirmation, targets, territories (create/assign clients/assign reps), manager assignment, rep↔user linking. One read-only **rep scorecard** (list + trend + detail) so the data has a day-one consumer.

**Ingestion (manual wizard, admin).** CSV/XLSX upload → parse (headers + rows) → LLM-suggested column mapping onto a fixed field vocabulary (deal-level + product-line-level; never auto-applied) → deterministic fuzzy dedup candidates (token-sort similarity ≥ threshold, against upload and existing graph names) reviewed by the user → commit: rows grouped into deals by source id (else per-row), bad rows skipped and reported with reasons, entities upserted. Stateless server (frontend carries wizard state); synchronous calls.

**Automatic collection (sync).** Source-agnostic collector framework with three collectors — watched-folder file re-import with a saved mapping; Xero (read side of the already-connected org); Sage Business Cloud Accounting — running on an admin-configured schedule (RRULE, reusing the automations engine's helpers) plus on-demand "sync now". Incremental windows with per-source cursors in config KV; connector-keyed nodes by (source, external id); voided/deleted documents in the window are removed but the sync never mass-deletes; no cross-source dedup (each source authoritative for its own records); read-only (never writes back to accounting systems). Single app-level connection per source (no per-user connections).

**Dashboard.** Four access-scoped aggregates — revenue per rep (won deals only), deals per client, top products by revenue, deals closed per month — with date presets (month/quarter/year/all) resolved server-side; charts client-rendered; visible to all users (a rep simply sees their own slice; empty state, not error, when unlinked).

**AI reports.** "Generate report": natural-language request → hidden archived chat handed to the real chat-completion pipeline with **typed tools only** (wrappers over the scoped repository reads — the model never gets raw Cypher), date range pre-bound from the dashboard preset (not tool-exposed), polling until done, markdown extracted and persisted as a _Report_ record (requester, request text, markdown, model, timestamp; private to the requester, even for admins). Every report also materializes as a fully-editable **Note** (report markdown as note content; category "formal"; non-fatal on failure; report row keeps a nullable note link, falling back to inline preview). A sixth deterministic **forecasting tool** (OLS regression over monthly revenue — never an LLM-guessed number) is available to both on-demand and scheduled paths.

**Scheduled reports.** Reuse the generic automations engine (RRULE, worker, run history, notifications) with a sales-report execution branch: at each run the date preset is resolved fresh, the same hidden-chat + tools mechanic runs, and the result is persisted as a Report (+Note) in the shared history.

**Data explorer (admin).** Read-only server-paginated grids over the four core entities: page/query/order/direction with per-entity **sort-key whitelists** as the Cypher injection boundary, deals get structured status/date filters; unscoped admin reads kept in a separate browse-read module.

**Provenance paths.** `backend/sim/graph/` (driver, schema, repository, field_repository, explorer, access, scorecard, geo, money, limits), `backend/sim/sales_ingestion/` (parser, mapping, dedup, importer, fields), `backend/sim/sales_reports/tools.py`, `backend/sim/sales_sync/` (base, sync, store, mapping, graph_upsert, collectors/{file,xero,sage}.py), `backend/sim/routers/sales_field.py`, `backend/sim/routers/sales_performance.py`, `backend/sim/routers/sales_explorer.py`, `backend/sim/routers/sales_ingestion.py`, `backend/sim/routers/sales_sync.py`, `backend/sim/models/reports.py`, `src/lib/components/field/` (VisitCapture, QuotationBuilder, DocumentCapture, PendingSyncBanner), `src/routes/(app)/field/`, `src/lib/components/insight/` (performance, explorer), `src/routes/(app)/insight/` (dashboard, explorer, analysis), specs `2026-07-19-sales-performance-graph-foundation-design.md`, `2026-07-20-sales-performance-{dashboard,ai-reports,data-ingestion}-design.md`, `2026-07-21-sales-performance-scheduled-reports-forecasting-design.md`, `2026-07-22-sales-performance-{automatic-data-collection,data-explorer,reports-as-notes,dashboard-polish}-design.md`, `2026-07-29-sales-field-capture-graph-v2-design.md`, `2026-07-29-neo4j-removal-design.md` (superseded, kept for cost analysis).

---

## 5. Connectors & data access

**Shared requirements.** Named, admin-configured connections stored in config KV; secrets **Fernet-encrypted at rest** via a dedicated credential-encryption module keyed by a dedicated env var falling back to the app secret; decryption is defensive (legacy plaintext passes through unchanged); passwords/keys are never returned by any API response; connection mutations use row-locked config writes; capability access via the generic access-grants mechanism where user-facing.

**Xero.** App-level OAuth2 (authorize/callback/status/disconnect), encrypted token storage with auto-refresh, organisation info read, an admin page, and a **bill-creation write path** (draft payable bill, used by the invoice-capture automation: OCR → invoice-processor preset extracts vendor/date/subtotal/VAT/total → bill posted via a builtin tool; proven in production, single line item only). Also the read-side collector for sales sync.

**Sage.** OAuth2 connect/callback/status/disconnect for Sage Business Cloud Accounting, mirror of Xero's shape; read-only, sales-side; flagged as never live-verified — and the finance programme concludes the edition is likely wrong for the target client (see §6).

**ERPNext (user-facing rebrand: "SIMERP").** Admin config (status/set/test/delete) around an encrypted-credential client factory; four **builtin agent tools** (item stock lookup, customer search, sales-order list, lead creation), triple-gated: per-model builtin-tool enablement AND a user feature permission AND a configured connection. Deployment artifacts for a co-hosted ERPNext stack + SSO integration; "Open SIMERP" launcher in the user menu. UI copy says SIMERP; the underlying product remains ERPNext.

**Emails.** Send-only email endpoint with attachment resolution from stored files, over admin-configured SMTP (shared util also used for meeting-minutes email and evaluation/report delivery). Not a mailbox/IMAP ingestion feature.

**External relational DB connector.** Admin-managed named connections (Postgres/MySQL), read-only by default with per-connection admin opt-in to DML; **DDL hard-blocked** by textual pre-check regardless; exposed as a general-purpose chat tool via model-level pinning (and as an Analyze source); per-connection access grants decide who may use the tool; test-connection endpoint; sanitized public views of connections.

**Analyze / Insight.** "Analyze" runs one of three predefined analysis modes (descriptive/diagnostic/predictive) or free-form over a chosen source — pasted text, Knowledge Base (RAG), workspace file/folder (via sandboxed Terminal-Server **code execution**, the only honest basis for predictive analysis), or an external relational DB connection. Mechanic: create a hidden archived chat, hand off to the real chat-completion handler (native tool loop, backend-orchestrated), poll for the finished assistant message, extract markdown; results save as Notes. Permission-gated per user feature. "Insight" is the navigation shell hosting the sales performance dashboard, explorer, and analysis pages.

**DataHub.** Navigation/IA requirement rather than a service: a data section with Files (files not attached to any knowledge base), Knowledge (RAG collections, permission-gated per subtree, not at section top), Dashboard/Explorer (sales), each sub-route carrying its own gate; per-tab route pages, not client-side filters.

**Provenance paths.** `backend/sim/routers/xero.py`, `backend/sim/routers/sage.py`, `backend/sim/routers/erpnext.py`, `backend/sim/utils/erpnext_client.py`, `backend/sim/tools/erpnext_tools.py`, `backend/sim/routers/emails.py`, `backend/sim/utils/email.py`, `backend/sim/routers/relational_db.py`, `backend/sim/utils/relational_db.py`, `backend/sim/utils/credential_encryption.py`, `backend/sim/routers/analyze.py`, `src/lib/components/admin/Settings/` (ErpNext, Integrations, RelationalDatabases), `src/routes/(app)/datahub/`, `src/lib/components/desktop/Associate.svelte`, specs `2026-07-19-credential-encryption-design.md`, `2026-07-19-external-relational-db-design.md`, `2026-07-18-desktop-analyze-design.md`, `2026-07-18-datahub-restructure-design.md`, `2026-07-24-erpnext-production-readiness-design.md`.

---

## 6. Finance & operations programme (2026-07-31)

**Status.** Programme-level design, **superseded same-day** by a version hosted in the separate Meridian repo (host platform changed); the SIM audit and four decisions remain the reference. For SIMQX this is a roadmap constraint, not shipped code.

**Audit findings (what SIM has/lacks).** Real: offline/air-gapped posture, security substrate, Xero invoice capture (OCR→extract→draft bill, single line). Absent: three-way matching (no PO/GRN), cost allocation/variance, cashflow/debtors/project finance, contract-risk register, document-driven reminders, real task management (no task table — per-chat checklists only). Sage integration overstated (OAuth stub only).

**Locked decisions carried forward.** (1) A **ledger adapter port** with per-edition drivers (Sage X3 / Sage 300 / others) rather than binding to one Sage edition — the existing Sage Business Cloud connector is likely dead weight for the target client; (2) Sage stays the ledger of record, the platform owns everything **pre-ledger** (capture, matching, allocation, approval); (3) pilot-slice sequencing (a demonstrable slice in ~3 months); (4) ERPNext is a _driver_ behind ports, not the substrate. Design-in from day one: multi-company, multi-currency, inter-company; cost-per-unit denominated in tonnes processed for the pilot client; statutory-expiry (licences/permits) reminders as the softest entry point. Reusable SIM capabilities named for reuse: OCR loaders, propose→confirm document discipline, automations scheduler, calendar+push+email+channels delivery, reports-as-notes, builtin tool registry, ERPNext connector.

**Provenance paths.** spec `docs/superpowers/specs/2026-07-31-finance-operations-programme-design.md` (plus the Xero capture path in `backend/sim/routers/xero.py` and OCR/document utilities it audits).

---

## 7. Calendar

**Purpose.** Multi-calendar personal/org scheduling with attendees and recurrence, integrated with automations and meetings.

**Entities.** Calendar (owner, name, color, default flag); Event (calendar, owner, title, description, start/end epoch, all-day flag, **RRULE recurrence string**, color, location, cancellation flag, free-form data incl. reminder lead time); Attendee (user + pending/accepted/declined RSVP status).

**Flows.** CRUD calendars (set default; delete moves or removes events), list events over a window with recurrence expansion, search events, create/update/delete events, RSVP, per-user calendar feature permission plus per-resource access checks (owner or attendee); events surface via builtin LLM tools (search/create/update/delete calendar events) so models can manage the calendar on the user's behalf — the automations feature checks calendar access for scheduling assistance. Reminder lead times feed web-push notifications. Realtime updates over the socket plane; meeting scheduling links calendar entries to office/meeting surfaces.

**Provenance paths.** `backend/sim/routers/calendar.py`, `backend/sim/models/calendar.py`, `backend/sim/utils/calendar.py`, calendar builtin tools in `backend/sim/tools/builtin.py`, `src/lib/components/calendar/`, `src/routes/(app)/office/` (calendar pages).

---

## 8. Notes

**Purpose.** The rich-text "Desktop/Write" document system — also the universal output target (meeting minutes, analyze results, sales reports all become notes).

**Entities & flows.** Note (owner, title, rich content stored as HTML + markdown fallback, files, category/meta, pinned flag, access grants, folder placement); list/search (fuzzy search backed by trigram indexing), pinned list, create/read/update (partial-update form distinct from create), pin, delete; PDF/MD/TXT export; version history; AI enhancement modes (report/proposal/contract/…); an embedded per-note AI chat panel.

**Realtime collaboration.** Yjs CRDT documents synchronized over Socket.IO: clients join a per-note room (auth checked at join) and a parallel per-document room carrying Yjs updates; a server-side Yjs document manager owns state. **Revocation is enforced live**: any access change sweeps both rooms, re-checking each distinct user's read access (owner or grant, including via groups) and evicting unauthorized sockets and their Yjs membership — closing the audited join-time-only-auth defect.

**Sharing model.** Generic access grants (user/group/public principals, read/write). The group-grant defect spec sets two requirements SIMQX must honor: an admin toggle disabling group grants must actually be enforced at the single grant-write choke point, and a non-admin must not grant access to groups they have no relationship with.

**Model-exposed tools.** Builtin LLM tools to search notes, view a note, write a new note, and replace a note's content — permission- and grant-scoped to the acting user; this is how chat/automations produce and edit documents.

**Provenance paths.** `backend/sim/routers/notes.py`, `backend/sim/models/notes.py`, `backend/sim/models/folders.py`, `backend/sim/models/access_grants.py`, `backend/sim/socket/main.py` (note rooms, Yjs manager, eviction), note tools in `backend/sim/tools/builtin.py`, `src/lib/components/notes/` (NoteEditor and children), `src/routes/(app)/desktop/`, specs `2026-08-03-group-grant-permission-design.md`, `2026-08-03-note-realtime-revocation-design.md`.

---

## 9. Client → staff performance evaluations

**Purpose.** External clients rate staff members via unguessable share links — replacing the inherited model-arena feature (which was removed; chat thumbs-feedback and analytics were preserved separately).

**Entities.** EvaluationRequest (target staff user, creator, optional client name/email and note, optional links to a sales Visit/Client/Deal — the field-capture "request visit feedback" hook — single-use token, pending/completed/expired status derived from expiry, expiry timestamp); EvaluationSubmission (one per request: per-criterion 1–5 scores, computed overall, free-text comment).

**Flows.** Manager (admin-section-gated) creates a request → copies the link; the external client opens a public page by token (no login), sees staff name + fixed criteria (four, labels admin-renamable via config), submits once (token single-use; expiry honored); managers get a per-staff dashboard (averages, counts, trends), staff directory and detail views, request management (list/get/delete), and config (criteria labels). Sales roadmap (v2, deferred): auto-generated requests from visits, sales-specific criteria, merged objective+subjective scorecard; a thin Evaluation projection is written into the sales graph linking submission → rep/visit.

**Permissions.** Creation/dashboard admin-scoped; public endpoints are token-authenticated only, minimal data exposure, no enumeration.

**Provenance paths.** `backend/sim/routers/evaluations.py`, `backend/sim/models/evaluations.py`, `src/routes/(app)/admin/` evaluation pages, public evaluate route under `src/routes/`, spec `2026-07-24-client-staff-performance-evaluations-design.md`.

---

## 10. Analytics

**Purpose.** Admin usage analytics over chat activity (the preserved half of the old evaluations namespace).

**Behavior.** All endpoints gated by a **scoped admin section permission** (an admin can be granted just the analytics section). Views: per-model activity (chats/messages/feedback), per-user activity, message listings, summary, daily stats time series, token usage aggregation, per-model chat lists and model overview. Aggregations computed on demand from chat/message/feedback tables (no ETL job). Feeds admin dashboard charts.

**Provenance paths.** `backend/sim/routers/analytics.py`, `backend/sim/models/chats.py` / `chat_messages.py` / `feedbacks.py` (read side), `src/lib/components/admin/` analytics/evaluations chart components.

---

## 11. Automations

**Purpose.** User-owned scheduled AI jobs: "run this prompt against this model on this schedule", plus specialized branches (sales reports; terminal-workspace jobs).

**Entities.** Automation (owner, name, data = prompt + model + RRULE + optional terminal config + optional sales-report config, active flag, last/next run timestamps); AutomationRun (per-execution history row: linked chat, success/error status, error text).

**Behavior.** RRULE validation (rejecting malformed/exhausted rules; clock-aligned starts for sub-daily frequencies; timezone-aware next-run computation; preview of next N runs); a background scheduler loop claims due automations and executes them; execution builds a headless chat-completion request as the owning user — resolving the model's pinned tools, filters, features, terminal, and relational-DB connection — through the full chat pipeline (so redaction, tool loop, and permissions apply), persisting results as a real chat; the sales-report branch instead runs the report mechanic and persists Report + Note. Per-user feature permission and per-user count limits; owner-only access to an automation; enable/disable toggle; manual "run now"; run history endpoint. Completion notifications via the existing notification channels.

**Provenance paths.** `backend/sim/routers/automations.py`, `backend/sim/models/automations.py`, `backend/sim/utils/automations.py`, `src/lib/components/automations/`, `src/lib/components/AutomationModal.svelte`, `src/routes/(app)/office/` automation pages.

---

## Module-boundary notes for the SIMQX refactor

- **Chunked durable upload** (meetings, presets, transcription jobs) is one reusable contract implemented three times — extract as a platform service with the audit-remediation invariants (atomic byte accounting, truncate-before-append, honest failure signaling).
- **Hidden-chat headless completion** (analyze, sales reports, scheduled reports, channel bot, automations) is one pattern — make it a first-class internal API instead of per-feature mirrors.
- **Microservice contract** (bearer token, multipart audio in, JSON out, health with model/device/warm state) is shared by diarization, MOSS, and OCR services — standardize it.
- **Access grants + join-time-auth + live eviction** should be a single platform capability (notes already has eviction; meetings/channels rooms need the same treatment).
- **Worker↔backend trust** (Simate): per-session opaque callback tokens + static worker token, both fail-closed — reuse for any future agent worker.
- The **sales graph** is the only non-Postgres store; keep its repository/access-filter/explorer split and the two-store "never join, cross-reference by id" rule.
