# SIMQX P4 — Conversation (Design Spec)

**Status:** draft for approval
**Date:** 2026-08-04
**Sub-project:** P4 of the SIMQX programme. Foundation: [2026-07-30-simqx-foundation-design.md](2026-07-30-simqx-foundation-design.md) (P0).
**Depends on:** P1 (identity, access grants, audit), P2 (socket gateway, task runner, storage), P3 (completion dispatch, interception, tool loop, generated-task services). **Blocks:** P6 chat UI, P7 domains that speak through chat.

---

## Goal

The conversation domain: chats with fully normalized branching messages,
two-plane streaming that survives tab close, team channels with AI
participation, folders/tags/search, the prompt library, and memories. This is
the sub-project that retires the single largest defect P0 measured — the
chat-as-one-JSON-document blob that left 74% of messages unsearchable.

## Clean-room note (binding)

SIM's chats/channels/prompts/memories/folders routers and models are Open
WebUI-derived — **no code carries over**; this spec encodes their behavior as
requirements (P4 requirements report). SIM's `chat_messages` normalized table
proved the design; SIMQX builds normalized-only.

## Locked decisions

| #   | Decision          | Choice                                                                                                                                                                                                                                                                                                                 | Rationale                                                                              |
| --- | ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| D1  | Message store     | **Normalized-only.** One message table keyed (chat, message id); parent links are the source of truth; children lists and current-leaf are derived server-side; no conversation blob, no dual-write, no backfill machinery                                                                                             | P0 §5.1; deletes ~40% of SIM's chat code                                               |
| D2  | Tree invariants   | Enforced, property-tested: one current-leaf per chat; delete = splice (children die, grandchildren re-parent, leaf moves to deepest survivor); merge = union by id + rebuild links; sibling order = append order                                                                                                       | SIM's read-time "repair" functions exist because these weren't enforced                |
| D3  | Assistant content | **Structured output items are canonical** (ordered text / reasoning / tool-call / code blocks, each with status); plain-string content is a projection. Usage stored normalized with a defined merge rule for continuations                                                                                            | Modern interleaved reasoning/tool/text turns; matches P3's stream builder              |
| D4  | Delivery          | **Two-plane**: completion POST registers a task and returns task ids immediately; all progress flows over the P2 socket gateway to per-user rooms; distributed task registry (Redis) gives stop, active-query, and cross-worker cancel; cancelled tasks persist partial output (done=true) under a cancellation shield | Load-bearing UX: tab-close survival, multi-device, sidebar activity                    |
| D5  | Event protocol    | **Versioned, typed event vocabulary** (delta, final, status, source, files, embeds, replace, error, cancel, chat-active, title, tags, follow-ups, client-execute round-trip), each with documented persistence semantics; channels consume the same protocol through an adapter                                        | Replaces SIM's implicit emitter switch; one protocol for chat + channels + P7 surfaces |
| D6  | Sharing           | Share = **immutable snapshot** in its own store: opaque token, copied title+transcript, explicit owner refresh, grant-gated viewing, all grants revoked on unshare                                                                                                                                                     | Never leak post-share edits implicitly                                                 |
| D7  | Channels          | Three types (standard / private group / DM deduped by participant set); membership rows with per-member last-read for unread counts; one-level threads; edit/delete by authorship, not membership; reactions; manager-gated incoming webhooks with tokened public post; batched sidebar queries from day one           | Parity with SIM behavior incl. its retrofitted fixes                                   |
| D8  | AI in channels    | @model mention or reply-to-model triggers the full P3 pipeline (tools, RAG, hooks included), streaming into the channel via the D5 adapter; per-channel reply mode (thread vs inline)                                                                                                                                  | One brain, no channel-specific model path                                              |
| D9  | Folders           | Per-user hierarchy with sharing via P1 access grants (inherited children, cross-user chat listing with readonly flags); folder data may attach knowledge refs used as chat context                                                                                                                                     | Parity                                                                                 |
| D10 | Tags & search     | Per-user tag vocabulary with orphan GC; tag mutations touch chat metadata only. Search parses filter prefixes (tag/folder/pinned/archived/shared) + **Postgres FTS/trigram** title ranking + message-content FTS with snippet extraction                                                                               | Normalized store makes real FTS possible — the point of D1                             |
| D11 | Prompts           | Slash-command library with version history (diff, rollback, protected active version), grants, paged browse with batched write-access flags                                                                                                                                                                            | Parity incl. versioning                                                                |
| D12 | Memories          | Personal (user/context types, path grouping, provenance) + org memories (separately gated, knowledge-section-scoped writes); dual DB + per-user vector collection; retrieval always filtered by the shared relevance threshold                                                                                         | Prompt-injected content must never include irrelevant neighbors                        |
| D13 | Generated tasks   | Title/tags/follow-ups/query-gen/autocomplete/emoji via P3's task-model service; ACL bypass **only** when the server substituted its own task model                                                                                                                                                                     | Carry SIM's exact substitution rule                                                    |
| D14 | Gate order        | Disabled feature → 404 before any 403                                                                                                                                                                                                                                                                                  | Don't leak feature existence; adopted programme-wide from SIM's org-memories fix       |
| D15 | Edge sanitization | Null-byte stripping, client-timestamp plausibility window (ms→s normalization, reject <2020 or >now+1d), reserved tag name rejection                                                                                                                                                                                   | Each prevented real corruption in SIM                                                  |

## Conceptual data model (all real FKs, `ondelete` explicit, relationship() mapped)

- **chat** — owner FK, title (empty = untitled; no sentinel strings), model list,
  params, archived/pinned flags, folder FK (SET NULL), share-token ref,
  last-read-at, summary. No message content.
- **message** — chat FK (CASCADE), message id unique per chat, parent FK
  (self-referential), author FK, role, content blocks, output items (JSON —
  justified: ordered heterogeneous stream artifacts), model id, status history,
  sources, error, usage columns (typed ints, not JSON), context summary,
  annotation rating + tags, created (sanitized)/updated.
- **chat_file** — chat FK + file FK + message id, unique; created only after a
  read-access check on the file (anti-forgery).
- **shared_chat** — token PK, source chat FK, copied title + transcript
  snapshot (JSON — justified: immutable snapshot by design), refreshed-at.
- **folder** — owner FK, parent FK, name (unique among siblings per owner),
  expanded flag, icon, attached context refs (validated).
- **tag** — owner FK + normalized name, display name; chat↔tag join table
  (not a meta list — normalized store, queryable, GC by FK count).
- **channel / channel_member / channel_message / reaction / channel_webhook /
  channel_file** — per D7; nanosecond-precision message ordering; member rows
  carry role, active, mute, pin, last-read.
- **prompt / prompt_version** — command unique; active-version FK; versions
  append-only with author + note.
- **memory** — owner FK (null = org), type, path, content, provenance
  (source, chat/message/model refs), vector sync state.

Access control for chats, folders, prompts, shared chats: P1's single
access-grant service (read/write, user/group/public, preserve-unmintable rule).

## Behaviors (requirement highlights; the report is normative for detail)

### Chat lifecycle

- Create validates folder refs (own, or shared-with-write; else 404).
- Autosave is a merge: union message maps by id, rebuild links from parents,
  take incoming leaf if valid; absent ids never mean deletion.
- Read: owner; grant-holders on the shared snapshot; folder-share readers;
  admin only when the instance-level admin-chat-access switch is on (audited).
- Delete (permission-gated): cancel in-flight tasks → GC orphan tags → null
  automation refs → cascade rows + snapshot. Bulk variants exist.
- Archive removes from folder, cancels tasks, GCs tags; unarchive restores
  tag rows. Sidebar lists are lightweight rows only, page 60, updated-desc.
- Clone (import permission) records provenance (source chat + leaf at clone
  time); clone-of-shared re-checks share grants.
- Import/export: NDJSON streaming export in batches with short-lived sessions;
  import clears dangling folder refs.
- Context compaction: 409 while streaming; model pick order explicit → last
  assistant model → chat list; checkpoint stored on the message; audit event
  carries dropped-message count only.

### Streaming

- Task registry keyed by chat in Redis; stop broadcasts over pub/sub so any
  worker cancels any task; chat-active(true/false) events bracket work.
- Multi-model fan-out: one assistant message + one task per model; only the
  first task runs chat-level jobs (title/tags); all may generate follow-ups.
- Mid-stream: P3's stream builder lifts tagged regions into output items,
  executes tool calls, re-issues continuation completions until no tool calls
  remain; sources/files events append to the message.
- Persistence modes: realtime-save or save-on-done; cancel persists partials
  with done=true under a shield; provider errors become message-error +
  tasks-cancel + persisted error.
- Post-completion: generated tasks fire; inactive users get web-push (title +
  body + deep link) and optional personal webhook.

### Channels

- Global switch + per-user permission (admins exempt); 404-before-403.
- DM dedup by exact participant set (recreate returns existing + reactivates
  membership). Standard-channel access via grants (public grants allowed);
  group/DM access via membership.
- Sidebar: one batched query — last message time, unread count from last-read,
  DM participants with presence.
- Threads one level deep; reply/quote targets must share the channel (400).
- Realtime: per-channel rooms; new-message echoes client temp id; thread reply
  notifies the root; channel-created joins participants.
- Webhooks: manager-created, secret token, public post endpoint, identity
  rendered from webhook name/avatar, deleted webhooks render a placeholder.

### Folders, tags, search

- Folder delete walks the subtree with delete-or-move-to-root choice
  (delete requires chat-delete permission when chats exist), then revokes
  grants. Shared-subfolder creation happens under the owner's identity.
- Search: filter-prefix parsing; trigram title rank then recency; content FTS
  with ~200-char centered snippet; archived excluded unless requested;
  self-cleaning stale tag rows.

### Prompts & memories

- Prompt versions: history paged, activate any version, never delete the
  active one, diff endpoint; metadata-only edits don't version.
- Memories: batch ops endpoint with per-op status for vector sync; semantic
  query embeds and filters by relevance threshold; rebuild-all re-embeds;
  embedding calls never hold DB connections. Org memories: enable flag 404s
  first; writes require the knowledge admin section; retrieval re-checks the
  read gate per call.

## Analytics contract

The normalized store must serve, without touching content: counts, unique
users/chats, token sums, daily/hourly histograms by model, filterable by date
range and group; per-chat usage stats (models on active path vs history,
role counts, average response time, content lengths). These feed P7 insight.

## Non-functional acceptance

- Chat search reaches **100% of messages** (P0's driving measurement: SIM
  reached 26%). Verified by seeding branching chats and asserting every
  message row is FTS-hit-able.
- Message writes during streaming never race tag/metadata writes (separate
  write paths, no whole-document rewrites).
- Sidebar list, channel list, and browse endpoints are O(1) queries with
  respect to item count (batched; no N+1) — asserted with query counters.
- All P0 §10 rules apply (no blocking calls, no CPU-bound work in-process,
  modules ≲500 lines).

## Verification

1. Property tests: tree invariants (D2) hold under random
   insert/edit/regenerate/delete/merge sequences.
2. Kill the serving worker mid-stream: partial output persisted, client on
   another worker resumes via socket room, stop works cross-worker.
3. Tab-close test: completion continues, push notification delivered, reopened
   client renders the persisted final transcript.
4. Channel AI turn streams through the identical pipeline (hook + tool
   invocations visible in audit) into a thread.
5. Share snapshot: post-share edits invisible until refresh; unshare revokes
   every grant; grant replacement preserves unmintable grants.
6. Search: filter prefixes, tag GC, snippet extraction, 100%-of-messages
   reachability.
7. 404-before-403 verified for channels, memories, org memories, folders.

## Risks

| Risk                                                                         | Mitigation                                                                                                                                |
| ---------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| Normalized-only store meets a client tool that expects whole-document import | Import endpoint accepts full documents and decomposes them; export composes them — the document is an interchange format, never the store |
| Event protocol churn as P6/P7 land                                           | Protocol is versioned from day one; additive-only within a version                                                                        |
| Channel realtime volume on one Redis                                         | Same posture as SIM (Redis manager, local-recipient filtering, proven at target scale); scale path documented in P2                       |
