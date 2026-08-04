# SIMQX P3 — Inference & Extensions (Design Spec)

**Status:** draft for approval
**Date:** 2026-08-04
**Sub-project:** P3 of the SIMQX programme. Foundation: [2026-07-30-simqx-foundation-design.md](2026-07-30-simqx-foundation-design.md) (P0).
**Depends on:** P1 (identity, grants, config registry, audit), P2 (redaction service, events, tasks, realtime). **Blocks:** P4 (conversation consumes the dispatcher), P5 (RAG hooks into pre-dispatch), P7 (domain tools).

---

## Goal

The model layer and every extensibility surface: provider connections and the
aggregated model registry, the single completion dispatch choke point with its
interception pipeline, the unified tool registry with the native tool-calling
loop, the MCP registry (tools/resources/prompts/MCP Apps), the **SIMQX Hooks**
contract that replaces SIM's in-process plugin system, image generation, and
the sysadmin-only Workshop. After P3, "add a model", "add a tool", "customise
a client's pipeline" are configuration acts, never code deployed into the
process.

## Clean-room note (binding)

SIM's provider routers, middleware, plugin loader, tools/functions/pipelines
routers and images router are Open WebUI-derived → authored fresh from the P3
requirements report. The Langflow pipe and OCR registry are SIM-authored and
their _patterns_ carry forward. The `exec()` plugin mechanism is prohibited
outright (P0 §7.3, §10); its **capability surface** is the requirement.

## Locked decisions

| #   | Decision            | Choice                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | Rationale                                                                                                         |
| --- | ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| D1  | Provider families   | **One OpenAI-compatible adapter** covering OpenAI, Anthropic, Gemini, Azure, SGLang, vLLM, llama.cpp, LM Studio-style hosts. No Ollama-native subsystem                                                                                                                                                                                                                                                                                                                                    | P0 §4.5, §8 "Replaced"                                                                                            |
| D2  | Connections         | First-class **connection records** (id, base URL, credential ref, auth strategy [bearer/none/session/user-SSO/Entra], custom headers with request-time interpolation, namespace prefix, tags, manual model allow-list, **external/local flag**, API flavor, enable flag) — never parallel arrays                                                                                                                                                                                           | SIM's index/URL dual-keying is a bug farm; external/local is load-bearing for redaction                           |
| D3  | Choke point         | **All completion traffic flows through one internal dispatcher**: registry resolve → ACL → outbound redaction (P2) → route → inbound restore (stream-aware). Raw provider routes refuse policy-covered destinations not marked by the dispatcher; the mark is set before redaction runs                                                                                                                                                                                                    | P0/P2 invariant; carries SIM's contract verbatim                                                                  |
| D4  | Turn representation | **Output items** (message / reasoning / tool-call / tool-result / code-exec, each with id, status, timings) are the single durable assistant-turn shape from day one; providers' deltas are normalized into it                                                                                                                                                                                                                                                                             | SIM retrofitted this; P4 stores it                                                                                |
| D5  | Extensibility tiers | Per P0 §7: Tier 1 declarative config; Tier 2 **MCP** (tools, resources, prompts, **MCP Apps** replacing Actions); Tier 3 **SIMQX Hooks** for interception. User-authored in-process Python (workspace toolkits, functions) **does not exist** in SIMQX                                                                                                                                                                                                                                     | No `exec()` at any privilege level                                                                                |
| D6  | Hooks contract      | Typed, versioned HTTP contract with four points: `request.inlet`, `response.stream`, `response.outlet`, `model.pipe`. Sysadmin-registered; declared execution order; per-hook timeout + per-hook fail-open/fail-closed; every invocation audited; hook config = JSON-schema declared by the hook, rendered by the UI, secrets encrypted at rest; per-user config variant supported. A pipe hook **declares its destination external/local; undeclared = external** (fail-closed redaction) | P0 §7.3; preserves Pipe/Filter capability incl. valves, priority, global-vs-model scope, user toggles, file-claim |
| D7  | Tool registry       | One interface (spec + callable + source type + ACL) over: MCP servers, OpenAPI tool servers, first-party builtin tools, client-side ("direct") tools over the socket, and P7 domain tools. Name collisions resolved by prefixing. Caller-supplied tools bypass resolution entirely                                                                                                                                                                                                         | Report §4; SIM parity minus exec-based toolkits                                                                   |
| D8  | Tool-calling        | **Native function-calling loop** (delta-merged calls, concatenated-JSON split workaround, lenient arg parsing, iteration cap, restore-and-reapply RAG between iterations) + **prompt-based fallback** for models without FC, via the task model                                                                                                                                                                                                                                            | Both modes proven necessary                                                                                       |
| D9  | Builtin gating      | Every builtin tool category gates on a declarative **four-way AND**: global config × model capability × user permission × per-model category toggle                                                                                                                                                                                                                                                                                                                                        | Auditable; report §9.7                                                                                            |
| D10 | MCP                 | Streamable-HTTP + stdio; OAuth 2.1 (dynamic + static registration); **pooled sessions per (server, user)** honoring list-changed notifications; content normalization (text/JSON, images/audio/resources → files); per-server grants and name filters; failures degrade per-server with a user-visible event                                                                                                                                                                               | P0 §7.2; fixes SIM's reconnect-per-message                                                                        |
| D11 | Task model          | Two config slots (local-chat vs external-chat) with fallback to the chat model; task calls marked by type, ACL-bypassed **only** when server-substituted, always through the choke point; task outputs schema-validated                                                                                                                                                                                                                                                                    | Carries SIM's rule; fixes brace-scraping                                                                          |
| D12 | Model registry      | Aggregated list = connection models + pipe-hook models, overlaid with DB model records (override-of-base or preset-with-base); global metadata defaults; capabilities map; params applied server-side at dispatch with template variables; params stripped for read-only callers; grant-based ACL with base-model chain checks; recordless models visible to sysadmin only                                                                                                                 | Report §2                                                                                                         |
| D13 | Image generation    | Engine-registry dispatch, generation and edit engines selected independently (OpenAI-images / Gemini / ComfyUI with node mapping / A1111 / Minimax); deployment **capability veto at config resolution** — vetoed reads resolve false, writes refuse with reason, no DB row ever written by the veto, raw export reports stored truth; chat integration is silent-no-op when absent                                                                                                        | SIM's approved 2026-08-02 optionality contract                                                                    |
| D14 | Skills              | Markdown instruction documents (grant-shared, active flag) usable via model attachment, per-chat selection, or inline mention; mentioned skills inject full content, the rest surface as a manifest + view-skill tool                                                                                                                                                                                                                                                                      | SIM-authored feature, carried                                                                                     |
| D15 | Workshop            | Single **sysadmin-only** surface managing connections, model records, hooks, MCP/OpenAPI servers, skills, image engines; every mutation audited; import/export per section                                                                                                                                                                                                                                                                                                                 | P0 §8 governing rule (SIM's user-workspace sharing model is deliberately dropped)                                 |

## Components

### `platform/inference`

- Connection service: CRUD (sysadmin), verify-before-save probes, model-list
  fetch with short timeout + per-user-key cache, Redis-backed registry for
  multi-worker, explicit refresh.
- Adapter: canonical internal completion DTO (versioned msgspec struct);
  provider quirks isolated in one module each — Anthropic native listing +
  tool-call-id sanitization, Azure both URL shapes + param allowlist + Entra,
  reasoning-model param rewrites, Responses-API conversion (both directions,
  optional stateful mode) **designed to pass through redaction restore rather
  than being banned**, OpenRouter headers, llama.cpp loaded-state + timings,
  multimodal tool-result fix-up, OpenAI list hygiene.
- Error contract: upstream non-2xx relayed with upstream status/body, logged,
  published as a provider-failure event with key redacted to a 4-char suffix.

### `platform/dispatch`

- Pre-dispatch pipeline (ordered, each step a named stage): model params →
  DB message-chain reload (structured items preserved; continue / guided-
  regeneration support) → context compaction → output-items-to-messages
  conversion with provider-aware reasoning replay → system-prompt variables →
  folder context → model knowledge → **hook inlets** → feature flags
  (re-validated server-side) → skills → tool resolution → RAG (P5) → hygiene
  (empty-block strip, system-message merge).
- Stream handler: delta batching (configurable, per-model override),
  reasoning capture (explicit fields, provider structures, tag dialects with
  per-model override), code-interpreter blocks (execute → re-prompt), usage
  normalization + cumulative merge, inline base64 → file upload, mid-stream
  error normalization, cancellation persisting partials, **hook stream**
  transforms, completion side effects (title refetch, push/webhook when
  inactive, **hook outlets**, background generated tasks).
- Direct client-side connections: browser-owned providers execute completions
  client-side over the socket caller; server never sees the credential.

### `platform/hooks`

- Contract (versioned, published as an OpenAPI + JSON-schema document):
  - `POST inlet` — payload + context (user snapshot, chat/message ids, task
    type) → mutated payload.
  - `POST stream` — event batch in, event batch out (called per flush window).
  - `POST outlet` — final message list → mutated list; changes persisted with
    originals kept alongside.
  - `POST pipe` — full completion ownership; may stream (SSE) back; manifold
    listing endpoint exposes sub-models; declared destination drives
    redaction.
  - `GET manifest` — identity, version, points implemented, config schema,
    per-user config schema, priority default, scope default, toggle/file-claim
    flags.
- Registry: sysadmin CRUD, health probe, declared order (priority),
  global-vs-model scope, per-chat user toggles, per-hook timeout, per-hook
  fail-open/fail-closed, secrets encrypted; **every invocation writes an
  audit event** (hook id, point, duration, outcome — no payload content).
- Reference hook SDK (thin, language-agnostic contract; Python reference
  implementation shipped as a separate package) + a compose profile running
  hooks as sidecars.

### `platform/tools`

- Registry, spec conversion (JSON-schema tools), execution router, result
  normalization (strings for the LLM; data-URIs → display files; vision
  re-attachment; citation extraction from retrieval-ish tools), file-handler
  claim suppressing RAG.
- OpenAPI tool servers: spec ingestion (operationId → tool, $ref cycle guard,
  parameter precedence), auth strategies incl. OAuth 2.1, header forwarding,
  binary → data URI, embed rendering, per-connection grants + name filters,
  spec cache with refresh-on-config-change.
- Builtins (first-party, in-repo, safe): time, knowledge query (P5), chat
  search, memories, web search + fetch, image generate/edit, code interpreter
  (pyodide client-side), notes, channels, skills viewer, planner, automations,
  calendar (P7 registers its own). Each category declared with its four gates.

### `platform/images`

- Engine registry keyed (purpose: generate|edit) → engine adapter; config per
  D13; prompt-enhancement via task model; results as files + system-context
  note; capability veto resolved at the single config-resolution choke point.

## Workshop UX (sysadmin)

Sections: Connections, Models, Hooks, Tool Servers (MCP + OpenAPI), Skills,
Image Engines. List pages: server-side search, page 30, per-row state
(active, health). Editors: model editor (base selector, metadata, params,
capabilities, builtin categories, knowledge/tool/hook/skill attachments,
suggested prompts, grants), hook editor (manifest-driven config form, order,
scope, failure policy), MCP editor (transport, auth incl. OAuth sign-in
state, filters). Every mutation → audit event. Import/export JSON per
section; model import verifies knowledge-ref readability.

## Behaviors worth preserving verbatim (users depend on them)

Prefix-namespaced model ids; per-connection manual model lists (never
probed); reasoning-tag dialect detection with per-model override; delta
batching config; continue-generation and guided regeneration; skill inline
mentions (markup stripped, empty-prompt fallback); folder inheritance;
model-attached knowledge; silent no-op image generation when absent;
recordless models hidden from non-sysadmins.

## Non-functional acceptance

- No `exec`/`eval` anywhere (P1 CI gate); no pip-install-at-runtime — hook
  environments are pre-built artifacts.
- The dispatcher is the only module that talks to provider adapters; a
  lint rule enforces the import boundary.
- Hook calls are bounded: timeout × declared order; a fail-open hook's
  failure never blocks a completion, a fail-closed hook's failure always
  does; both paths audited.
- All P0 §10 rules (async-only HTTP via httpx, modules ≲500 lines, licence
  tiers — MCP SDK MIT, no Tier C).

## Verification

1. Choke-point suite (from P2, extended): a request to a raw provider route
   for an external destination without the dispatcher mark → 403; redaction
   failure blocks; stream restore passes the split-placeholder corpus through
   the full dispatcher path including Responses-API mode.
2. Hook conformance suite against the reference hook: all four points, order,
   timeout, fail-open vs fail-closed, per-user config, pipe manifold, audit
   rows present, undeclared-destination pipe treated as external.
3. Tool loop: multi-iteration native FC with iteration cap, concatenated-JSON
   split, lenient args, RAG restore-and-reapply (template never stacks);
   prompt-mode fallback round-trip on a no-FC model.
4. MCP: pooled session survives multiple turns; list-changed refreshes; OAuth
   2.1 dynamic registration against a reference server; per-server failure
   degrades with a user-visible event while the chat proceeds.
5. Registry: preset chain ACL (a shared preset cannot reach an unreadable
   base), recordless-model visibility, params stripped for read-only callers.
6. Image veto: veto on → gates read false, admin write 409s, no DB row
   written, export shows stored truth; veto off → config resumes untouched.
7. A subadmin (any sections) receives 403 on every Workshop endpoint (P0 §13
   check 5).

## Risks

| Risk                                                      | Mitigation                                                                                                                                                 |
| --------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Hooks contract too narrow for a real client customisation | Contract derived from SIM's complete observed Filter/Pipe capability matrix (report §5); versioned so points can be added additively                       |
| Out-of-process hooks add latency per interception point   | Hooks are opt-in per deployment; timeout budgets explicit; stream hook called per flush window, not per delta                                              |
| MCP Apps ecosystem is young (Final 2026-01-26)            | Actions capability is additive UI; core chat never depends on it; OpenAPI tool servers remain the fallback                                                 |
| Dropping Ollama-native breaks a SIM habit                 | Ollama serves an OpenAI-compatible API; a connection record with `local` flag covers it; model management (pull/delete) is deployment tooling, not product |
