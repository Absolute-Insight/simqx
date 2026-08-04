# P4 — Conversation: Behavioral Requirements (SIM → SIMQX clean-room)

Scope: chats, messages, streaming, channels, folders/tags/search, prompts, memories, generated tasks.
Requirements and observed behavior only — no code, schema names, API paths, or config keys are to be copied.

## 1. Chat lifecycle

**Chat record.** A chat is an owned resource: unique id (UUID), owner user id, user-visible title, a JSON conversation document (see §2), created/updated epoch timestamps, an optional public-share token, archived flag, pinned flag, freeform metadata (carries the tag list), optional folder reference, an optional list of AI-generated task suggestions, an optional summary, and a "last read" timestamp used for unread indication in lists. Untitled chats are stored with an empty title (the legacy sentinel title "New Chat" is normalized to empty on every read/write).

**Create.** Client sends the full conversation document (may already contain messages); server assigns id, timestamps, and validates any folder reference: the folder must belong to the caller OR be a shared folder the caller has write access to; otherwise 404. Initial messages are dual-written to the normalized message table (best effort; failures logged, never fatal).

**Update (autosave).** The primary update endpoint takes a partial conversation document and merges it into the stored one. History merging is non-destructive: incoming and existing message maps are unioned, children lists are rebuilt purely from parent links, and the "current leaf" pointer is taken from incoming if valid, else existing, else null. Missing IDs in an update never imply deletion — deletion has its own endpoint. After each update the normalized message rows are reconciled (upsert-only) from the merged map. Owner-only.

**Read.** Owner can read; admins can read any chat when an instance-level admin-chat-access switch is on; additionally a non-owner can read if (a) they hold an explicit per-user/group access grant on the shared version of the chat, or (b) the chat sits in a folder shared with them with read access. Reads self-heal data: null bytes are stripped, and a corrupted "current leaf" pointer (pointing at a missing/incomplete message) is repaired to the newest leaf; repairs are persisted only when something changed (avoid write-on-every-read).

**Delete.** Requires a per-user "may delete chats" permission (admins exempt). Authorization happens before side effects. Before deletion: cancel any in-flight generation tasks for that chat; clean up tags orphaned by the deletion; null out references from automation-run records; delete normalized message rows and the shared snapshot. Bulk variants: delete-all-my-chats (same permission), delete-all-in-folder.

**Archive/pin.** Both are owner-only toggles that bump updated/last-read timestamps. Archiving removes the chat from its folder and cancels in-flight generation; archiving also garbage-collects tags that no longer appear on any non-archived chat, and unarchiving re-creates tag rows. Bulk archive-all/unarchive-all exist. Pinned and archived chats are excluded from the default sidebar list (separate endpoints list pinned, archived, per-folder).

**Listing/pagination.** Sidebar list returns lightweight rows only (id, title, timestamps, last-read) — never the conversation blob — with flags to include/exclude folder-resident and pinned chats; ordered updated-desc with id tiebreaker; page size 60. Admin can list any user's chats (summaries), gated by both an admin-users section permission and the instance switch. A "chats using model X" admin view aggregates from the normalized message table with date filters and sortable columns.

**Clone.** Owner (with the chat-import permission) can clone their own chat or any shared chat they can read. The clone records provenance: original chat id and the message id that was the current leaf at clone time; title defaults to "Clone of {title}" and meta/pinned/folder carry over. Clone-of-shared enforces the same grant checks as reading the share.

**Import/export.** Import accepts a batch of full chat documents with optional meta/pinned/timestamps; dangling folder references are silently cleared. Gated by a chat-import permission. Export streams all of a user's chats as NDJSON in batches with short-lived DB sessions (SQLite-friendly). A separate stats export (per-chat aggregates + per-message stat rows including ratings/tags, no content) supports paged JSON or streamed NDJSON, gated on a community-sharing switch for non-admins. A full-DB export exists for super-admins behind an export switch.

**Sharing (public link).** Sharing creates an immutable **snapshot** in a separate shared-chat store: a random token, a copy of title + conversation document, and timestamps. The original chat records the token. Re-sharing refreshes the snapshot in place (same token, new content copy) — edits after sharing are NOT visible until the owner refreshes. Unsharing deletes the snapshot, clears the token, and revokes all access grants. Viewing a share requires an authenticated non-pending user; if the viewer is not the sharer, they need an explicit read grant (per-user or group) on the shared resource, or admin+instance-switch. Access grants on the shared chat are managed by a replacement-set endpoint that must preserve grants the caller isn't allowed to mint (so filtering can't silently unshare). "Unshare all" clears every snapshot, token, and grant for the user. Deleting a file that appears in a shared chat should be discoverable (there is a reverse lookup: shared chats containing file X).

**Per-chat permissions summary.** Distinct user-level permission keys observed: delete chats, share chats, import chats (also gates clone). Sharing publicly is further gated by a sharing-scope filter that can restrict who may create public grants.

**Context compaction.** An owner can request compaction of the active branch: rejected with 409 while a response is streaming; picks a model (explicit → last assistant model on branch → chat's model list); produces a summary checkpoint stored on a message (see contextSummary in §2) and emits an audit event with dropped-message count. Admin-configurable: enable flag, token threshold, prompt template.

## 2. Message model requirements (normalized)

SIM is mid-migration from "chat-as-one-JSON-blob" to a normalized per-message table; SIMQX should be **normalized-first** but must support every field below.

**Tree structure.** Messages form a branching tree: each message has an optional parent id and a derived children-id list. Regeneration adds a sibling under the same parent; editing a user message creates a new branch. The conversation document tracks a single "current leaf" pointer; the visible transcript is the path from root to that leaf. Children lists must always be reconstructible from parent links alone (SIM rebuilds them on read and on merge — treat parent links as the source of truth). Deleting a message splices the tree: its children are removed with it, grandchildren are re-parented to the deleted message's parent, and the current pointer moves to the deepest remaining descendant (last-child chain).

**Per-message fields (all must round-trip):**

- identity: message id (unique per chat; SIM keys rows by chat+message composite), chat id, author user id
- role: user / assistant / system; when absent it is inferred (from structured output role, else opposite of parent's role, defaulting to assistant)
- content: string OR a list of typed blocks (text/image parts)
- output: an ordered list of structured output items for assistant turns (message text segments, reasoning blocks, function/tool-call records with arguments and results, code-interpreter blocks) each with an in-progress/completed status — this is the modern representation that supports interleaved reasoning/tool-use/text
- model id (assistant messages; a chat can interleave multiple models — the chat document also keeps a chat-level model list)
- files: attachments shown on the message (images, documents); server also keeps a relational chat↔file link table (unique per chat+file, with message id) used for access control and RAG context; linking a file requires the caller to actually have read access to it (anti-forgery)
- sources/citations: list of retrieval/tool citation objects (documents, metadata, source descriptor); mid-stream events append them
- embeds: embeddable artifacts attached to the message (replace or append semantics)
- done flag: false while streaming, true when finished (also set on cancel)
- statusHistory: append-only list of status events (searching web, running tool, etc.) shown as progress lines
- error: structured error content when generation failed
- usage: normalized token usage (input/output tokens; accept provider synonyms prompt/completion tokens); merge policy when a message accumulates usage across continuation
- contextSummary: compaction checkpoint text
- annotation: user feedback on the message — rating and tag list (consumed by stats export; the feedback subsystem reads it)
- followUps: model-suggested follow-up questions (delivered by event; stored client-side in the document)
- timestamps: created (client timestamp accepted but sanitized: ms→s normalization, reject <2020 or >now+1day) and updated

**Blob vs rows.** Requirement for SIMQX: a single normalized message store that (a) serves the transcript walk (map of id→message with parent/children links), (b) serves analytics (counts, unique users/chats, token sums, daily/hourly histograms by model — all filterable by date range and user-group), and (c) supports content search. SIM's read path prefers rows, falls back to the blob, and backfills rows opportunistically (self-healing, including patching graphs with unresolved parent references from legacy history) — a clean rebuild needs none of that dual-write machinery, but the migration lesson stands: never lose messages when the two representations disagree; union rather than overwrite.

**Message-level endpoints.** Update message content (owner or admin) — also emits a realtime event so other sessions update; delete message (tree-splice semantics above); inject an arbitrary typed event into a message's event stream (used by external actors/automations to drive UI).

**Chat usage stats.** Per-chat computed aggregates: models used on active path vs whole history, message counts by role, average response time (assistant timestamp minus parent user timestamp), average content lengths, tags, last-message time.

## 3. Streaming & mid-stream event protocol

**Transport.** Completion requests are HTTP POST; the actual streaming to the UI is via **Socket.IO ("events" channel) to a per-user room**, not the HTTP response, whenever the client supplies a session id + chat id. The HTTP call returns immediately with `{status, task_ids, chat_id}` and generation continues as a server-side background task — this is what makes tab-close/reconnect survivable. A legacy/direct path (no session/chat ids) streams SSE (`data: {json}\n\n`) synchronously and surfaces errors as HTTP errors.

**Task registry.** Every generation runs as a named async task registered in Redis keyed by chat id (multi-worker safe; stop commands are broadcast over Redis pub/sub so any worker can cancel a task owned by another). Requirements: list active task ids per chat; check which of a set of chat ids have active work (sidebar spinners); stop all tasks for a chat (owner) ; stop a single task (admin). Deleting/archiving a chat stops its tasks first. On task start emit chat-active(true) to the user; when the last task for a chat finishes emit chat-active(false).

**Multi-model fan-out.** One user turn may target N models: the server creates one assistant message per model (each with its own message id, parent = the user message) and one background task per model. Only the first model's task runs chat-level background jobs (title/tags); all models may run follow-up generation.

**Event vocabulary (client-visible, per message).** Each event is `{type, data}` wrapped with chat id + message id. Types that must exist and their persistence side effects when the emitter is DB-backed:

- completion delta event: incremental `output` items / content deltas, then a final completion event with done=true, full output, chat title, and usage
- status: append to the message's status history
- message (append content) and replace (overwrite content)
- files / embeds: merge into the message's attachment lists (embeds support replace flag)
- source/citation: append citation objects
- follow-ups event: attaches suggested follow-up questions to the message
- title event and tags event: update chat title / chat tags in sidebar live
- error event on the message + a tasks-cancel event to unblock the composer
- code-execution events (execute python / execute tool) for client-side execution round-trips; a bidirectional "event call" channel exists for direct client-side tools and pyodide code interpreter (server asks client to run something and awaits result)
- notification-style events pass through to the UI without persistence

**Persistence during streaming.** Two modes: realtime-save (persist deltas as they stream) or save-on-done (persist the final message once, plus usage). On cancellation the partial output MUST be persisted with done=true (shielded from the cancellation itself) and a tasks-cancel event emitted. On upstream provider error (HTTP 4xx/5xx returned as body), convert to message-error event + tasks-cancel + persist error on the message.

**Mid-stream content intelligence.** The stream handler detects tagged regions in model text (reasoning blocks, code-interpreter blocks) and lifts them into structured output items with attributes and durations; tool-call deltas are accumulated, split, and executed; tool results can spawn citations and file artifacts; when the model requests tools mid-stream, the server executes them and **continues the conversation by issuing a follow-on completion request with the accumulated output converted back to messages** (loop until no more tool calls, with in-progress items marked completed at the end).

**Background jobs after completion.** After a successful assistant turn, background handler runs the enabled generated tasks (§8): title (first turn), tags, follow-ups; results are pushed as events and persisted (title on chat; tags in chat meta; follow-ups on message). If the user is not connected/active when the response finishes, send a web-push notification (chat title + response body + deep link) and optionally the user's personal webhook.

**Interruption semantics.** Stop = cancel the asyncio task (locally or via Redis broadcast). Regenerate = client posts a new completion for a new sibling assistant message; no special server verb. Chats being generated in background continue after tab close; on reopen the client re-fetches the chat (persisted partials) and rejoins the socket room.

**Channel bridge.** When a completion's chat id carries a channel prefix, the emitter translates completion events into channel message-update socket broadcasts so models can answer inside team channels through the identical pipeline (tools, RAG, filters included).

## 4. Channels (team messaging)

**Feature gating.** Global enable switch (403 when off) + per-user channels feature permission (admins exempt).

**Channel types.** Three: standard (admin-created, visible per access grants, users auto-join on first read), private group (creator + invited members/groups), and DM (deduplicated by exact participant set — creating a DM with the same set returns the existing channel and re-activates the requester's membership). Channel record: owner, type, name, description, private flag, freeform data (includes per-channel AI reply mode) and meta, audit columns (updated/archived/deleted with actor ids).

**Membership.** Membership rows track role, active flag (hidden vs shown in the member's sidebar), mute and pin preferences, invited-by/joined/left timestamps, and per-member last-read timestamp. Members can be added by user ids and/or by expanding group ids (owner or admin only); removal similarly. A "manager" role gates webhook administration. Group/dm access = membership; standard-channel access = access-grant check (read/write, public grants allowed, admins bypass); write to a standard channel may be satisfied by a public write grant.

**Sidebar list.** One batched query set regardless of channel count, returning per channel: last message time, unread count (messages after the member's last-read; non-members always 0), and for DMs the participant ids + profiles with online/active status.

**Messages.** Channel message: author, channel, content (text), freeform data (attachments list) and meta, reply-to reference (quote) and parent reference (thread), pin state (flag + by + at), nanosecond timestamps. Threads are one level deep: replies share a parent (thread root); thread reply counts and latest-reply time are returned with root messages (batched). Reply/quote targets must belong to the same channel (400 otherwise). Message list endpoints: paginated channel scroll, thread view, pinned list (write permission required to pin/unpin). Edits and deletes require authorship (membership/write access is not authorship); admins exempt. File attachments in messages create channel↔file link rows.

**Reactions.** Named emoji reactions per message per user; add/remove endpoints share identical guard logic; responses aggregate reactions as {name, users, count}.

**Realtime.** All channel activity is broadcast over Socket.IO to a per-channel room: new message (echoing a client temp id for optimistic UI reconciliation), message update, delete, reaction add/remove, pin update, thread-reply notification to the parent, and channel-created events that also join participants to the room. Marking read updates the member's last-read.

**Notifications.** After posting: members with read access who are NOT currently in the channel room get a web-push (channel name, body, deep link, collapse tag per channel) and, if enabled, their personal webhook.

**AI participation.** A message that mentions a model (structured mention or raw @model-id text), or replies to a model-authored message, triggers a model response: server creates an empty assistant channel message (model id/name in its meta), builds context from the whole thread history (speaker-labelled transcript, thread images inlined, files attached), and runs it through the full chat completion pipeline (streaming into the channel via the bridge in §3). Per-channel AI reply mode chooses threaded (reply into thread) vs inline (top level). Model resolution honors the model's configured tools/filters/features.

**Incoming webhooks.** Channel managers create named webhooks with optional avatar; each has a secret token. A public unauthenticated endpoint accepts {content} at webhook-id+token, posts the message under the webhook identity (identity in message meta; renders with webhook name/avatar, "webhook" role; deleted webhooks render a placeholder), updates last-used, and broadcasts. Webhook avatar served publicly with URL-redirect or embedded-image support and a default fallback.

## 5. Folders, tags, search

**Folders.** Per-user hierarchical folders: name (unique among siblings per owner), optional parent, expanded state (UI persistence), freeform meta (icon) and data (attached file/collection list used as chat RAG context — every attached file must pass read-access validation). Feature-gated (global switch + per-user permission). Integrity maintenance on list: orphaned parent references cleared; inaccessible files removed from folder data. Moving a chat into a folder clears pinned and un-archives it (folder views exclude archived/pinned). Deleting a folder walks the subtree; per subtree folder either deletes contained chats (requires chat-delete permission if any chats exist) or moves them to root, then revokes that folder's access grants. Chat-in-folder queries include children folders.

**Shared folders.** Folders accept access grants (user/group, read/write). Requirements: list folders shared _with_ me (including inherited children of a shared root, with owner display name and my effective permission); read a shared folder's chats across ALL users (rows flagged readonly unless mine, with owner names resolved in one query, and the caller's folder-level permission echoed); create chats in a shared folder with write access; create subfolders in someone else's shared folder (created under the owner's identity to keep the tree consistent); rename/edit with write access; delete only by owner or admin. Grant updates only by owner/admin/write-holder, with the same preserve-existing-grants replacement-set rule.

**Tags.** Tags are per-user rows (id = lowercased name with spaces→underscores, plus display name, plus meta); a chat's tags live as an id list in the chat's metadata. Requirements: add tag (creating the tag row if new; "none" is a reserved, rejected name), remove tag (delete the tag row when its last chat reference goes), list a chat's tags, list all my tags, list chats by tag (dialect-aware JSON containment query), per-tag chat counts in one round trip, and orphan GC hooks on chat delete/archive/tag-regeneration. Tag writes touch only chat metadata — never rewrite the conversation document (a completion may be streaming).

**Search.** One search box parses structured filters from the query text: tag:x (tag "none" = untagged), folder:name (resolved fuzzily to folder ids), pinned:true/false, archived:true/false, shared:true/false; remaining words are the text query. Matching: title match (fuzzy/trigram on Postgres with rank-based ordering: fuzzy rank first, then recency; plain contains on SQLite) OR message-content substring match across (a) normalized message rows, (b) live in-document history, (c) legacy message arrays. Content rows containing null bytes are defensively excluded on Postgres. Results are paginated (60), returned as lightweight rows plus a ~200-char content **snippet** centered on the first match with ellipses. Searching for a single tag: term that yields nothing deletes the stale tag row (self-cleaning). Archived chats are excluded unless the filter asks for them.

## 6. Prompts (library / slash commands)

**Model.** A prompt = slash command (globally unique command string, collision → clear error), display name, template body, optional structured params (data), freeform meta, tag list, active flag, owner, timestamps, and a pointer to the active version. Every content update writes a version-history entry (with optional commit message and an is-production flag on whether to activate the new version immediately); metadata-only updates (name/command/tags) do NOT create versions.

**Versioning.** List history (paged 20), fetch a version, set any historical version as active, delete a version (never the active production one), and compute a diff between two versions. History read requires read access; version manipulation requires write access.

**Access control.** Owner + access grants (read/write, user/group, public gated by a sharing permission); an instance flag may let admins bypass workspace ACLs. Creation requires a workspace-prompts (or prompts-import) permission. List endpoints: full list for pickers (all readable), and a paged/searchable/filterable browse (query, tag, view filter, sort, page 30) returning each row with a computed write-access flag (batched, not N per-row checks). Tag vocabulary endpoint. Active toggle (write access) so a command can be disabled without deletion.

**Consumption semantics (frontend).** Typing the command inserts the template; templates support placeholder variables substituted client-side (user/system context and typed input placeholders). Server-side task templates share the same placeholder engine (§8).

## 7. Memories

**Feature gating.** Global memories switch (404 when off) + per-user memories permission (403).

**Personal memories.** A memory = free-form text with a type (two user-facing types: explicit "user" facts vs implicit "context"; anything unrecognized normalizes to context), an optional hierarchical path (folder-like grouping), provenance meta (created by manual/tool/background-review, plus originating chat/message/model when written by the assistant), timestamps. Storage is dual: DB row + embedding in a per-user vector collection (vector text combines path + content).

**Operations.** CRUD singly; a batch operations endpoint applies add/replace/remove/move ops (used by the assistant's memory tool and a background review job — source recorded), validating ops and returning per-op status (created/updated/deleted) so the caller can sync vectors; structural reads: keyword search over rows, list path groups, read one path (optionally with children); semantic query: embed the query and return top-k above the shared RAG relevance threshold (never return irrelevant neighbors — memories are prompt-injected); rebuild-all-embeddings (drop collection, re-embed in parallel); delete-all (rows + collection). Embedding calls must not hold DB connections (external API latency).

**Org memories.** A deployment-wide shared collection: readable by anyone with the memories permission, writable only by admins holding the knowledge admin-section permission (a bad org memory is injected into every user's prompt — deployment-wide blast radius). Separately gated by an org-memories enable flag that 404s before any 403 (don't leak feature existence). Org memory retrieval used during chat must re-check the read gate on every call, and applies the same relevance threshold. Type "org"; add/list/delete endpoints (route ordering must keep the org routes from being swallowed by id-parameterized routes).

## 8. Generated-task behaviors (title, tags, follow-ups, queries, …)

All run against a configurable **task model** (separate defaults for local vs external model families; falls back to the chat's model), with per-feature enable flags and per-feature prompt templates (empty template → built-in default). Every payload is marked with a task type + originating chat id in metadata, is passed through the pipeline inlet filters, and is non-streamed. Access-control bypass applies **only** when the server substituted its own task model for the user's; if the user's model is used directly, normal model ACLs apply. Disabled features return 200 with an informational detail (title/tags/follow-ups) or 400 (queries/autocomplete) — the client treats both as "skip".

- **Title**: generated after the first exchange from the transcript; capped output tokens; result persisted to the chat and pushed by title event. Requires an explicit model.
- **Tags**: generated after completions from the transcript; replaces the chat's tag set (meta-only write, orphan GC, tag "none" filtered), pushed by tags event.
- **Follow-ups**: list of suggested next user questions, attached to the finished assistant message by event.
- **Query generation**: distills the conversation into search queries; two independent switches for web-search vs retrieval; supports request-scoped caching so one turn doesn't regenerate.
- **Autocomplete**: inline composer completion with a configurable input-length cap (413-style rejection beyond it).
- **Image prompt generation**: turns conversation into an image-generation prompt.
- **Emoji**: single-emoji summarization (hard 4-token cap) — used for voice/status affordances.
- **MOA (mixture-of-agents)**: merges multiple model responses to one prompt into a consolidated answer; may stream.
- **Active-chats check**: given chat ids, return which have running tasks (drives sidebar activity indicators).
- Admin task-config endpoint exposes all switches/templates; voice-mode prompt template also lives here.
- Chat-level "tasks" column: chats store a list of AI-suggested task dicts, updatable/readable via lightweight column-only accessors (used by planner/automation surfaces).

## 9. Rebuild recommendations

1. **Normalize messages from day one.** One message table keyed (chat, message-id) with parent links as source of truth; derive children/current-leaf server-side; no conversation-blob mirror. Keep a small chat-level document for UI prefs (model list, params) only. This deletes ~40% of SIM's chat code (dual-write, backfill, reconcile, repair paths).
2. **Make the tree invariants explicit**: single current-leaf pointer per chat; delete = splice (children die, grandchildren re-parent); merge = union by id + rebuild links; sibling order = children list append order. Property-test these — SIM's repair functions exist because they weren't enforced.
3. **Keep the two-plane delivery design**: HTTP kicks off a registered background task and returns task ids; all progress flows over a socket room per user; a distributed task registry (Redis) supports stop/active-query/cross-worker cancel; cancelled tasks must persist partial output with a done flag under a cancellation shield. This is the load-bearing feature (tab-close survival, multi-device).
4. **Define a versioned, typed event protocol** (delta, final, status, source, files, embeds, replace, error, cancel, active, title, tags, follow-ups, execute-roundtrip) with documented persistence semantics per type, instead of SIM's implicit emitter switch. Same protocol reused for channel AI responses via an adapter.
5. **Structured output items** (text / reasoning / tool-call / code blocks with status) as the canonical assistant content; string content is a projection. Store usage normalized with a merge rule.
6. **Share = snapshot**, not a live view: separate store, opaque token, explicit refresh, grant-gated viewing, all-grants revoked on unshare. Never leak post-share edits implicitly.
7. **Access-grant layer is cross-cutting** (shared chats, folders, channels, prompts): one resource-grant service with read/write levels, user/group/public principals, a "replacement set must preserve unmintable existing grants" rule, and batched "which of these ids can user write" queries.
8. **Tags in chat metadata + per-user tag vocabulary with GC** is fine — but route every tag mutation through metadata-only writes so streaming saves can't race the tag writer.
9. **Search**: implement filter-prefix parsing (tag/folder/pinned/archived/shared) + trigram/FTS title ranking + message-content match with snippet extraction as an explicit spec; on Postgres use proper FTS rather than substring EXISTS subqueries.
10. **Channels**: keep the three types with dedup'd DMs, membership-with-last-read for unread counts, one-level threads, authorship-not-membership edit/delete rule, room-based broadcast with client temp-id echo, manager-gated incoming webhooks with tokened public post. Design list endpoints batched from the start (SIM retrofitted every one).
11. **Task-model substitution rule**: generated tasks may bypass model ACLs only when the server swapped in its own configured task model — carry this exact rule over.
12. **Feature gates order**: 404 for disabled features before 403 for permission (SIM does this deliberately for org memories) — adopt globally.
13. **Sanitize at the edges**: null-byte stripping, timestamp normalization (ms→s, plausibility window), and reserved-name checks ("none" tag) are cheap and prevented real corruption in SIM.
14. **Memory relevance threshold**: any prompt-injected retrieval (personal or org memories) must filter by the shared relevance threshold; org-memory writes are a privileged, section-scoped admin capability.
