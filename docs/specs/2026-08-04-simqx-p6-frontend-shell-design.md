# SIMQX P6 — Frontend Shell (Design Spec)

**Status:** draft for approval
**Date:** 2026-08-04
**Sub-project:** P6 of the SIMQX programme. Foundation: [2026-07-30-simqx-foundation-design.md](2026-07-30-simqx-foundation-design.md) (P0).
**Depends on:** P1 (auth/session API), P2 (socket gateway), P3 (models/Workshop API), P4 (conversation API + event protocol). P0 §11 grants P5/P6 ordering freedom; P6 needs P4's event protocol frozen. **Blocks:** P7 domain UIs (they mount into this shell).

---

## Goal

A clean-room SvelteKit application: app shell with three-tier navigation,
design system, auth flows, the chat experience, user settings, the two-tier
admin area, and the sysadmin Workshop. P7 domain UIs (meetings, sales, field,
notes, calendar, insight) arrive later and mount into the section framework
this sub-project defines.

## Clean-room note (binding)

SIM's frontend is ~124k LOC of Open WebUI-derived Svelte plus SIM's own
restyle and sections. **No component, store, or utility file carries over.**
The framework choice is retained deliberately (P0 §9); everything is
re-authored against the P6 requirements report. SIM's design language (the
"ent-" layer: solid surfaces, single accent, tight radii) is a _design
direction_, re-expressed in new tokens — visual style is not copyrightable
code, but no CSS/token file is copied either.

## Locked decisions

| #   | Decision        | Choice                                                                                                                                                                                                                                                                                                                                                                                                                                                          | Rationale                                                                      |
| --- | --------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| D1  | Stack           | SvelteKit 2, Svelte 5 (runes), Tailwind 4 (CSS-first `@theme` tokens), TypeScript strict; Vite; vitest + Playwright                                                                                                                                                                                                                                                                                                                                             | P0 §9                                                                          |
| D2  | API client      | **Generated from the Litestar OpenAPI schema** (typed client, msgspec-shaped DTOs); no hand-written fetch wrappers per endpoint                                                                                                                                                                                                                                                                                                                                 | The backend schema is the contract; kills silent drift                         |
| D3  | Route map       | Final URLs from day one — no legacy redirect chains. Sections: Session (`/`, `/c/[id]`), Desktop, Comms, Datahub, Insight, Field (P7 fills the last four), Admin, Workshop, `/auth`, public `/s/[token]` share viewer, public evaluation form route (P7)                                                                                                                                                                                                        | Report §1 simplification; redirect-stub discipline applies to _future_ renames |
| D4  | Navigation      | Three tiers: main section tabs (visibility = feature flag × permission × role predicates, tri-state async gates where a lookup is needed), per-section sub-nav (one shared tab primitive), chat sidebar. Section index routes redirect to the first accessible sub-tab                                                                                                                                                                                          | Report §2                                                                      |
| D5  | Chat core       | **Pure-TS session controller** (state machine over the message DAG: nodes, siblings, active path, merge), a **transport layer** (P4 event protocol client, delta assembly, per-chat send queue, reconnect resume), a **capability resolver** (admin flags × user permissions × model metadata → effective feature toggles) — all unit-tested TS; view components stay thin                                                                                      | Decomposes SIM's 3,446-line god file by design                                 |
| D6  | Input           | Input core (editor + submit contract) with plugin-style **command providers** (`/` prompts, `#` knowledge, `@` models, `:` emoji, skills) sharing one suggestion UI; source-agnostic **attachment pipeline** (pick/paste/drop/capture → validate → compress → upload → chip); voice modules (dictation, call overlay) separate                                                                                                                                  | Decomposes the 2,238-line input                                                |
| D7  | State           | Typed stores: session/config, domain caches, chat-session state, UI state via a **typed overlay/panel manager** (replaces ~30 boolean stores), realtime/presence, persistent-dock descriptor. Settings blob and backend config typed end-to-end                                                                                                                                                                                                                 | Report §5/§8                                                                   |
| D8  | Persistent dock | The shell layout owns an explicit **dock slot** (outside sidebar collapse) hosting at most one live call/voice panel per tab; a store contract enforces single-call-per-tab, "Rejoin" on dropped calls, only dock Stop ends a call                                                                                                                                                                                                                              | SIM's hard-won invariant, carried                                              |
| D9  | Design system   | Component library (~40 primitives: modal, drawer, dropdown, select, switch, tags, tooltip, pagination, skeleton, collapsible, tree, file item, image lightbox, code editor, rich text, emoji picker, pan-zoom, sensitive input, dynamic schema form, toasts, inline-SVG icon set); tokens: neutral gray scale, one accent, 0.5rem radii, motion scale, light/dark via pre-hydration class script (no FOUC), high-contrast setting, static-theme extension point | Report §6, re-expressed                                                        |
| D10 | Realtime        | Socket client with heartbeat, reconnect toasts + connected store, visibility-resume immediate reconnect, last-active-tab election (only one tab plays sounds), session-targeted event checks                                                                                                                                                                                                                                                                    | Report §5                                                                      |
| D11 | Admin           | Two tiers mirroring P1: **Administration** (subadmin sections: Users, Audit at P6; P7 adds Analytics/Evaluations/Privacy/Datahub/Knowledge) and **System** (sysadmin: Settings, Workshop). One **settings registry** (id, title, icon, permission, keywords → component) drives both admin settings and the user settings modal; deployment-policy advisory UI (locked fields shown disabled with reasons; backend 409 remains authoritative)                   | Report §4/§8                                                                   |
| D12 | i18n            | i18next-style lazy per-locale loading, English-source keys, parse-or-fail CI gate, `?lang=` → localStorage → navigator → admin default detection, `<html lang>` sync, RTL setting. Ship en + af + zu initially; the 62-locale roster is a translation task, not a code task                                                                                                                                                                                     | Report §7                                                                      |
| D13 | A11y            | **WCAG 2.1 AA as a target**, not SIM parity: focus-visible system with 3:1 contrast on both papers, aria-current nav, labeled icon buttons, keyboard-complete menus/command lists, reduced-motion tokens; axe smoke tests in CI                                                                                                                                                                                                                                 | Report §7 says SIM is partial; rebuild raises the bar                          |
| D14 | PWA             | Backend-served manifest, Web Push service worker (VAPID), installable; offline scope limited to P7 Field's sync queue; 768px mobile breakpoint, sidebar overlay mode, nav collapse to select                                                                                                                                                                                                                                                                    | Report §7                                                                      |
| D15 | Naming          | No "webui"/"open_webui"/"Open WebUI" in any identifier, string, comment or doc (P0 §9); brand strings from config                                                                                                                                                                                                                                                                                                                                               | P0 binding rule                                                                |

## Chat experience scope (P6 delivers)

- **Rendering**: markdown token renderers, KaTeX, mermaid (pan-zoom), code
  blocks (highlight, copy, collapse, **Run** via persistent Pyodide worker),
  artifacts side panel (sandboxed iframe, admin CSP, user sandbox flags),
  structured-output renderer, status/progress history, web-search block,
  error block, streaming skeleton, inline numbered citations + citation
  modal, follow-up chips, multi-model side-by-side with merge/continue.
- **Message actions**: copy (plain/formatted), edit, regenerate (plain and
  with-different-model), continue, branch pager, rate with comment, TTS
  read-aloud, info (tokens/latency), delete, save-as-note (stub until P7
  notes).
- **Input**: rich-text/plain toggle, ghost-text autocomplete (flagged),
  prompt history, Enter vs Ctrl+Enter, attachments per D6 (incl. screen
  capture, webpage/YouTube attach, image compression setting,
  large-paste-becomes-file), per-message feature toggles (web search with
  optional confirm dialog, image generation, code interpreter), tools menu,
  model multi-select with pinned models and per-session persistence,
  `@model` one-exchange override, queued sends while streaming.
- **Orchestration**: new-chat greeting with configured suggestions,
  socket streaming with auto-scroll + user-scroll override, title/tags
  live updates, temporary-chat mode, folder model presets, share modal →
  `/s/[token]`, archive/import/export (incl. PDF/text export), chat
  controls drawer (per-chat system prompt + params), global search modal
  (mod+K, chats + notes), shortcuts registry + help modal (SIM's full
  shortcut set), banners, pending-account overlay, changelog.

## Auth flows (P6 delivers)

`/auth` with password sign-in and OIDC provider buttons (config-driven,
auto-redirect when exactly one provider and no override), first-boot
sysadmin setup flow (against P1's bootstrap), session handling via httpOnly
cookies (the client never reads tokens from JS), pending-state overlay,
sign-out with RP-initiated logout redirect.

## Structure

```
src/
  lib/
    api/         generated client + thin domain wrappers
    core/        session controller, transport, capability resolver,
                 overlay manager, shortcuts registry, tab election
    design/      tokens.css, primitives (one component per file)
    stores/      typed store modules per domain
    i18n/
  routes/
    (shell)/     app layout: nav tiers, sidebar, dock slot, overlays
      c/[id]/  desktop/  comms/  datahub/  insight/  field/
      admin/   workshop/
    auth/  s/[token]/
```

Component budget: no file over ~400 lines (frontend counterpart of P0 §10's
file-size rule); the session controller, transport and capability resolver
are plain `.ts` with unit tests.

## Non-functional acceptance

- Initial route JS budget ≤ 280 KB gzip (SIM's CI budget, carried).
- Lighthouse a11y ≥ 95 on shell, chat, admin routes; axe CI smoke green.
- FOUC-free theme switch; prefers-reduced-motion honored.
- `npm run check` (svelte-check strict) and i18n parse gate green in CI.
- Zero direct `fetch` calls outside the generated client layer (lint rule).

## Verification

1. Session-controller property tests: DAG invariants mirror P4's (branching,
   sibling nav, merge, splice) against recorded event streams.
2. Transport: replay a recorded multi-model streaming session (deltas,
   tool status, citations, cancel, error) → rendered state matches snapshot;
   reconnect mid-stream resumes from persisted state.
3. E2E (Playwright): sign in (password + OIDC against the P1 test IdP),
   create chat, stream, regenerate with another model, branch nav, share →
   public viewer, archive; admin: subadmin sees only granted sections,
   sysadmin sees System; Workshop refuses subadmin (403 UI state).
4. Capability resolver matrix: admin flag × user permission × model
   capability × per-model toggle for each feature toggle.
5. Keyboard-only walkthrough of shell, command menus, model selector,
   settings; axe pass on every top-level route.
6. Two-tab test: single-call dock invariant, tab election for sounds,
   session-targeted events act on the right tab only.

## Risks

| Risk                                                 | Mitigation                                                                                                                       |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| Clean-room UI drifts from muscle memory of SIM users | The requirements report is a behavior inventory of SIM's UI; parity items are test-listed; visual language intentionally similar |
| Generated client ergonomics in Svelte stores         | Thin domain wrappers own store integration; the generator only owns types + calls                                                |
| Event-protocol churn from P4                         | P6 starts when P4 freezes protocol v1; additive-only rule                                                                        |
| A11y target slows delivery                           | Primitives are built accessible once and reused; axe smoke keeps regressions out rather than auditing at the end                 |
