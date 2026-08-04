# P3 — Inference Providers, Model Management, Extensibility (SIM behavioral requirements for SIMQX)

Scope: provider adapters, model registry/access, completion dispatch & interception, tool calling, the exec()-based plugin surface (to be rebuilt as out-of-process Hooks), MCP, Workshop UX, image generation. Requirements only — no SIM code, schema, paths, or config key names may be copied.

Sources read: provider routers (OpenAI-compatible ~1800 ln, Ollama ~1700 ln), model router, dispatch middleware (~5700 ln), chat dispatch util, filter/plugin/tools/task/valves utils, functions/pipelines/tools/skills routers, pipe-model loader, MCP client, images router, image-gen design spec, Langflow pipe, workshop frontend routes.

---

## 1. Provider adapters

### 1.1 Connection model (both provider families)

- SIM supports **two first-class provider families**: OpenAI-compatible HTTP endpoints and Ollama-native endpoints. Each family holds an ordered list of connections: parallel arrays of base URLs and API keys, plus a per-connection config object keyed by list index (with legacy fallback keyed by URL). Key list is auto-normalized to the URL list length (truncated / padded with empty strings).
- Per-connection config surface (requirements to preserve):
  - **enable/disable** the connection without deleting it.
  - **auth type**: bearer (default), none, session (forward the caller's own SIM session token + cookies), system OAuth (use the user's SSO access token), and Azure Entra ID (managed-credential token minted server-side).
  - **custom headers** (dict) with template interpolation (user info, chat id) resolved at request time.
  - **model id allow-list**: when set, the connection is never probed for models — the listed ids are fabricated into the model list directly (also used for Azure where /models often can't be listed).
  - **prefix id / namespace**: every model id from the connection is prefixed (`prefix.model`); the prefix is stripped again before dispatching upstream. Guarantees uniqueness across connections serving identically-named models.
  - **tags** applied to every model from the connection (drives model-picker grouping/filtering).
  - **connection type**: `external` vs `local`. Default is external for OpenAI-compatible, local for Ollama. This flag is **load-bearing for POPIA redaction**: redaction engages only for external destinations, and the task-model selector distinguishes local vs external.
  - **provider hint** (e.g. llama.cpp, azure) driving provider-specific behavior (see below).
  - **API flavor**: chat-completions (default) vs Responses-API per connection.
- Admin-only endpoints: get config, update config (with events published on change), and **verify connection** (probe the models endpoint with the candidate URL/key/config before saving; Azure and Anthropic have dedicated probe paths).
- Model-list fetches use a short dedicated timeout distinct from the long chat timeout; chat requests use a pooled HTTP session; streamed upstream responses are proxied with stale encoding headers (content-length/encoding/transfer-encoding) stripped.

### 1.2 Provider-specific behaviors (OpenAI-compatible path)

- **Anthropic**: URLs recognized as Anthropic get a native model-listing call instead of the OpenAI list shape. Tool-call ids are sanitized to `[A-Za-z0-9_-]+` deterministically across assistant tool_calls and matching tool results (Anthropic's compat endpoint rejects other characters); applied for all providers as a no-op safety.
- **Azure OpenAI**: two URL shapes supported — the modern unified v1 base (model stays in the body) and the legacy per-deployment shape (model name is sanitized against path traversal, percent-encoded, and interpolated into the deployment URL; api-version applied; payload filtered to an allow-list of parameters that varies by api-version). Auth via api-key header unless Entra ID.
- **Reasoning-model handling** (o-series / GPT-5+ detection by id pattern): max-tokens renamed to the completion-token variant; system role rewritten to developer (or user for the oldest models); temperature stripped when not 1 (Azure). For non-OpenAI hosts the completion-token variant is converted back to plain max-tokens.
- **Responses API support**: per-connection opt-in. Chat-completions payloads are converted (messages → typed input items; system → instructions; tool definitions flattened; tool_calls/tool results → function_call / function_call_output items; images → input-image parts; unsupported params dropped; stored bookkeeping fields stripped before replay). Non-streaming results are converted back to chat-completion shape. Optional **stateful mode** (env-gated) carries previous-response-id across tool-call iterations so only new items are re-sent.
- **OpenRouter**: referer/title headers added. **llama.cpp**: model "loaded" state derived from a status field (loaded/sleeping vs loading/unloaded) and surfaced on the model object; llama.cpp timing stats merged into usage.
- **Multimodal tool-result fix-up**: chat-completions providers get image parts stripped from tool messages (text concatenated); images are re-attached as a synthetic user message.
- **Model-list hygiene**: for the official OpenAI host, non-chat models (embeddings, TTS, whisper, dall-e, legacy babbage/davinci) are filtered out.
- **Pipelines-server hint**: models carrying a pipeline marker get user identity (id/email/name/role) injected into the payload (Pipelines-server convention).
- **Error contract**: upstream non-2xx responses (including SSE-content-type errors) are read fully, logged, published as a provider-failure telemetry/audit event (provider, base URL, key ref, status, requested model, upstream error), and relayed to the caller with the upstream status/body rather than masked as 500.
- **Speech synthesis passthrough** exists on the OpenAI router (cache-by-body-hash to disk) and a **generic passthrough proxy** to arbitrary provider paths exists but is disabled by default (env opt-in) and is unconditionally treated as external for redaction (refused when a redaction policy is enforced).
- **Embeddings**: same connection resolution by model id; Azure deployment URL handling mirrored.

### 1.3 Ollama adapter

- Same multi-connection surface (URLs, keys optional, per-connection config: enable, prefix, tags, model allow-list, connection type default local).
- Native Ollama API is proxied (chat, generate, embeddings, model management: pull/push/create/copy/delete/show, version, loaded-model list) with per-connection auth headers; model ids are de-prefixed before upstream calls and re-prefixed in listings.
- Chat dispatch converts an OpenAI-shape payload into Ollama's native shape (options dict for sampling params) and converts responses (streaming and not) back into OpenAI chat-completion shape, so **everything downstream sees one canonical OpenAI-like shape**.
- Loaded/unloaded state surfaced (expiry field presence = loaded).

### 1.4 POPIA choke-point contract (must survive rebuild)

- All chat traffic is supposed to flow through one internal dispatch function where outbound redaction runs. Provider routes **refuse direct calls** when a redaction policy is enforced for the destination and the request did not pass through the choke point (a request-scoped flag set by the dispatcher marks "policy decided"). The Responses route and the passthrough proxy are refused outright under an enforced policy (their streaming shapes can't be restored). Fail-closed: redaction failure blocks the send with a 4xx/502, never leaks.

---

## 2. Model registry & access

### 2.1 Aggregated model list

- The effective model list = **pipe-function models** (plugin-provided "custom models") + OpenAI-family models + Ollama models, merged, then overlaid with **workspace model records** from the DB.
- Per-family lists are cached (short TTL, per-user cache key) and the merged dict is held in app state (optionally a Redis-backed dict for multi-worker deployments); a base-model cache flag controls whether the expensive upstream re-probe happens per request or only on explicit refresh.
- Workspace model records have two modes:
  - **Override of a base model** (same id, no base-model reference): renames, attaches metadata, can deactivate (hides) the base model.
  - **Preset/derived model** (own id + base-model reference): appears as a new model; inherits owner family, connection type, pipe flag, provider hint, loaded state from the base; carries its own name, metadata, params. Ollama base lookup also matches on the name before the tag separator.
- Each model record carries: name, profile image, description, tags, suggested prompts, **capabilities map**, **params** (sampling defaults + system prompt), attached **knowledge** (collections/files/notes), attached **tool ids, filter ids, action ids, skill ids**, per-category **builtin-tool toggles**, active flag, access grants.
- **Global model defaults**: an admin-configured default metadata blob applied to every model, with per-model values winning; capabilities merge key-by-key.
- Model objects returned to clients strip `params` (system prompt is admin-curated, considered sensitive) for read-only callers; owners/write-grant holders/admins get the full object.
- Actions and filters attached to a model (plus globally-enabled ones) are resolved into display items (id, name, description, icon, user-valves flag) on the model object, ordered by a priority read from each plugin's valve settings; filters with a `toggle` attribute surface as user-togglable chips.

### 2.2 Access control

- Access is grant-based (resource type = model; principal = user/group/public; permission read/write) with owner and admin overrides; an env flag can bypass model ACL entirely; regular admins can be scoped like users (super-admin distinction).
- Read access filters the model list per user (batched grant query, not per-model). Chained base models are checked too (a preset can't smuggle access to a base model the user can't read).
- Models with **no DB record** are visible only to super-admins until an admin creates a record (the access-update endpoint auto-creates a minimal record for direct provider models).
- Workspace permissions gate creating/importing/exporting models (`workspace.models*` style permission keys); sharing publicly requires a separate sharing permission; grant filtering preserves pre-existing grants when the caller lacks permission to (un)share.
- CRUD surface: paginated/searchable list (query, tag, view filter, ordering), tags listing, create, update, toggle active, per-model access update, delete, delete-all (admin), export/import (JSON, with per-item write-access enforcement and knowledge-file access verification), admin sync (replace-all).
- Knowledge attachments are verified at save time: every referenced file must be readable by the caller (403 otherwise; import skips such models).
- Model profile images are served through a dedicated endpoint that only returns safe raster types inline, optionally 302s to http(s) URLs behind a privacy flag, and validates static-path redirects against traversal.

### 2.3 Default models & params/presets

- Per-user / per-deployment default model(s) is a config value (comma-separated multi-model supported by the UI); ordering of the picker is configurable.
- Model **params** stored on the record are applied server-side at dispatch: sampling params merged into the payload (Ollama gets them as native options), plus a `custom_params` escape hatch (JSON-parsed strings, deep-merged, wins over typed params). SIM-internal params (streaming toggle, stream chunk size, function-calling mode, reasoning-tag override, context-compaction threshold, system prompt) are stripped before hitting providers.
- The model system prompt supports template variables (user name/email/location/groups, current date/time/weekday, prompt/messages truncation helpers).

### 2.4 Task model selection

- Background/auxiliary generations (title, tags, follow-ups, retrieval/web-search query generation, image-prompt generation, autocomplete, emoji, prompt-based function calling, MoA merge) use a **designated task model**: two config slots — one used when the primary chat model is local, one when it is external. Fallback is the chat model itself. Task calls are marked with a task type in metadata (so pipes/filters can detect them), bypass ACL as internal calls, and still pass through the redaction choke point.

---

## 3. Completion dispatch pipeline & interception points

### 3.1 Canonical dispatcher

A single internal function receives (request, OpenAI-shape payload, user) and:

1. Resolves the model from the aggregated registry (also handling **direct client-side connections**, where the browser owns the provider connection and completions are relayed over the websocket to the client, which executes them — requires an active socket session).
2. Enforces model ACL (unless internal bypass).
3. Applies **outbound PII redaction** (no-op for local targets), notifying the user via a status event with entity counts only (audit-only mode reports "would have been removed").
4. Routes by model kind: **pipe function** (plugin-provided model) → in-process plugin call; **Ollama** → payload conversion + native call + response re-conversion; otherwise **OpenAI-compatible** route.
5. Applies inbound redaction-restoration to the response (streaming-aware).

### 3.2 Pre-dispatch payload processing (ordered)

For UI chats a rich pre-processing step runs before the dispatcher. Order matters and must be preserved as a requirements sequence:

1. Apply model params (pop from payload; capture model system prompt).
2. Reload the message chain **from the DB** (not the client payload) when a stored chat id + user message id exist — the DB preserves structured output items (tool calls, reasoning) that the frontend flattens; re-inject image attachments as image-url parts; support "continue generation" by appending the partial assistant message; support a "guided regeneration" instruction appended as an extra user turn.
3. **Context compaction**: when configured thresholds are exceeded, older turns are summarized and replaced; the summary is injected as a system-message addendum; failures fall back to full history.
4. Convert stored assistant output items into clean OpenAI messages (tool_calls + tool-result messages), with provider-aware reasoning replay (think-tags for Ollama, a reasoning-content field for llama.cpp, omit for strict providers); orphaned tool-call/tool-result pairs are pruned.
5. Re-resolve system prompt variables; convert remote image URLs to base64.
6. **Folder ("project") context**: chats inside a folder inherit the folder's system prompt and its files (as RAG files in legacy mode; as metadata for builtin knowledge tools in native mode).
7. **Model knowledge**: attached collections/files become RAG file items (legacy mode) or are handed to builtin knowledge tools (native mode); status events emitted.
8. **Pipeline inlet filters** (remote Pipelines servers) then **function inlet filters** (local plugins) mutate the payload (see §5).
9. **Feature flags** from the client (each re-validated server-side against user permissions): voice mode (prompt template injected), memory (user memory context injected), web search, image generation, code interpreter. In legacy function-calling mode these run as forced pre-steps (query generation → web search → RAG injection; image-prompt generation → image creation, with results emitted as file events and a system-message context note telling the model what happened). In native mode they are skipped here and injected as builtin tools instead.
10. **Skills**: skill ids come from explicit selection, model-attached skills, and inline `<$skillId|label>` mentions in message text. Mentioned skills (or all, when builtin tools are unavailable) get full content injected as system-message blocks; the rest surface as a manifest (id/name/description) plus a view-skill tool for on-demand loading. Mention markup is stripped from what the model sees; an empty prompt after stripping falls back to skill names (some providers reject empty content).
11. **Tool resolution** (see §4) — server tools, MCP servers, terminal servers, relational-DB tools, domain report tools, client-side ("direct") tool servers, then builtin tools.
12. **RAG**: attached files trigger query generation (skippable when everything is full-context), embedding/hybrid search with configurable top-k/reranking/relevance threshold, and citation-source injection via a RAG template into system or user message (env choice). Pre-RAG system/user prompt snapshots are saved so the tool loop can restore-and-reapply without duplicating templates. A model capability can disable file context entirely; a plugin file-handler flag can claim files and suppress RAG.
13. Final hygiene: strip empty content blocks (Gemini/Claude reject them), merge duplicate system messages into one at position 0 (strict chat templates), emit citation events.

### 3.3 Response processing (streaming)

- The server consumes the provider SSE stream and re-emits normalized events over the websocket (the client does not parse provider deltas). An **output-item model** (message / reasoning / function_call / function_call_output / code-interpreter items with ids, status, timestamps) is built incrementally and persisted to the chat record — this is the durable representation of an assistant turn.
- Requirements within the stream handler:
  - Delta **batching**: content deltas are coalesced (configurable chunk size, per-model override) and flushed on type changes; tool-call argument deltas accumulate per index.
  - **Reasoning capture** from three sources: explicit reasoning/thinking delta fields, provider reasoning-details structures (merged by index), and inline tag detection (configurable tag pair per model; a default set of think/reason tag dialects) with attribute parsing, duration tracking, and completion inference.
  - **Solution tags** and **code-interpreter tags** similarly detected; a code-interpreter block ends the stream, executes, and re-prompts (see below).
  - Responses-API event stream handled natively (item added / content part / deltas / done / completed), including server-side tool items (web search / file search / computer use) rendered as collapsible tool blocks, URL-citation annotations emitted as source events, usage merge, and response-id capture for stateful mode.
  - **Usage normalization** across providers (including llama.cpp timings), merged cumulatively and persisted.
  - Inline base64 images in deltas are uploaded and replaced with file URLs (env-gated); generated-image deltas become file events attached to the message.
  - Plain non-SSE error lines mid-stream are normalized into error events; provider errors are persisted onto the message and emitted.
  - Cancellation persists partial output and emits a tasks-cancelled event; stream cleanup releases the upstream connection.
  - Realtime DB save per delta is env-gated; otherwise a single final save (done flag, output, usage).
  - Completion side effects: title of chat re-fetched and sent with the done event; push notification and per-user webhook when the user is inactive; **outlet filters** run (see §5); **background tasks** run (title/tags/follow-ups via task model, each behind a per-request toggle; memory review) — all after the visible stream finishes.
- Non-streaming responses go through an equivalent handler: error propagation, output-item synthesis from the message (including reasoning fields), completion events, DB persist, webhook, outlet filters, background tasks. For API callers (no event emitter) outlet filters can still run behind an env flag, with the assistant message reconstructed from the raw stream.

---

## 4. Tool calling

### 4.1 Two function-calling modes (per request/model param)

- **Native mode (default)**: resolved tool specs are attached to the provider payload as OpenAI function tools. The stream handler collects tool_calls (delta-merged by index; a workaround splits concatenated multi-JSON argument blobs into separate calls with fresh ids), executes them server-side, appends function_call / function_call_output items, and **re-dispatches** the conversation (loop capped by a configurable max-iteration env; hitting the cap surfaces an error event). Tool arguments are parsed leniently (python-literal fallback then JSON; unparseable arguments produce an error tool-result instead of aborting). Between iterations the pre-RAG prompt state is restored and source context re-applied so RAG templates never stack.
- **Legacy/prompt mode**: a task-model call renders tool specs into a system prompt (configurable template) with recent chat history, expects a JSON tool-call object back, executes the calls, and injects results as citation-style context for the main completion (single-shot; no loop).
- Explicit caller-provided tools in the payload **bypass all server-side resolution** (an empty list opts out of builtin injection); tools added by inlet filters are merged in native mode.

### 4.2 Tool sources (one namespace, collision-resolved by prefixing)

1. **Workspace tools**: user-authored Python toolkits stored in the DB (see §5). Each public method becomes a tool; specs derived from type hints + reST docstrings into Pydantic → OpenAI function schemas; string/number coercion applied to model-supplied args; reserved dunder params hidden from the model and injected at call time (request, user, event emitter/caller, metadata, chat/message ids, files, messages, model). Per-tool ACL enforced at resolution.
2. **OpenAPI tool servers** (admin-configured connections): the server's OpenAPI spec (URL or pasted JSON/YAML) is converted operation-by-operation (operationId → tool name; path/query/body parameters merged per OpenAPI precedence; $ref resolution with cycle guard; enum hints appended to descriptions). Execution builds the concrete HTTP call (path templating, query encoding, JSON body), honors bearer/session/system-OAuth/OAuth-2.1 auth + custom headers + optional user-info forwarding headers (with chat/message id headers), returns (data, headers); binary responses become data URIs; inline content-disposition triggers **embed** rendering in the chat (iframe/location), with an optional secondary "result context" for the model. Specs cached in app state/Redis and refreshed on config change; per-connection function-name allow/deny filter; per-connection access grants.
3. **MCP servers** (see §6).
4. **Terminal servers**: OpenAPI-like tool servers with extra behavior — working-directory fetched live and appended to the run-command description; optional server-provided system prompt injected; session key = chat id; results trigger UI refresh events (file display/write/run). Gated by a model capability flag.
5. **Relational-DB tools** and **domain report tools** (sales): resolved by id/flag with their own capability gates.
6. **Client-side ("direct") tool servers**: the browser registers tool specs; execution round-trips over the websocket to the client (event-call with tool name/params/server info), so private/local tools never touch the server's network.
7. **Builtin tools** (native mode only, UI sessions only — API callers must opt in explicitly): a large set injected per feature/config/permission/model-capability gates, grouped by category toggles on the model record: time utilities; knowledge-base browsing/query (shape varies: model-attached knowledge narrows the set; an env flag swaps in an exec-style KB tool); chat history search; memory CRUD+search; web search + URL fetch; image generate/edit; code interpreter; notes CRUD; channel search; skills viewer; task planner (create/update task lists); automations CRUD; calendar CRUD; ERP tools (when configured); research-crew tools (sidecar, off by default). Every category = global config flag AND model capability AND per-user feature permission AND per-model category toggle.

- Tool results: normalized to strings for the LLM; image data-URIs extracted into display files (and re-fed to vision models as image parts in a follow-up user message when the provider can't take images in tool messages); MCP content lists unpacked (text/JSON parsing, images/audio/resources → files); citation sources extracted from known retrieval-ish tools (web search, URL fetch, file/KB viewers) and emitted as source events with grouped metadata.
- A tool declaring a file-handler flag suppresses the RAG file pipeline for that request.

---

## 5. Functions/Pipelines capability surface (SIMQX: out-of-process Hooks)

### 5.1 Mechanism today (to be replaced, capabilities preserved)

- Plugins are **Python source strings stored in the DB**, exec()'d into synthetic modules, cached per-process keyed by content (so edits hot-reload); import paths rewritten to the host package; a frontmatter docstring supplies manifest metadata (title/author/version/description/icon/**requirements**). Requirements are pip-installed at load (env-gated, offline-aware, deduplicated set, at startup for all active plugins + admin tools). Load failure auto-deactivates the plugin. This in-process exec model is exactly what SIMQX replaces with out-of-process Hooks; everything below is the behavior contract.

### 5.2 Plugin types (class-per-type convention)

- **Pipe** — provides model(s). A single pipe = one model (id = plugin id); a **manifold** exposes a `pipes` listing (static list, sync or async callable) whose entries become namespaced sub-models (`pluginId.subId`). Pipe models appear in the model picker like any provider model, participate in ACL, presets, and metadata overlay. The pipe callable receives the OpenAI payload plus opt-in context params (user + user-valves, event emitter/caller, chat/session/message ids, task type + task payload, files, metadata, resolved tools dict, OAuth token, request). Return types honored: string, dict (OpenAI response), Pydantic model, sync/async generator of chunks (strings or dicts or SSE lines), or a full streaming response — all normalized to OpenAI chat-completion / SSE shape. Errors become structured error payloads. **Redaction contract**: a pipe declares its destination as external or local (per-manifold-entry override allowed); anything undeclared or malformed is treated as external (fail-closed).
- **Filter** — request/response interceptors with three hooks: **inlet** (mutate request payload before dispatch), **stream** (transform each streamed event; loaded from cache without DB check for speed), **outlet** (mutate the final message list after completion; changed content is persisted with the original kept alongside, and a sync event updates the client). Filter scoping: **global** filters (toggled per-plugin) apply to every model; model-attached filters apply per model. A filter may declare a `toggle` attribute making it user-switchable per chat (appears as a chip; only enabled ids run). Order = priority value from valve settings, then id. A file-handler attribute claims file processing (suppresses RAG). Inlet/outlet also run for **remote Pipelines servers** (an OpenAI-compatible sidecar hosting Python pipelines): any connection whose model list carries pipeline filter metadata gets inlet/outlet HTTP calls (user info + payload) in priority order, applied to matching target models or wildcard-all; HTTP error details propagate to the user.
- **Action** — message-level buttons. Appear on assistant messages (per-model attach or global); a plugin may expose multiple named sub-actions with icons. Invoked explicitly by the user; receives the message context and can emit events/edit content. (Action execution endpoint lives with chat routes; registry behavior is as above.)
- **Event** — background subscribers to the internal event bus (plugin type recognized by loader; hooks keyed by event names).

### 5.3 Valves (config) — must be preserved as Hook config

- **Valves**: admin-scoped, typed (Pydantic-schema-equivalent) config per plugin/tool. Schema is served to the UI to auto-render a settings form; supports select inputs with static options or **dynamic options resolved by calling a method on the schema class** (optionally user-aware). Values validated on save; stored (optionally encrypted at rest with the app secret key); a reserved priority field orders filters/actions.
- **UserValves**: same idea but per-user values, editable by any user with read access to the plugin/tool; injected into the user context on every call.
- Endpoints for both scopes: get values, get schema, update (validated). Admin plugin management: list (with type/user info), create (id must be identifier-like; type inferred from the class present), update (revalidates by loading), toggle active, toggle global, delete, export/import + sync (with valves optionally included), install-from-URL (GitHub blob/tree URLs normalized to raw).
- Pipelines-server management mirrors this remotely: list pipeline-capable connections, upload/add/delete pipeline files on the sidecar, get/update remote valve schemas and values.

### 5.4 Langflow integration (packaged pipe, ships in-repo)

- A first-party manifold Pipe lists published flows from a Langflow deployment and exposes each as a selectable model. Requirements pinned by tests: tolerate both Langflow listing shapes (bare array and paginated object) and **fail loudly** (protocol error) on any unrecognized shape rather than returning empty; flows must pass a **conformance check** (flow must route its own LLM calls back through SIM hosts; a classifier inspects the flow graph; non-conforming flows are refused with a stated reason); **recursion guard** (calls arriving from SIM's own service account are refused to break the SIM→Langflow→SIM cycle); credentials scrubbed from URLs in logs; declares itself external for redaction. Valves: base URL, API key, SIM service-account email, etc.

---

## 6. MCP support today

- MCP servers are configured as tool-server connections of type `mcp` (same admin surface as OpenAPI connections): URL, auth (none / bearer / session / system-OAuth / **OAuth 2.1 with dynamic registration or static client**), custom headers, enable flag, per-connection access grants, function-name allow/deny filter.
- Transport: **streamable-HTTP only** (SDK client), with initialize timeout, custom CA / SSL-verify options, redirect-following HTTP client. Connections are **per-request**: a client connects during payload processing, lists tools, wraps each as a callable, and is kept in request metadata for the tool loop; disconnect is defensive about the SDK's task/cancel-scope constraints (must close in the same task; suppressed-cancellation semantics).
- Tool listing → name/description/JSON-schema specs, namespaced by server id; results normalize MCP content parts: text (JSON-parsed when possible), image/audio blobs (uploaded, become chat file attachments), embedded resources (text/blob/uri variants). isError raises with content as message.
- Resource listing/reading methods exist on the client (used elsewhere); OAuth-authenticated servers surface an "authenticated" state per user in the tool list so the UI can prompt for sign-in.
- Failures to connect emit a user-visible chat error event and skip the server (chat still proceeds).

---

## 7. Workshop (workspace) UX

- The Workshop area has five sections: **Models, Prompts, Tools, Functions, Skills** (knowledge lives in a separate area in this fork). Each has list + create + edit routes.
- **Models**: paginated, searchable, tag-filterable list with view options (created-by-me / shared-with-me); cards show profile image, description, active toggle, write-access-dependent actions (edit, share/access grants, export, clone, delete). Editor: base-model selector (any provider/pipe model), name/id, profile image, description, tags, system prompt + advanced params, capability checkboxes, builtin-tool category toggles, attachments (knowledge collections/files/notes, tools, filters, actions, skills), suggested prompts, visibility/access grants. Import/export JSON for bulk moves; admin "sync" for replace-all.
- **Prompts**: reusable slash-command prompts (title, command, content with template variables), ACL-shared, paginated list + editor.
- **Tools**: in-browser Python editor (code pane with the toolkit class skeleton), name/id/description, access grants; valve and user-valve editors auto-generated from schemas; content edits gated by an additional permission (code executes server-side); import-from-URL for super-admins; export.
- **Functions**: admin-only section (list, create with code editor, edit); per-function toggles for active and global; valve editors; sync/export.
- **Skills**: markdown instruction documents (id, name, description, content) with active toggle and ACL sharing; usable via model attachment, per-chat selection, or inline `$mention`; list + create + edit pages.
- Cross-cutting list requirements: page size 30, server-side search, write-access flag per row so the UI can grey out actions, events published on every mutation (audit).

---

## 8. Image generation

- A dedicated image API supports **five engines**, selected independently for **generation** and **editing**: OpenAI-compatible images API (base URL, key, api-version, extra params), Gemini (base URL, key, endpoint method), ComfyUI (base URL, key, workflow JSON + a node-mapping list that binds prompt/size/seed/etc. onto workflow node ids), Automatic1111 (base URL, auth, extra params), and Minimax (generation only). Per-engine config includes model selection (A1111 queries the live default model), image size, steps.
- Feature gates: separate enable flags for generation and editing; a prompt-enhancement flag (task model rewrites the user prompt into an image prompt); per-user feature permission; model capability; builtin-tool category toggle. In legacy FC mode the chat pipeline force-runs generation/editing as a pre-step; in native mode the model calls generate/edit tools.
- Chat integration requirements: last user message = prompt; up to two most-recent image sets from the conversation feed the edit path; results are saved as files, attached to the message via file events, and a system-context note tells the model an image was created/failed (with the error message); silent no-op when the feature is off (a chat must never error because the engine is absent).
- **Optionality contract (2026-08-02 spec, approved)**: the deployment can veto image generation entirely via a deployment-level availability flag — both enable flags then resolve false regardless of DB state, admin writes to image config are refused with a stated reason, **no DB row is ever written by the veto**, and the compose stack gates the ComfyUI service behind a profile so VRAM/disk are truly freed. Config raw-dump endpoints report stored values (audit truth), while every feature gate reads the vetoed value. Switching either way preserves DB config and re-downloads nothing. SIMQX must reproduce: capability-veto at config resolution (one choke point covering frontend advertisement, builtin tools, automations, chat inline path) + refuse-at-router.
- OCR is **not** exposed as a chat tool — the OvisOCR2 work (registry-driven engine dispatch) lives in the retrieval/file-ingestion loader path, out of P3 scope; note only that engine dispatch there is registry-driven (content-type → engine), a pattern worth reusing for image engines.

---

## 9. Rebuild recommendations for SIMQX

1. **One canonical internal completion shape** (OpenAI-chat-like) with adapters at the edges paid off everywhere in SIM; keep it, but define it as a versioned internal DTO, and make the **output-item list** (message/reasoning/tool-call/tool-result/code-exec items with ids/status/timings) the single durable turn representation from day one — SIM retrofitted this and the stream handler's complexity shows it.
2. **Connections as first-class records** (not parallel arrays + index-keyed config): id, family, base URL, credential ref, auth strategy, headers, namespace prefix, tags, model allow-list, external/local flag, API flavor. SIM's index/URL legacy dual-keying is a bug farm.
3. Keep the **single dispatch choke point** with the redaction contract (fail-closed, direct-route refusal, streaming restore) — it is a P0 invariant; design the Responses-API/stateful path so it also passes through restoration instead of being banned.
4. **Hooks (out-of-process)** must cover the full capability matrix: pipe (model provider incl. manifold sub-models + declared destination for redaction), inlet / stream / outlet filters (with priority, global vs model scope, user-toggle, file-claim), actions (message buttons, multi-action), event subscribers; context injection (user, chat ids, emitter/caller equivalents, resolved tools, OAuth token); typed admin config + per-user config with schema-driven forms, dynamic select options, encrypted-at-rest values. Replace pip-at-load with declared, pre-built hook environments.
5. **Tool registry**: unify workspace toolkits, OpenAPI servers, MCP, terminals, builtins under one spec+callable+source-type interface with per-source ACL, name-collision prefixing, and the two FC modes (native loop with iteration cap + restore-and-reapply RAG; prompt-based fallback). Keep caller-supplied tools as a full bypass.
6. **MCP**: keep per-request streamable-HTTP sessions with OAuth 2.1 support, but plan pooled/long-lived sessions per (server,user) — SIM reconnects every message; also honor list-changed notifications instead of relist-per-request.
7. **Builtin-tool gating** as a four-way AND (global config × model capability × user permission × per-model category toggle) is a good, auditable pattern — encode it declaratively per tool category rather than hand-written conditionals.
8. **Task-model** concept (local/external split + fallback to chat model, JSON-extracting lenient parsers, per-request task toggles) should carry over intact; make task outputs schema-validated instead of brace-scraping.
9. Image generation: engine-registry dispatch (generation and edit engines chosen independently), deployment capability veto at config resolution, never-write-on-veto, silent chat no-op when absent.
10. Preserve behavioral oddities users depend on: prefix-namespaced model ids, per-connection manual model lists, reasoning-tag dialect detection with per-model override, delta batching config, continue/regenerate-with-guidance, skill mentions, folder inheritance, direct (client-executed) connections and client-side tools over the socket.
