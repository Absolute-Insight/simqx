# SIMQX P7 — Vertical Domains (Design Spec)

**Status:** draft for approval
**Date:** 2026-08-04
**Sub-project:** P7 of the SIMQX programme. Foundation: [2026-07-30-simqx-foundation-design.md](2026-07-30-simqx-foundation-design.md) (P0).
**Depends on:** P1–P6 (identity, platform services, dispatch, conversation, knowledge, shell). **Blocks:** P8 final deployment profiles.

---

## Goal

The verticals that make SIMQX a business platform rather than a chat product:
meetings and the audio platform, the Simate voice agent, sales (field capture,
performance, ingestion, sync, connectors), calendar, notes, evaluations,
analytics/insight, and automations. This is predominantly **owner-authored SIM
code refactored onto the SIMQX architecture**, not reimplementation.

## Clean-room and provenance note (binding)

Everything in this sub-project is SIM-authored (owner copyright) and may be
carried as source, refactored to SIMQX's schema/naming/architecture rules.
`PROVENANCE.md` records, per domain, "refactored from owner-authored SIM
code" with the source file lists captured in the P7 requirements report.
Exceptions that must be authored fresh: anything that leaned on inherited
Open WebUI plumbing (router glue, config key names, API paths) — the domain
logic moves, its wiring is rewritten.

## Architectural reconciliations (where SIM's design changes under P0)

1. **Sales writes move to Postgres.** SIM treats Neo4j as the sales system of
   record. Under P0 §5.3, sales entities (rep, client, product, deal, visit,
   quotation, invoice, territory, target, evaluation projection) become
   normalized Postgres tables with real FKs; every write emits outbox events;
   P2's projector maintains the Neo4j read model that serves scorecards,
   trends, subtree traversals and similarity dedup. Query contracts and the
   subtree access rule are unchanged; "never join the two stores" becomes
   "the graph is derived, cross-reference by id".
2. **The scheduler is Taskiq** (P2). Automations, calendar alerts, sales
   sync, retention sweeps become Taskiq scheduled tasks with the same
   semantics (atomic claim, owner-timezone RRULE, run-time re-gating).
3. **Extracted platform services** (each implemented once in P7, promoted to
   `platform/`):
   - **Chunked durable upload** — the idempotent, strictly-contiguous,
     status-gated chunk contract (duplicate index → no-op ack, gap →
     conflict, wrong status → conflict; per-resource lock; truncate-to-
     committed-bytes before append; never fabricate success) shared by
     meetings, speaker presets and transcription jobs.
   - **Headless completion** — one internal API for "run the full chat
     pipeline as user U into a hidden chat and await the assistant message"
     (analyze, AI reports, scheduled reports, automations, channel bots).
   - **ML sidecar contract** — bearer token, multipart audio/document in,
     JSON out, health endpoint reporting model/device/warm state — shared by
     diarization, MOSS, OCR and TTS services.
   - **Agent-worker trust** — per-session opaque callback tokens + static
     worker token, both fail-closed, issued/audited by P1's token service
     (Simate today, any future worker tomorrow).

## Locked decisions

| #   | Decision               | Choice                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | Rationale                                          |
| --- | ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------- |
| D1  | Meetings capture       | Three paths carried: in-person chunked mic capture; online-internal via **self-hosted LiveKit SFU with per-participant server-side egress** (deterministic speaker attribution); online-external window+mic capture with diarization. Plus: a **server-side room-finished handler/reaper** (closing SIM's owner-page-is-sole-finisher gap)                                                                                                                                                                                                   | Report §1; audit remediation carried and completed |
| D2  | Diarization            | Two engines behind the sidecar contract: pyannote service (turns + per-label embeddings — load-bearing for voiceprints) and MOSS joint ASR+diarization (simple path; model id operator-fixed, never request-selectable; GPU slot gated)                                                                                                                                                                                                                                                                                                      | Carried                                            |
| D3  | Voiceprints            | Org voiceprint bank with **POPIA biometric compliance first-class**: per-speaker opt-in consent, per-meeting consent + notice records, subject self-service (list/withdraw/object), admin erasure + expiry sweeps, counts-only audit; account deletion registers the fail-closed voiceprint-erasure pre-delete hook (P1)                                                                                                                                                                                                                     | Carried verbatim                                   |
| D4  | Mobile recording       | The recording-audit invariants are design inputs: atomic chunk accounting, finalize verifies server status, honest suspension detection, local mirror + resume from server count, cross-tab recovery, negotiated container, flush on pagehide+visibilitychange                                                                                                                                                                                                                                                                               | Carried                                            |
| D5  | Audio platform         | TTS engine registry (server Kokoro default + OpenAI-compatible/Azure/ElevenLabs adapters; client-side engine the server refuses to synthesize for) and STT registry (faster-whisper local default + API engines); **one resolver** for admin-config × user-preference (client-side-only user overrides, per-engine voice namespacing, sanitize-to-inherit); long-form transcription jobs on the chunk contract                                                                                                                               | Report §2                                          |
| D6  | Kokoro G2P licence     | P0 §14 resolved here: **route 1 is the floor, route 3 is the target**. Ship v1 with `espeak-ng` invoked strictly as a subprocess (Tier D) and a permissive G2P replacing `phonemizer-fork`; run the voice-quality benchmark against a full-Tier-A engine and switch if quality holds. No GPL library is ever loaded in-process (P1 licence gate enforces)                                                                                                                                                                                    | P0 §14                                             |
| D7  | Simate                 | Separate LiveKit Agents worker (own container), explicit dispatch only, all voice I/O local, backend = single brain + redaction choke point; 1:1 sessions ephemeral (Redis TTL store), two-phase spoken confirmation for writes; meeting mode: multi-track room listener, fuzzy wake word (Qwen3-ASR context biasing), **meeting-scoped grounding only** (answers are heard by all), answer-only, spoken track egress-recorded as a synthetic speaker; STT benchmark harness stays part of the domain                                        | Report §3                                          |
| D8  | Sales access           | Hierarchy subtree rule via the projected graph; one access filter for every rep-owned read; money computed server-side at write (qty × unit − discount, minor-unit rounding); client-supplied totals never trusted; propose→confirm discipline for every OCR/LLM-derived write                                                                                                                                                                                                                                                               | Report §4                                          |
| D9  | Sales ingestion & sync | Manual wizard (parse → LLM-suggested mapping, never auto-applied → fuzzy dedup review → commit with per-row error reporting) and collector framework (watched folder, Xero read, Sage read) on Taskiq schedules: per-source cursors, **never advance cursor on failure**, windowed void/delete handling, no cross-source dedup, read-only toward accounting systems                                                                                                                                                                          | Report §4                                          |
| D10 | AI reports             | Headless completion + **typed tools only** (scoped repository reads — the model never sees raw queries), date range pre-bound, deterministic OLS forecasting tool, results persisted as Report rows **and** editable Notes (non-fatal linkage); private to requester                                                                                                                                                                                                                                                                         | Report §4                                          |
| D11 | Connectors             | Xero (OAuth, encrypted tokens, read collector + draft-bill write via builtin tool), ERPNext ("SIMERP" branding, encrypted credentials, four builtin tools, triple gating), send-only SMTP email service, external relational DB tool (P5 D12). **Sage Business Cloud is not carried** — the finance programme found it edition-mismatched; the **ledger adapter port** decision carries instead (Sage editions/ERPNext become drivers behind a port when finance work resumes, pre-ledger capture/matching/approval belongs to the platform) | Report §5–6                                        |
| D12 | Calendar               | Calendars + RRULE events + attendee RSVP + reminder lead times (web-push via P2 alert task, DB-persisted dedup); builtin LLM calendar tools; per-user feature permission + owner/attendee access                                                                                                                                                                                                                                                                                                                                             | Report §7                                          |
| D13 | Notes                  | Rich-text notes (HTML + markdown fallback), folders, pins, version history, exports, AI enhancement modes, per-note AI chat; **Yjs realtime via P2's CRDT service** with live revocation eviction; group-grant rules enforced at the single grant-write choke point (P1); builtin note tools (search/view/write/replace) grant-scoped to the acting user                                                                                                                                                                                     | Report §8; the universal output target             |
| D14 | Evaluations            | Client→staff evaluations by single-use unguessable token links (public form, no login, no enumeration), fixed renamable criteria, manager dashboards; sales hook: visit-linked requests and a thin evaluation projection into the graph                                                                                                                                                                                                                                                                                                      | Report §9                                          |
| D15 | Analytics/Insight      | Admin usage analytics computed on demand from P4's normalized store (per-model, per-user, daily series, token usage) under the analytics subadmin section; Insight section hosts sales dashboard, explorer, analysis; Analyze = three modes + free-form over text/KB/workspace-file/external-DB via headless completion, results as Notes                                                                                                                                                                                                    | Report §10, §5                                     |
| D16 | Automations            | User-owned scheduled AI runs on Taskiq: RRULE with preview, per-user count limits, run history with linked chat, headless completion as the owner (model-pinned tools/features resolved; code interpreter excluded headless), scoped run tokens, notifications                                                                                                                                                                                                                                                                               | Report §11                                         |

## Domain packages (per P0 §9)

```
domains/
  meetings/    capture (chunk service client), livekit, processing pipeline,
               speakers (presets, voiceprints, consent), minutes, translation,
               transcription jobs, audio config (TTS/STT registries + resolver)
  sales/       entities + repositories (Postgres), field capture, performance
               (graph query service client), ingestion wizard, sync collectors,
               reports + forecasting, explorer, connectors (xero, erpnext)
  calendar/
  notes/
  insight/     analytics, evaluations, analyze
  automations/
simate-worker/ (own deployable, not a domain package)
```

Cross-domain touches go through events, the graph projection, headless
completion, and shared identity — a domain importing another domain's
internals is a review failure (P0 §9).

## Key flows (normative details live in the P7 requirements report)

- **Meeting finalize**: transcode/segment → STT (word timestamps) concurrent
  with diarization → overlap alignment → segments + speaker map → voiceprint
  recognition (cosine match, threshold admin-tunable) → optional translation →
  minutes on demand; progress events throughout; all LLM text calls through
  the dispatcher (redaction applies when the configured model is external);
  audio never leaves the deployment.
- **Speaker presets**: intro recording → diarize + transcribe → LLM name
  extraction → user-confirmed roster → applied to next meeting; enrollment
  only with consent; a renamed recognized speaker enrolls under the new name,
  never reinforcing a wrong profile.
- **Field capture**: rep link resolved tri-state; visits (geo, accuracy,
  verification), server-priced quotations, document capture with
  propose→confirm, optional consented visit recording via the meetings
  pipeline, offline pending-sync queue with queue-health reporting; scorecard
  read from the graph read-model.
- **Simate 1:1**: floating panel → session mint (room + user token + callback
  token) → worker dispatch → open-mic conversation; context injected from the
  current page as structured text, composed server-side (worker text is never
  a system prompt); saves only on explicit request.
- **Automation run**: claim → re-gate owner → headless completion with the
  owner's model bindings → chat persisted + linked run row → notify.

## Non-functional acceptance

- Raw audio and voiceprint vectors never cross the egress boundary; every
  LLM call from every domain goes through the P3 dispatcher (import-boundary
  lint + the P2 choke-point suite extended with domain fixtures).
- Sales dashboard/scorecard reads tolerate projector lag (eventually
  consistent); field-capture authorization reads come from Postgres.
- Domain modules ≲500 lines; refactored code is reformatted, renamed and
  retested — no `WEBUI_*`, no inherited key names (P0 §9).
- GPU sharing: sidecars declare VRAM budgets; concurrent-use gates carried
  (single 20 GB card remains the reference constraint).

## Verification

1. Meetings E2E per capture path: record → finalize → segments + speakers →
   minutes → email; kill the worker mid-processing → job resumes/recovers;
   LiveKit room death → server-side finisher completes the meeting.
2. Chunk-contract property tests (shared service): duplicate/gap/wrong-status
   matrix, crash-resume with truncate-to-committed, cross-tab recovery.
3. Voiceprint compliance: consent-off speakers never enrolled; withdrawal
   erases; user deletion aborts when erasure fails (P1 hook); audit rows
   counts-only.
4. Simate: 1:1 session with context injection and a two-phase confirmed
   write; meeting mode wake-word fuzz set; grounding test proves no private
   data reaches a meeting answer; worker outage never breaks a meeting.
5. Sales: Postgres write → projector → scorecard parity fixtures (same
   numbers SIM's graph produced on the reference dataset); subtree access
   matrix incl. cyclic reporting edge; ingestion wizard per-row error
   reporting; sync failure leaves cursor unmoved; Xero draft-bill round-trip
   against a sandbox.
6. Notes: live revocation eviction under concurrent editing; group-grant
   rules at the choke point; note tools scoped to acting user.
7. Evaluations: token single-use, expiry, no enumeration; dashboard averages.
8. Automations: timezone matrix (incl. DST boundary), sub-daily clock
   alignment, re-gating, count limits.
9. Licence gate proves no GPL in-process across the audio stack (espeak-ng
   subprocess only); voice-quality benchmark recorded for the D6 decision.

## Risks

| Risk                                                                              | Mitigation                                                                                                                                                |
| --------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Sales Postgres+projection refactor changes semantics vs SIM's direct-graph writes | Parity fixtures on the reference dataset; the graph query contracts are the spec; field capture keeps propose→confirm so writes are human-verified anyway |
| P7 is the largest sub-project                                                     | It decomposes into six independently shippable domains behind the platform seams; meetings and sales are the long poles and start first                   |
| Kokoro G2P replacement degrades voice quality                                     | D6 keeps subprocess espeak-ng as the shipped floor while the benchmark decides; engine registry makes the swap configuration                              |
| LiveKit/agents stack version drift (worker vs SFU)                                | Worker is its own deployable with pinned deps and a conformance smoke test in CI (dispatch → join → speak)                                                |
