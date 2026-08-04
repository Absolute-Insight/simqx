# P6 — Frontend Shell: Behavioral Requirements (SIM → SIMQX clean-room rebuild)

Requirements and behavior only. No source code reproduced. Derived from SIM `src/` (SvelteKit + Svelte 5 + Tailwind 4 + TS) and `docs/superpowers/specs/` design docs.

## 1. Route map

All app routes live under an authenticated app-shell layout group; auth/share/error routes sit outside it.

### Top-level (outside app shell)

- `/auth` — sign-in/sign-up page. Modes: password sign-in, sign-up (optional password-confirmation feature flag), LDAP username/password (when enabled, LDAP becomes the default mode), OAuth providers (config-driven list), trusted-header auth, onboarding first-admin flow. Supports OAuth auto-redirect when exactly one provider is configured and no LDAP/trusted-header/error/`?form=` override.
- `/s/[id]` — public shared-chat viewer (read-only render of a shared conversation).
- `/evaluate/[token]` — public, tokenized client-facing staff-evaluation form (states: loading/valid/submitted/expired/invalid/done; renders staff name/avatar, note, criteria list; submits ratings without auth). Per 2026-07-24 client-staff-performance-evaluations spec.
- `/watch?v=<id>` — YouTube-style redirect shim: forwards to `/?youtube=<id>` so a video can be dropped straight into a new chat for transcript ingestion.
- `/error` and a root error page — backend-down / version-mismatch surface.

### App shell routes (authenticated)

- `/` — chat landing (new session); `/c/[id]` — existing chat session.
- `/home` — optional dashboard-style landing (feature-flagged landing alternative).
- **Desktop** (`/desktop`) — document/notes workspace: `/desktop/docs` (+ `[id]`, `/new`) rich-text collaborative docs; `/desktop/write` (+ `[id]`, `/new`) authoring; `/desktop/read`; `/desktop/files`; `/desktop/plans` (calendar/automation planning); `/desktop/analyze` (AI document analysis per 2026-07-18-desktop-analyze spec). Index redirects to first accessible sub-tab.
- **Comms** (`/comms`) — communications hub, index redirects to `/comms/meetings`. Sub-sections: `/comms/meetings` (+ `[id]`) meeting lifecycle (record, live LiveKit calls, transcripts, invitations); `/comms/messages` (+ `[id]`) and `/comms/[id]` channel conversations; `/comms/channel`, `/comms/group`, `/comms/direct` — per-type channel list pages (channel = admin/permission-curated, group = public/private user-creatable, direct = DM); `/comms/emails`. Per 2026-07-18-comms-restructure spec: each tab is a real route (not a client-side filter), "New" pre-selects the tab's channel type, detail pages highlight the tab matching the open channel's type.
- **Datahub** (`/datahub`) — user-facing data hub: `/datahub/files` (relational-DB-only files, no permission gate), `/datahub/knowledge` (+ `[id]`, `/create`; gated on workspace-knowledge permission, gate scoped to the knowledge subtree only), `/datahub/performance` (sales performance). Per 2026-07-18-datahub-restructure spec.
- **Insight** (`/insight`) — analytics section: `/insight/dashboard`, `/insight/analysis`, `/insight/explorer` (sales-performance dashboards, AI reports, data explorer per the 2026-07-19..22 sales-performance specs).
- **Field** (`/field`) — field-sales rep capture surface: visit capture, quotation builder, document capture, pending-offline-sync banner. Route guarded by a "linked sales rep" lookup that distinguishes _unresolved_ from _not linked_ so the tab neither flashes in/out nor bounces a real rep mid-load.
- **Office** (`/office`) — legacy section being dissolved: `/office/meeting` (+ `[id]`), `/office/calendar` (redirects to `/desktop/plans`), `/office/automation`. Older "Desk→Office" rename per 2026-07-18-office-subnav spec; meetings since migrated to Comms.
- **Infohub/Knowledge legacy chain** — `/infohub/*` → `/knowledge/*` → `/admin/knowledge/*` as thin redirect stubs preserving query strings (renames must never break old bookmarks).
- **Playground** (`/playground`) — raw model playground: `/playground/completions`, `/playground/images` (admin/dev surface).
- **Workshop** (`/workshop`) — builder studio (super-admin/workspace-permission gated): models (create/edit), prompts (list/create/`[id]`), tools (create/edit), skills (create/edit), functions (create).
- **Admin** (`/admin`) — see §4.

Requirement: every section index route redirects to its first _accessible_ sub-tab; renamed routes leave redirect stubs; query params survive redirects.

## 2. App shell & navigation

### Navigation model (three tiers)

1. **Main nav tabs** (uppercase, top bar / `AppSectionTabs`): SESSION (`/`), DESKTOP, COMMS, INSIGHT, FIELD — each with a visibility predicate combining feature flags + per-user permissions + role (FIELD additionally requires a resolved rep link). On mobile the tab row collapses into a native-select `MobileNavMenu`. Active-tab matching: exact path or path-prefix with `/` treated specially.
2. **Section sub-nav bars** (per-section `*SectionTabs` components sharing one `tabClass`/`isActive` helper): Desktop → Docs/Files/Plans; Comms → Meetings/Messages/Emails; Insight → Dashboard/Analysis/Explorer; Field; System → Settings/Workshop/Functions. Sticky "ent-bar" styling, accent-colored active underline aligned under the active main tab (an `alignUnderTab` action), horizontal scroll with hidden scrollbar on narrow screens. Sub-tab visibility mirrors feature/permission gates; being a member of something you can't create must still show the tab (creation gates only affect "New" buttons).
3. **Sidebar** (chat-centric, ~1,260 lines): new-chat affordance with hotkey hint, search trigger, folders (nested, owned + shared, drag-to-organize, per-folder model pinning — selecting a folder can preset its model list), pinned chats, pinned notes, paginated/lazy chat list with per-item menus (rename/pin/archive/share/delete/move-to-folder, tag display), channel list absent by design (channels live in Comms), user menu (Archived chats, Settings, Workshop, Administration, Sign out — role-gated), chat import (permission-gated). Sidebar is resizable (persisted width, default 260px), collapsible, overlay-style on mobile; toggle keyboard shortcut.

**Persistent sidebar dock** (SIM-specific hard requirement): a single live meeting-call view instance is mounted in the sidebar _outside_ its collapse conditional, so a LiveKit call survives navigation and sidebar collapse. Invariants: at most one live call view per browser tab (a store records the active call; every "join" affordance refuses a second); a dropped-but-not-ended call flips the meeting card to "Rejoin"; only the dock's Stop ends the call/recording. A Simate voice-assistant panel shares this dock slot and yields to a live call.

### Command palette / search

- Global search modal (`mod+K`): full-text search across chats, and notes when the notes feature + permission allow; debounced; supports AI generation affordance in the input.

### Keyboard shortcuts

Central registry mapping shortcut → name, keys, category, optional linked setting; rendered in a Shortcuts help modal (`showShortcuts` overlay). Required set: new chat (mod+shift+O), new temporary chat, delete chat, open model selector (mod+shift+M), toggle dictation, global search (mod+K), open settings, show shortcuts, toggle sidebar, close modal, focus input, accept autocomplete, prompt-history navigation, attach file, add prompt, talk-to-model (voice), generate message pair, regenerate response, copy last code block, copy last response, stop generating, toggle mute (call). "mod" abstracts Ctrl/Cmd.

### Overlays owned by the shell

Settings modal, Search modal, Shortcuts modal, Archived-chats modal, Changelog, Update-info toast, meeting-invite toast (Accept/Decline actions synced across all surfaces via a broadcast store), banners (admin-configured, dismissible), "pending user" overlay (configurable title/content for not-yet-approved accounts).

## 3. Chat UI capability inventory

### Message rendering

- Markdown pipeline (marked-based, token-level Svelte renderers): inline tokens, block tokens, GitHub-style alert callouts, colon-fence blocks, consecutive-`<details>` grouping, raw-HTML token handling, source/citation tokens inline.
- LaTeX via KaTeX (inline + block). Mermaid diagrams rendered from fenced blocks (with pan/zoom via an SVG pan-zoom container). Code blocks (~680-line component): syntax highlighting, copy, collapse (user setting), **Run** for Python via an in-browser Pyodide worker (persistent worker so the virtual FS survives across runs; optional file persistence feature flag), code-execution results/modal, save/edit.
- **Artifacts**: auto-detection of renderable HTML/JS/CSS output (user-toggleable "detect artifacts"), side-panel preview pane with sandboxed iframe; iframe sandbox permissions (allow-forms, allow-same-origin) are user settings; admin-configurable iframe CSP. Also an artifact/code side view, an Overview (conversation-graph) panel, and an embeds panel — all mutually exclusive right-side panels under a Controls drawer.
- Structured-output renderer for JSON-schema model replies. Status/progress history (tool + retrieval status lines with expand/collapse, "show tool status" setting), task list rendering, web-search results block, error block, skeleton placeholder while streaming.
- **Citations**: inline numbered source markers rendered from retrieval results; citation list under the message; modal showing chunk text, source metadata, relevance.
- **Follow-ups**: model-generated follow-up suggestions rendered as tappable chips under the last response (auto-follow-ups user setting).
- Multi-model responses render side-by-side in a multi-response container with per-column model identity and a merge/continue mechanism.

### Message actions

- Assistant message: copy (plain or formatted per setting), edit (raw output edit view), regenerate — plain and **regenerate-with-a-different-model** menu, continue response, branch navigation (sibling pager when a message was edited/regenerated; optional scroll-on-branch-change), rate good/bad with a comment/reason form (feeds evaluations/leaderboard), TTS read-aloud (per-message play/stop, browser or server engine), info (token/latency stats), delete, save-as-note.
- User message: edit-and-resubmit (creates a branch), copy, delete; optional markdown rendering in user bubbles (setting).
- Generate-message-pair (insert a user+assistant pair manually) and stop-generation controls.

### Input (~2,240-line god component)

- Rich-text input (toggleable to plain textarea), prompt autocomplete (AI-generated ghost text, accept-with-Tab, feature-flagged), prompt history navigation, Enter vs Ctrl+Enter send (setting), RTL/LTR/auto direction.
- Attachments: file picker, drag-and-drop onto the whole chat (drop overlay; also accepts sidebar chat/folder drags for merge), clipboard paste of images/files, screen capture, webpage/YouTube attach modal, Google Drive & OneDrive pickers (feature-flagged), image compression (setting, with size cap; separate toggle for channels), large-pasted-text-becomes-file (setting), knowledge-base attach, queued messages while a response streams (per-chat request queues rendered as a pending list).
- **Slash-command menus in the input**: `/` prompts (workspace prompt templates, with an input-variables modal for placeholder filling), `#` knowledge/files (attach a KB or file inline; also web URL/YouTube), `@` models (switch/add responder model mid-thread), `:` emoji shortcodes, plus skills picker. Command suggestion list with keyboard navigation.
- Feature toggles per message: web search (with optional admin-configured confirmation dialog on first enable), image generation, code interpreter — model defaults can pre-enable each; mutually exclusive with an attached terminal (selecting a terminal disables code-interpreter).
- Integrations menu (external tool servers, terminals), tools toggle per available tool, voice: dictation (STT into input) and **Call overlay** — full-screen hands-free voice conversation mode (VAD, wake on mic, emoji visualizer setting, interruption setting, haptic feedback on mobile).
- Model selector: multi-select — an ordered list of selected models with add/remove (+ button adds a second slot), per-slot searchable dropdown with pinned models (user setting), model info tooltips, set-as-default; selection persists per session (sessionStorage) and to user settings; `@model` mention temporarily overrides the selection for one exchange.

### Chat orchestration behaviors

- New-chat placeholder screen: greeting, configurable prompt suggestions, model description/capability chips.
- Streaming over the socket with delta splitting (optional split-large-deltas setting); auto-scroll with user-scroll override; title auto-generation (configurable model + prompt), tab-title mirrors chat title (setting), auto-tagging (setting); temporary chat mode (not persisted; distinct visual state; own shortcut); folder-scoped model presets; shared-chat publishing (share modal → `/s/[id]`, optional community share feature flag); archive/import/export; chat controls drawer with per-chat system prompt + sampling parameters (valves); PDF/text export of a conversation (stylized-PDF setting).
- Sends are queued per chat if the model is still responding; a background "active chats" poll/socket keeps multi-tab state consistent; only the most recent tab plays notification sounds (last-active-tab election across tabs).

## 4. Workspace & admin surfaces

### Admin section (`/admin`, role=admin; per-section grants)

Per the 2026-07-24 admin-navigation-restructure spec, two cleanly separated tiers:

- **Administration** (admin role + per-section permission grants, grantable to non-super admins): Users (list + groups tabs; user preview modal), Permissions (default user permissions + group grants per 2026-08-03 group-grant spec), Analytics (tabbed; feature-flagged), Evaluations (tabbed: model leaderboard + user feedback; plus client staff evaluations), Privacy (POPIA redaction config — first-class tab, moved out of settings), Datahub (relational DB connections, sales data import, automatic data collection, rep links), Knowledge (external knowledge sources; admin knowledge CRUD at `/admin/knowledge` + `[id]` + `/create`).
- **System** (super-admin only; own sub-nav): Settings | Workshop | Functions.
- **Admin Settings tabs** (super-admin): General, Authentication, Connections (Ollama/OpenAI-compatible endpoints), Models, Parameters, Integrations (external tool servers + terminals), Documents (RAG/extraction, OCR engine), Web (search providers), Code Execution, Interface, Audio (STT/TTS engines incl. server-side Kokoro; speaker memory), Images, Pipelines, Database (export/danger zone). Additional SIM-specific admin components exist for ERPNext, external knowledge, relational databases, sales field/territory/client-location admin, sales sync/ingestion, org memory, profile lock, events.
- **Deployment-profile awareness**: config carries a policy object (profile online/localnet/airgap, locked config keys, endpoints-must-be-private, unavailable features). UI shows constraints _before_ an admin edits a locked field; backend still enforces with 409 (UI advisory only). This must be preserved in SIMQX.

### User settings modal (not a route; tabbed)

Tabs: General (language, theme, system prompt, advanced params), Interface (landing mode, chat bubble, widescreen, text scale, notifications+sound, auto-title/tags/follow-ups, artifact detection, code-block collapse, iframe sandbox flags, high-contrast mode, haptics, ...), Connections (direct connections, feature-flagged), Audio (STT/TTS voice, auto-playback, voiceprints), Data Controls (chat export/delete, sync stats, memories/personalization), Account (profile, avatar, password, API keys per flag), About (version/changelog). Integrations tab was deliberately removed (admin-only surface now). Footer deep-link to Admin Settings for admins. Settings persist server-side per user; a typed settings object with ~60 keys (see §5) defines the required surface.

### Workshop (`/workshop`, permission-gated per subsection)

Models (custom model builder over base models: system prompt, params, knowledge, tools, capabilities, avatar), Prompts (slash-command templates with variables), Tools & Skills & Functions (code-defined plugins with editors, valves config, import/export, enable/disable). CodeMirror-style editor with save-confirm modal.

### Other surfaces

- Channels UI (`channel/` components): message list with threads, reactions/emoji, file attachments, typing indicators, unread counts, per-type icons (DM/public/private), edit gear per channel (permission-gated), channel modal for create/edit (type select, access grants).
- Notes/Docs: rich-text editor (TipTap-class), AI-assisted writing, realtime collaborative editing with socket sync + access revocation mid-session (2026-08-03 note-realtime-revocation spec), pinned notes in sidebar with user-defined order.
- Meetings: recorder (mic/system audio), live transcription job progress, diarization, LiveKit call view (mute, participants, consent attestation for recording basis + notice acknowledgment carried into token requests), Simate voice agent joinable into meetings (wake-word, multi-participant), invitation toasts w/ starting-in countdown notifications.
- Evaluations: public tokenized form (see §1) + admin review.

## 5. State architecture & realtime (requirements level)

Single global store module (Svelte writables) — conceptual inventory SIMQX must cover:

- **Session/config**: app name/version/deployment id; backend config (feature flags ~25+, oauth providers, ui strings, deployment policy, notifications VAPID key, default locale/models/prompt-suggestions); session user (id, role, is_super_admin, permissions tree, profile fields); typed user settings blob.
- **Domain caches**: models (unified OpenAI/Ollama shape with metadata), chats + pagination state, pinned chats/notes, tags, folders + selected folder, channels + current channel, knowledge, tools, skills, functions, tool/terminal servers, banners.
- **Chat-session state**: current chat id/title, temporary-chat flag, per-chat request queues, scroll pagination flag, current page.
- **UI state**: theme, mobile flag (breakpoint 768px), sidebar visibility/width, modal/panel visibility flags (search, settings, shortcuts, archived, changelog, controls, overview, artifacts, embeds, call overlay, file nav + its path/dir), artifact code/contents, selected terminal.
- **Realtime/presence**: socket handle + connected flag, active user ids, active chat ids, usage pool, last-active-tab election, notification-sound playing.
- **Meetings/voice**: transcription-jobs map (by job id), meeting-events map, active-meeting-call (single-call-per-tab invariant), dropped-meeting-call (rejoin affordance), meeting-call dock descriptor (meetingId/isOwner/consent/title), Simate panel open flag + session, TTS worker, audio queue, Pyodide worker handle.
- **Desktop shell**: Electron detection (isApp/appInfo/appData), one-shot desktop events (Spotlight/drag-drop payloads set by the shell layout, consumed+cleared by chat), model-download pool.
- **Field**: rep-link tri-state (undefined = unresolved; distinct from linked:false).

### Socket integration requirements

Socket.IO client at `/ws/socket.io`; websocket-only or polling+websocket per config flag; auth via token on `user-join`; heartbeat emit; reconnect handling with toasts ("Connection lost. Reconnecting…" / "Reconnected") and a connected store consumed app-wide; visibility/resume hook forces immediate reconnect on mobile unlock instead of waiting for backoff. Event families handled in the root layout: chat stream events (delta/completion, channel-scoped emitters for tool/terminal I/O), chat-title/tags updates, notification events (browser Notification + sound, gated on permission + tab election), channel events (unread counts), transcription-events, meeting-events (invites with Accept/Decline actions, starting-in reminders), note collaboration events, usage/presence pools. Session-targeted events must check the socket id so only the intended tab acts.

## 6. Design system & theming

- **Component library** (`common/`, ~50 components): Modal, Drawer, ConfirmDialog, InputModal, Dropdown (+sub/options), Select/Selector/NativeSelect, Switch, Checkbox, Textarea, SensitiveInput (masked), Tags, Badge, Banner, Tooltip, Pagination, Spinner/Loader/Skeleton, Collapsible, Folder (tree node), FileItem (+modal), Image (+preview/lightbox), PDFViewer, CodeEditor (+modal), RichTextInput, EmojiPicker, DragGhost, Marquee, SlideShow, Overlay, SVGPanZoom/Panzoom, FullHeightIframe, HotkeyHint, ToolCallDisplay, Valves (dynamic form from plugin schema), Sidebar primitive. Toasts via svelte-sonner (success/warning/error + rich action toasts for invites). Icon set is a local folder of inline-SVG Svelte components (no icon font).
- **"ent-" design layer** (SIM's own restyle over Open WebUI): solid surfaces, 1px borders, tight radii (all radius rungs collapsed to 0.5rem), single accent color (#3b6fe5 at the 500 step, buttons at 600), no glass/gradients; utility classes for cards, sticky bars, pill tab groups, primary buttons; focus-visible outlines in accent (or ink when on an accent fill) meeting 3:1 contrast on both papers.
- **Tailwind 4**: CSS-first `@theme` token file defining gray scale (oklch neutral in light; blue-tinted dark palette, paper #0d1422 dark / #f4f8ff light), accent scale, radius scale, motion scale; `prose`/typography plugin for markdown bodies with heavy margin overrides (separate chat vs docs prose profiles); dark mode driven by `html.dark` class.
- **Theming**: themes = system / light / dark (legacy values oled-dark, her normalized away); inline head script applies theme class pre-hydration (no FOUC), syncs `meta[name=theme-color]` per theme, and tracks OS scheme changes when on system. Optional extra CSS themes shipped as static stylesheets (rosepine light/dark) — requirement: a static-theme extension point. Per-user background image and text-scale settings.

## 7. i18n, a11y, PWA/mobile

- **i18n**: i18next + browser language-detector + lazy per-locale JSON namespace loading (dynamic import per language); detection order querystring (`?lang=`) → localStorage → navigator, with an admin-set default locale overriding navigator; language change updates `<html lang>`; store-wrapped instance provided via Svelte context so `$i18n.t(...)` is reactive. **62 locales** shipped + a languages manifest; keys are English source strings with empty-string = pass-through fallback; a parse step (i18next-parser) must extract new UI strings and CI fails on an unparsed string. RTL requirement: chat direction setting LTR/RTL/auto.
- **A11y state**: partial but deliberate — `aria-current="page"` on nav tabs, aria-labels on icon buttons in newer components, keyboard-navigable menus/command lists, focus-visible outline system with documented contrast rationale, high-contrast mode user setting, haptic feedback option, reduced-motion consideration via a motion token scale. No systematic ARIA audit; SIMQX should treat WCAG AA as a target rather than parity.
- **PWA/mobile**: manifest served dynamically by the backend (name/theme from config; static manifest.json is an empty placeholder); installable PWA; a dedicated notification service worker for Web Push (VAPID key in config); no offline/asset-caching service worker (offline support is scoped to Field's pending-sync capture flow, which queues captures and shows a pending-sync banner). Mobile behavior: <768px flips a global mobile store — sidebar becomes an overlay and auto-closes on navigation, main nav collapses to a select, drag-drop still supported, background audio recording per 2026-07-29 mobile-background-recording spec, visibility-resume socket reconnect. Also runs inside an Electron desktop shell (Spotlight-style events, file drops, app-info handshake).

## 8. Rebuild recommendations (decompose the god-files)

- **Chat.svelte (3,446 lines) currently owns**: model selection persistence, feature-toggle resolution (model defaults × user settings × admin flags), history tree (branching, sibling navigation, merge of multi-model responses), streaming socket handlers, submit/queue/stop lifecycle, title/tag/follow-up generation calls, folder model presets, drag-drop, event handling from shell (desktop events, `?youtube=`), save/share/export. Rebuild as: a chat **session controller** (pure TS state machine over a message DAG: nodes, siblings, active path), a **transport layer** (SSE/socket streaming with delta assembly, per-chat send queue), a **capability resolver** (flags × permissions × model metadata → effective toggles), and thin view components. The message tree and queueing logic should be unit-tested TS, not component code.
- **MessageInput.svelte (2,238 lines) owns**: rich-text editing, command menus (/ # @ :), attachments (picker/paste/drop/capture/drive), voice, toggles, queue display. Rebuild as an **input core** (editor + submit contract) with plugin-style **command providers** (prompts/knowledge/models/emoji/skills share one suggestion-list UI), an **attachment pipeline** (source-agnostic: file → compress → upload → chip), and separate voice modules (dictation vs call overlay).
- **ResponseMessage.svelte (1,546) / Sidebar.svelte (1,262)**: split message chrome (actions bar, ratings, branch pager) from content rendering; sidebar should separate data loading (folders/chats pagination) from presentation, and mount the call dock/Simate panel via an explicit "persistent dock" slot in the shell layout rather than inside sidebar internals.
- Keep from SIM (proven requirements): three-tier nav with shared tab-class helper and per-tab visibility predicates; redirect-stub discipline on renames; deployment-policy advisory UI; tri-state async gates (undefined ≠ false) for permission-dependent tabs; single-call-per-tab invariant expressed as a store contract; pre-hydration theme script; i18n parse-or-fail CI gate.
- Simplify in SIMQX: collapse legacy route chains (office/infohub/knowledge stubs) to the final URLs from day one; one settings registry shared by user-settings modal and admin settings (id/title/icon/permission/keywords → component); replace the ~30 independent boolean visibility stores with a typed overlay/panel manager; type the settings blob and config schema end-to-end (SIM's is partially `unknown`).
