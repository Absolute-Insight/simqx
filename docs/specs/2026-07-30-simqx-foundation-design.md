# SIMQX Foundation Design

**Status:** approved design, sub-project P0 of eight
**Date:** 2026-07-30
**Supersedes:** nothing. SIM continues unchanged.

## 1. Purpose

SIMQX is a new, independent enterprise platform. It is not a rename of SIM, not a
branch of it, and not a migration target for it. It begins in its own repository
from `git init`, carries its own licence, and shares no code with Open WebUI.

SIM continues to run at its existing production host, unchanged and unaffected. There
is no data migration between the two and no cutover. Anything SIMQX learns from
SIM it learns as requirements, not as source.

Three forces drive the project:

1. **Licence independence.** Open WebUI relicensed from MIT to a licence whose
   clause 4 forbids the rebranding SIM has already performed. Section 3 sets the
   policy that removes the exposure permanently.
2. **Architectural correctness.** The inherited data model has 484 columns and 15
   foreign keys. That is measured, not rhetorical, and it is the specific reason
   features behave as disconnected modules. Section 5 addresses it.
3. **Enterprise fit.** Every client's requirements differ. SIMQX must be
   customisable and extensible without forking, and every customisation surface
   is restricted to the sysadmin.

## 2. Current-state analysis of SIM

Measured at commit `42d67547e`, after the Python 3.14.6 migration. These numbers
are the evidence base for every decision that follows.

### 2.1 Size

| Dimension      | Value                                       |
| -------------- | ------------------------------------------- |
| Backend Python | 142,692 LOC, 47 routers, 33 model modules   |
| Frontend       | 149,007 LOC, 644 Svelte files               |
| Dependencies   | 139 direct, 328 resolved                    |
| Tracked files  | 5,527                                       |
| Git history    | 636.56 MiB, 903 commits, largest blob 56 MB |

### 2.2 Provenance

Computed by diffing the working tree against `upstream/v0.11.0`, mapping
`backend/sim/` to `backend/open_webui/`.

| Class              | Files | LOC                                                        |
| ------------------ | ----- | ---------------------------------------------------------- |
| Open WebUI-derived | 835   | 308,175 (231,727 excluding the vendored swagger-ui bundle) |
| SIM-authored       | 440   | 63,603                                                     |

Per-router divergence from upstream shows how little of the inherited code is
meaningfully the fork's own work: `calendar.py` is byte-identical; `skills.py`
and `scim.py` differ by under 1%; `tools.py`, `images.py`, `knowledge.py`,
`retrieval.py`, `pipelines.py`, `functions.py` and `channels.py` sit between 2%
and 6%. Only `evaluations.py` (88%, replaced wholesale by SIM's performance
evaluations) and `audio.py` (28%) were substantially rewritten.

### 2.3 Structural weaknesses

God-files, backend: `utils/middleware.py` 5,702 lines; `tools/builtin.py` 3,827;
`config.py` 3,531; `routers/meetings.py` 3,410; `routers/retrieval.py` 3,363;
`main.py` 3,085 with 62 mount, middleware and router-registration calls in a
single wiring point.

God-files, frontend: `chat/Chat.svelte` 3,446; `chat/MessageInput.svelte` 2,238;
`utils/index.ts` 2,086.

The layout splits by technical layer — `routers/`, `models/`, `utils/` — so
nothing in the structure expresses that meetings, transcripts, speaker profiles
and Simate are one capability. This is the mechanical cause of the module
fragmentation the redesign must remove.

### 2.4 Data model weaknesses

Across `backend/sim/models/`:

- **484 columns**
- **15 foreign keys**
- **0 `relationship()` declarations**
- **75 JSON columns (15.5% of all columns)**

There is effectively no referential integrity and no ORM object graph. Entity
links are bare strings resolved by hand in application code. `chat.chat`
(`models/chats.py:53`) stores an entire conversation as one JSON document, which
is the measured cause of Postgres chat search reaching only 26% of messages.

`models/chat_messages.py` is the counter-example and proves the fix is
understood: a normalised table with a real `ForeignKey(..., ondelete='CASCADE')`.
It currently coexists with the legacy blob rather than replacing it.

### 2.5 Dependency weaknesses

- **12 vector-store drivers** ship in the image (`retrieval/vector/factory.py`).
  Production uses one.
- **Three HTTP clients**: `requests` (47 blocking call sites), `aiohttp` (28
  modules), `httpx` (4 modules).
- **Two Postgres drivers**: `psycopg` 3.3.4 and `psycopg2-binary` 2.9.12.
- **Three langchain packages** across 20 first-party modules, one of which has
  announced its own sunset, used essentially for document loaders and splitters.
- **Six zero-import runtime dependencies**: `pytube`, `fake-useragent`, `addict`,
  `RestrictedPython`, `pymongo`, `mariadb`.
- `black`, a code formatter, is a **runtime** dependency.
- Two spaCy models (`en_core_web_sm` and `en_core_web_lg`) are baked into the
  image.

### 2.6 Runtime weaknesses

- `exec(content, module.__dict__)` at `utils/plugin.py:235` and `:280` executes
  arbitrary Python stored in the database inside the request process.
  `RestrictedPython` is installed and unused.
- 47 blocking `requests.*` calls and 14 `time.sleep()` calls in an otherwise
  async application. Under any ASGI server, one blocked coroutine stalls that
  worker's entire event loop.
- CPU-bound ML work — embeddings, document parsing, transcription, redaction NER
  — executes inside the web worker. Lazy imports defer the cost; they do not
  isolate it.
- Scaling is process fan-out only, via `UVICORN_WORKERS`.
- The code interpreter's blocked-module control prepends Python that monkeypatches
  `builtins.__import__` and raises only when `globals['__name__'] == '__main__'`
  (`tools/builtin.py:466-486`). `importlib.import_module` bypasses it. Harmless
  under the default `pyodide` engine, which runs in the user's own browser; a real
  server-side hole under the `jupyter` engine.

### 2.7 What SIM already got right

These are carried forward as principles, not rebuilt:

- The async migration is essentially complete: 550 async model methods against 56
  sync, 26 modules on `get_async_session`, zero `with get_db()` call sites.
- Configuration is database-backed and multi-worker safe. No `PersistentConfig`
  pattern, no `app.state.config`, 9 `global` statements in the entire backend.
- Socket.IO already uses a Redis manager with local-recipient filtering.
- Migrations are serialised across processes by a Postgres advisory lock.

## 3. Licence and provenance policy

**This section is binding on every commit in the SIMQX repository.**

### 3.1 The exposure

SIM's `LICENSE` is the Open WebUI License: BSD-3-Clause plus a clause 4 that
prohibits "altering, removing, obscuring, or replacing any 'Open WebUI'
branding", excepting deployments under 50 end users, written permission, or a
purchased enterprise licence. Renaming to SIMQX is exactly the act clause 4
forbids.

`LICENSE_HISTORY` records that material created before commit `60d84a3aa`
(2025-04-18) is plain BSD-3-Clause with no clause 4, and material before
`a76068d69` (2025-01-10) is MIT.

Obligations travel with code, not with repositories. A fresh `git init` does not
by itself clear them.

### 3.2 The policy

SIMQX contains **no Open WebUI-derived source code**, from any licence era. The
clean-room boundary is:

**Permitted into SIMQX**

- Code authored by the project owner, of which SIM contains ~63,603 LOC across
  440 files. This is the owner's own copyright, freely reusable, and it is
  carried in as input material to be refactored onto the new architecture rather
  than retyped.
- Behavioural requirements, functional descriptions and operational knowledge
  extracted from SIM.
- Third-party dependencies under their own permissive licences.

**Prohibited into SIMQX**

- Any file, function, block or expression copied or transliterated from Open
  WebUI, regardless of licence era.
- Reproduction of the inherited database schema, API paths, or configuration key
  names. SIMQX designs its own — this is a deliberate strengthening beyond what
  copyright requires, because the inherited schema is itself defective (2.4) and
  because it removes any argument about derivation.

### 3.3 Enforcement

- **SIMQX ships under a proprietary licence with no public source.** `LICENSE` is
  a proprietary end-user licence; the repository is private. `NOTICE` records
  third-party attributions required by permissive dependencies and states that no
  Open WebUI code is included. No contributor licence agreement is required, since
  there are no external contributors; the clean-room rule is instead recorded in an
  internal `ENGINEERING.md`.
- CI runs a provenance check on every pull request: a similarity scan of changed
  files against a local checkout of `upstream/v0.11.0` and `v0.6.5`. Any file
  exceeding the configured similarity threshold fails the build and requires
  written justification recorded in the pull request.
- A `PROVENANCE.md` in the SIMQX repository records, per subsystem, whether it
  was authored fresh or refactored from owner-authored SIM code, naming the
  source files in the latter case.

### 3.4 Non-legal-advice notice

This section is an engineering policy, not legal advice. The owner should have
counsel confirm the analysis in 3.1 and 3.5 before SIMQX is distributed or sold.

### 3.5 Dependency licence policy

A proprietary, closed-source product cannot take dependencies indiscriminately.
This policy is binding on every dependency SIMQX adds, and it is the direct
consequence of the licence choice in 3.3.

**Tier A — permitted freely.** MIT, BSD-2/3, Apache-2.0, ISC, 0BSD, PSF, MPL-2.0.
Attribution is collected automatically into `NOTICE`.

**Tier B — permitted with constraints (LGPL).** Usable in a proprietary product
only while the library stays unmodified and separately replaceable. SIMQX must
not vendor, patch or statically link a Tier B dependency, and must ship its
licence text. Present in the current stack:

| Package                      | Licence       | Role                                                                         |
| ---------------------------- | ------------- | ---------------------------------------------------------------------------- |
| `psycopg` / `psycopg-binary` | LGPL-3.0-only | Postgres driver — unavoidable, and standard practice in proprietary products |
| `ldap3`                      | LGPL-3.0      | LDAP authentication                                                          |
| `fpdf2`                      | LGPL-3.0-only | PDF generation                                                               |
| `pyxlsb`                     | LGPL-3.0+     | `.xlsb` reading                                                              |
| `pyphen`                     | LGPL          | Hyphenation (transitive)                                                     |

**Tier C — prohibited when linked into the application.** GPL and AGPL
dependencies imported into the SIMQX process would oblige SIMQX itself to be
released under those terms; AGPL's network clause is triggered by SIMQX simply
being a web application. Two are present in SIM today and must not carry forward:

| Package           | Licence                                                              | Consequence                                                                                                                                                                                            |
| ----------------- | -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `pymupdf`         | _"Dual Licensed — GNU AFFERO GPL 3.0 or Artifex Commercial License"_ | AGPL, or roughly $10k–$50k/year commercially. **Already resolved:** Docling (MIT) with `pypdfium2` (Apache-2.0/BSD-3, over BSD-licensed PDFium) is the chosen document stack and replaces it outright. |
| `phonemizer-fork` | GPL-3.0                                                              | Kokoro TTS grapheme-to-phoneme. Unresolved — see 14. `espeakng-loader` compounds it by loading GPL-3.0 espeak-ng **in-process as a shared library**, which is linking, not arm's-length invocation.    |

**Tier D — permitted as arm's-length services.** GPL software invoked as a
separate process over a defined interface, or reached over a network protocol,
does not impose its terms on SIMQX. This covers `ffmpeg` and `pandoc` as
subprocesses, and Neo4j Community Edition (GPLv3) reached over Bolt — its Python
driver is Apache-2.0.

**Enforcement.** CI resolves and classifies the licence of every direct and
transitive dependency on each build. An unclassified licence, or any Tier C
dependency, fails the build. `NOTICE` is regenerated from the same data, so
attribution cannot drift from what is actually installed.

## 4. Runtime and concurrency

### 4.1 Server

**Granian, ASGI mode.** Adopted for the Rust I/O layer, native process
supervision that removes the gunicorn layer entirely, roughly 20-50% higher
throughput than uvicorn, and — the reason that matters most for an enterprise SLA
— a latency tail of about 2.8x average-to-maximum against uvicorn's 6.8x.

**Granian does not by itself provide multi-threading.** In ASGI mode
`blocking_threads` is fixed at 1: one Python thread per worker, exactly as
uvicorn. Workers are separate processes with separate interpreters. Adopting
Granian for threading reasons would be a mistake; adopting it for tail latency
and operational simplicity is correct.

RSGI is explicitly **not** adopted. It is Granian-specific and would couple the
framework choice to one server for a gain that does not appear at the target
scale. It may be revisited if measurement later justifies it.

### 4.2 What multi-threading actually requires

In descending order of payoff:

1. **No blocking work on the event loop.** One async HTTP client only.
   Unavoidable synchronous calls go through `asyncio.to_thread`. This is the
   largest real-world win and requires no new server.
2. **No CPU-bound work in the web process.** Embeddings, document parsing,
   transcription and redaction run in a separate worker service. This is also
   what makes the web tier thin, stateless and horizontally scalable.
3. **Free-threading readiness, without free-threaded deployment.** Granian
   documents free-threaded support as "still experimental and highly discouraged
   in production". The binding constraint is the C-extension stack: importing a
   non-ready extension can silently re-enable the GIL, and PyTorch ships full
   `cp314t` wheels only from 2.10.0 (January 2026).

**Requirement:** SIMQX is written free-threading-ready from the first commit — no
module-global mutable state, no reliance on GIL atomicity for correctness,
thread-safe caches, explicit thread pools. CI runs the full suite on **3.14t**
alongside 3.14, non-blocking at first. Enabling free-threading then becomes a
configuration change rather than a rewrite. This costs nothing now and cannot be
retrofitted cheaply.

### 4.3 Topology

```
            ┌─────────────────────┐
   clients →│ Granian ASGI nodes  │  stateless, N per deployment
            │ workers = cores     │
            └──────────┬──────────┘
                       │
        ┌──────────────┼───────────────┬──────────────┐
        ▼              ▼               ▼              ▼
   ┌─────────┐   ┌──────────┐   ┌────────────┐  ┌──────────┐
   │Postgres │   │  Redis   │   │  Worker    │  │Inference │
   │+pgvector│   │ shared   │   │  service   │  │  tier    │
   │ (truth) │   │  state   │   │ (Taskiq)   │  │ OpenAI-  │
   └────┬────┘   └──────────┘   └────────────┘  │compatible│
        │ outbox                                └──────────┘
        ▼
   ┌─────────┐
   │  Neo4j  │  projected read-model
   └─────────┘
```

All web nodes are stateless. Shared state lives in Redis and Postgres only.

### 4.4 Framework

**Litestar with msgspec.** msgspec benchmarks 10-20x faster than Pydantic v2 at
serialisation, teams migrating from FastAPI report 40-120% production throughput
gains, and Litestar ships first-class layered dependency injection, controllers,
and native SQLAlchemy integration through `advanced-alchemy`. The trade accepted
knowingly: a smaller ecosystem than FastAPI and new ground for the team.

### 4.5 Inference

Ollama is **not** carried forward as a subsystem. Text Generation Inference is
excluded outright: Hugging Face moved it to maintenance mode on 21 March 2026 and
directs new users to vLLM, SGLang, llama.cpp and MLX.

SIMQX couples to **no engine in code**. All engines are reached through one
OpenAI-compatible provider adapter, which also covers OpenAI, Anthropic and
Gemini. Engine choice is deployment configuration.

Reference deployment defaults to **SGLang** — roughly 29% higher throughput than
vLLM on 7-8B models on H100, narrowing to 3-5% on 70B+, with lower p95 TTFT at
every concurrency level tested, and wins on prefix-caching efficiency, structured
output and agent-loop alignment, which is precisely the RAG and agentic profile
SIMQX runs. **vLLM** is the supported alternative where breadth of model support
matters.

**Deployment constraint:** running both engines concurrently requires more than
one 20 GB GPU. The current SIM production host (a single RTX A4500) cannot do it.

## 5. Data and storage

### 5.1 Relational core

**SQLAlchemy 2.0 async with Alembic.** Not a change for novelty: it is the mature
async ORM, it is what Litestar's `advanced-alchemy` integrates natively, and SIM
is already fully migrated onto it. The change is discipline, not library.

Binding rules, each a direct answer to a measurement in 2.4:

- Every relationship is a declared `ForeignKey` with an explicit `ondelete`
  policy **and** a mapped `relationship()`.
- Conversations are normalised. There is no equivalent of `chat.chat`. Messages
  are rows.
- A JSON column requires written justification in the model docstring. The
  default is a typed column or a related table.
- No dual-write. Where SIM writes both a blob and a normalised table, SIMQX
  writes only the normalised table.

### 5.2 Vector store

**pgvector, one store, with a documented scale path.** pgvector serves to roughly
10M vectors per node. pgvectorscale's StreamingDiskANN with statistical binary
quantisation extends that to roughly 50M at p95 under 50 ms and 471 QPS at 99%
recall; VectorChord leads on QPS at recall@10 above 95%. All three are Postgres
extensions, so crossing a scale threshold changes the index type, not application
code.

The vector layer is written against one interface with one implementation. The
eleven unused drivers are not carried forward.

### 5.3 Graph

**Postgres is the single source of truth. Neo4j is a projected read-model.**

The graph is derived from Postgres through a transactional outbox, so it can
always be rebuilt from scratch and can never silently drift. Writes go to exactly
one place. Cypher remains available for the multi-hop questions it is genuinely
better at — rep to account to contact to meeting to transcript to opportunity.

Accepted cost: the outbox projector must be built, and graph reads are eventually
consistent on the order of seconds. Any read requiring strict consistency goes to
Postgres.

### 5.4 Document processing

**Docling** replaces the three langchain packages and `unstructured`. It is
hosted by the Linux Foundation, ships the Apache-2.0 Granite-Docling-258M model,
parses at roughly 3.1 s/page on CPU, and produces the cleanest document structure
for RAG. It removes four dependencies including one that has announced its own
sunset, and keeps all parsing on-premises, which the POPIA posture requires.

### 5.5 Background work

**Taskiq** replaces APScheduler. Async-native queues run 1,400-2,100 tasks/sec
against sync-first Celery and Dramatiq on I/O-bound work, and Taskiq wins on type
safety, framework integration and broker choice.

This deletes a workaround rather than adding a dependency: SIM's
`utils/leadership.py` Redis lease exists solely because APScheduler in multiple
workers would double-fire. A real distributed queue makes it unnecessary.

## 6. Identity and authorisation

The role model is defined in the schema, not in an environment variable list.

- **Sysadmin** — exactly one per deployment, enforced by a database constraint.
  Owns all customisation and extensibility surfaces: Workshop, MCP server
  registration, Hooks registration, provider configuration, and system settings.
- **Subadmin** — several per deployment, each holding a scoped subset of
  administrative sections. Cannot reach any customisation or extensibility
  surface.
- **User** — ordinary member, permissions resolved through group membership.

Deployment boundary equals organisation boundary. There is no tenant key in the
schema; isolation is per deployment. Horizontal scale comes from stateless nodes,
not from tenancy.

SCIM provisioning and OIDC single sign-on are first-class, not add-ons.

## 7. Extensibility

Every client's requirements differ, so this is a primary requirement rather than
a feature. Three tiers, in the order a client should reach for them.

### 7.1 Tier 1 — declarative configuration

Most per-client variation is not code: branding, model and provider selection,
system prompts, permissions, tool allow-lists, retrieval parameters, connectors.
All of it is declarative, versioned, exportable and sysadmin-managed. The design
goal is that the majority of clients never reach tiers 2 or 3.

### 7.2 Tier 2 — MCP servers

Over stdio and Streamable HTTP. Covers four of the five extension shapes SIM
supports today:

| SIM shape                | MCP equivalent                                                                                                                                                                                                                                                         |
| ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Tool                     | Tools, with JSON Schema, structured output and resource links                                                                                                                                                                                                          |
| Knowledge exposure       | Resources, URI-addressed                                                                                                                                                                                                                                               |
| Prompt template          | Prompts                                                                                                                                                                                                                                                                |
| Action (message buttons) | **MCP Apps** — Final since 26 January 2026: server-shipped HTML in a sandboxed iframe, tools declare UI templates in advance so hosts prefetch and security-review them, and every UI-initiated action traverses the same consent and audit path as a direct tool call |

MCP Apps is a strict improvement over SIM's Actions, not a substitute.

### 7.3 Tier 3 — SIMQX Hooks

**MCP has no request/response interception primitive.** Pipes (a custom model
owning the completion) and Filters (`inlet`, `outlet`, `stream`) have no MCP
equivalent, and they are exactly where per-client customisation lives: injecting a
client's system prompt, redacting before egress, enriching context, routing by
policy, auditing. Removing them without replacement would reduce extensibility.

SIMQX Hooks is a typed, versioned HTTP contract covering the four interception
points: `request.inlet`, `response.outlet`, `response.stream`, `model.pipe`.

Non-negotiable properties:

- **Out-of-process only.** No `exec()` anywhere in SIMQX, at any privilege level.
- Registered by the sysadmin, with declared execution order.
- Per-hook timeout and explicit failure policy, fail-open or fail-closed, chosen
  per hook.
- Every invocation audited.
- Language-agnostic, independently deployable, independently versioned per client.

This is Pipelines done correctly: the same capability, with process isolation
mandatory rather than optional.

## 8. Feature ledger

**Removed.** Playground; model arena and response ranking; the `exec()` plugin
loader; terminal proxy; and the dead weight from 2.5 — eleven of twelve vector
drivers, two of three HTTP clients, `psycopg2`, the three langchain packages, the
six zero-import dependencies, and `black` as a runtime dependency.

Note on the terminal proxy: it is a reverse proxy giving _users_ web terminals
against admin-configured external servers. Model file access runs through the
tool layer over the knowledge and file store, and code execution is a separate
tool with a browser-side `pyodide` engine. Removing the proxy costs models
nothing.

**Kept, redesigned.** Pyodide code interpreter; image generation; Notes (it backs
`/desktop/docs` and is exposed to models as `search_notes`, `view_note`,
`write_note` and `replace_note_content`); Workshop, revamped and **sysadmin-only**;
identity and auth; users, groups and access control; SCIM; conversations and
channels; provider routing; knowledge and retrieval; files and storage; calendar;
automations; skills; tools via MCP; memories; background tasks; configuration and
admin; analytics; folders; prompts.

**Replaced.** Ollama subsystem becomes one OpenAI-compatible provider adapter.

**Carried, refactored.** The owner's own work: meetings, meeting participants,
transcriptions, speaker presets and profiles, Simate voice agent, POPIA
redaction, performance evaluations, sales field capture, sales performance,
explorer, ingestion and sync, the Xero, Sage and ERPNext connectors,
`relational_db`, `analyze`, and emails.

**Governing rule:** every customisation and extensibility surface is reachable by
the sysadmin only.

## 9. Structure and naming

```
simqx/
  core/          app factory, config, DI, logging, errors, auth primitives
  platform/      identity · storage · events+outbox · tasks · graph projector
                 extensions (MCP + Hooks) · inference adapters · privacy/audit
  domains/       conversation · knowledge · meetings · calendar · notes
                 sales · insight
  workshop/      sysadmin-only customisation and extensibility surface
  api/           thin Litestar controllers delegating into domains
```

Each domain owns its models, services, controllers, tasks, MCP-exposed tools,
events and tests. Cross-domain connection is explicit — through events, graph
projections and shared identity — never through implicit cross-imports. A domain
importing another domain's internals is a review failure.

Naming: the Python package is `simqx`. The 21 `WEBUI_*` environment variables
become `SIMQX_*`. No identifier, file name, string literal, comment, log message
or documentation line in SIMQX contains "webui", "open_webui" or "Open WebUI";
SIM currently carries 2,396 and 1,848 occurrences of those respectively.

**Frontend:** SvelteKit 2 with Svelte 5, Vite, Tailwind 4 and TypeScript, rewritten
clean-room. The framework is retained deliberately — changing it would churn
124k LOC for no gain and discard an established design language and skill base.

## 10. Non-functional requirements

| Area         | Requirement                                                                                                                         |
| ------------ | ----------------------------------------------------------------------------------------------------------------------------------- |
| Concurrency  | No blocking call on the event loop. No CPU-bound work in the web process.                                                           |
| Threading    | Free-threading-ready from the first commit; suite green on 3.14t in CI.                                                             |
| State        | Web nodes stateless. All shared state in Redis or Postgres.                                                                         |
| Schema       | Every relationship an FK with `ondelete` and a mapped `relationship()`. JSON columns require justification.                         |
| Security     | No `exec()` at any privilege level. All extensions out-of-process. Every hook invocation audited.                                   |
| Privacy      | Document parsing, NER and redaction stay on-premises.                                                                               |
| File size    | A module past ~500 lines is a design signal and needs justification at review.                                                      |
| Dependencies | Every direct dependency is imported by first-party code. CI fails on a zero-import runtime dependency.                              |
| Licensing    | Every dependency classified against 3.5. CI fails on a Tier C or unclassified licence. `NOTICE` regenerated from resolved metadata. |
| Provenance   | CI similarity scan against upstream on every pull request.                                                                          |

## 11. Programme decomposition

Eight sub-projects. Each gets its own brainstorm, spec, plan and implementation
cycle. This document is P0.

|     | Sub-project             | Deliverable                                                                                                                                                                                                          |
| --- | ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| P0  | Foundation              | This document                                                                                                                                                                                                        |
| P1  | Core runtime & identity | `git init`; Litestar on Granian; config; SQLAlchemy/Alembic; identity schema with one sysadmin, subadmins, groups, permissions; OIDC; audit. A running, authenticating SIMQX and nothing else — the walking skeleton |
| P2  | Platform services       | Storage, event bus and transactional outbox, socket gateway, Taskiq, Neo4j projector, POPIA redaction, observability                                                                                                 |
| P3  | Inference & extensions  | Provider adapters, MCP registry, SIMQX Hooks contract, sysadmin Workshop                                                                                                                                             |
| P4  | Conversation            | Chats, normalised messages, streaming, channels                                                                                                                                                                      |
| P5  | Knowledge & retrieval   | Docling ingest, pgvector, retrieval tools                                                                                                                                                                            |
| P6  | Frontend shell          | SvelteKit app, design system, auth, admin, chat                                                                                                                                                                      |
| P7  | Vertical domains        | Meetings and Simate, sales and connectors, calendar, notes, insight                                                                                                                                                  |
| P8  | Deployment              | Images, compose, CI/CD, ops runbooks                                                                                                                                                                                 |

P1 through P3 are the spine and run in order; everything later depends on
identity, events and the extension contract existing. P5 and P6 have ordering
freedom.

## 12. Risks

| Risk                                                                                                        | Mitigation                                                                                                                                 |
| ----------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| Programme size. ~231k LOC of reimplementation is a multi-month effort with no user-visible output until P6. | SIM keeps running throughout. Each sub-project ships something testable. No cutover pressure exists because there is no migration.         |
| Litestar is new ground and its ecosystem is smaller than FastAPI's.                                         | P1 is deliberately the walking skeleton: the framework bet is validated on real auth, config and persistence before 231k LOC depend on it. |
| Clean-room discipline erodes under deadline pressure.                                                       | Enforced in CI on every pull request, not by intent. `PROVENANCE.md` records every subsystem's origin.                                     |
| Free-threading may not become viable on the schedule assumed.                                               | Nothing depends on it. Readiness is a coding discipline that also produces better code under the GIL; enabling it is optional forever.     |
| The outbox projector is new machinery that can lag or fail.                                                 | The graph is a read-model and fully rebuildable. Strict-consistency reads go to Postgres. Projector lag is monitored.                      |
| Two GPU inference engines cannot run on one 20 GB card.                                                     | Engine choice is deployment configuration. Reference deployment picks one.                                                                 |

## 13. Verification

The foundation is verified when P1 delivers, against these checks:

1. `simqx` starts under Granian with N workers and serves authenticated requests.
2. Full test suite green on Python 3.14 and on 3.14t.
3. Alembic migrations run from empty to head under concurrent worker start.
4. The database rejects a second sysadmin.
5. A subadmin is refused access to every Workshop and extension endpoint.
6. The provenance CI check passes, and fails when a known upstream file is
   deliberately introduced.
7. No dynamic execution of runtime-sourced code exists: no `exec` or `eval` call,
   and no `compile` call on a string that did not come from the repository. (`re.compile`
   on a literal pattern is unaffected.)
8. Every direct dependency is imported by first-party code.
9. The licence gate passes: every dependency classified against 3.5, no Tier C
   present, and `NOTICE` matching resolved metadata. The gate fails when a Tier C
   package (`pymupdf`) is deliberately introduced.

## 14. Decisions still required

**SIMQX's own licence is decided: proprietary, no public source** (3.3). That
decision is what makes 3.5 binding rather than advisory.

One consequence of it remains open, and it is scoped to P7 rather than P1, so it
blocks nothing now:

**A permissive replacement for the Kokoro TTS grapheme-to-phoneme path.**
`phonemizer-fork` is GPL-3.0 and `espeakng-loader` links GPL-3.0 espeak-ng into
the process. Neither can ship in a proprietary product. Three routes, to be
decided when TTS is built:

1. Invoke `espeak-ng` as a subprocess rather than loading its shared library,
   moving it from Tier C to Tier D. Cheapest, but slower per call and it still
   requires replacing `phonemizer-fork` itself.
2. Replace the G2P stage with a permissively licensed phonemiser, keeping Kokoro.
3. Replace the TTS engine entirely with one whose full dependency tree is Tier A.

Route 3 is likeliest to be cleanest, but the choice needs measurement against
voice quality, which belongs with the work rather than here.
