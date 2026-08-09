# SIMQX Engineering Rules

These rules are binding on every commit. They are not style preferences; each one
exists because breaking it costs money, correctness, or legal standing. The
governing design is `docs/specs/2026-07-30-simqx-foundation-design.md` (P0).

## 1. Clean-room boundary (the reason this repository exists)

SIMQX contains **no Open WebUI-derived source code, from any licence era.**

**Permitted in:**

- Code authored by the project owner (refactored onto this architecture, with its
  origin recorded in `PROVENANCE.md`).
- Behavioural requirements, functional descriptions and operational knowledge
  extracted from SIM — see `docs/requirements/`.
- Third-party dependencies under their own permissive licences (§3).

**Prohibited in:**

- Any file, function, block or expression copied or transliterated from Open
  WebUI, regardless of licence era.
- Reproduction of the inherited database schema, API paths, or configuration key
  names. SIMQX designs its own. This goes beyond what copyright requires,
  deliberately: the inherited schema is itself defective, and designing our own
  removes any argument about derivation.

Enforcement is CI, not intent: every pull request runs a structural similarity
scan of `simqx/` against committed fingerprint indexes of `upstream/v0.11.0` and
`v0.6.5` — one per licence era, both required. A threshold breach fails the build
and requires a written justification recorded in the pull request.

The indexes hold hashes and counts, never source, so the check needs no upstream
checkout: nothing to clone, nothing to hold, and no fetch step whose
misconfiguration would turn this gate into one that always succeeds.
`provenance-index/README.md` states what they contain and how to rebuild one.

`PROVENANCE.md` records, per subsystem, whether it was authored fresh or
refactored from owner-authored SIM code. **A commit that adds or moves a
subsystem updates `PROVENANCE.md` in the same commit.**

## 2. No dynamic execution of runtime-sourced code

No `exec`, no `eval`, and no `compile` on a string that did not come from this
repository, at any privilege level. (`re.compile` on a literal pattern is
unaffected.) Every extension runs out-of-process: MCP servers and SIMQX Hooks.

This is the single hardest line in the codebase. SIM inherited an `exec()` plugin
loader that ran arbitrary database-stored Python inside the request process; that
capability is replaced here by a typed HTTP contract, not re-implemented behind a
sandbox.

## 3. Dependency licences

Every dependency is classified on every build. An unclassified licence, or any
Tier C dependency, fails the build. `NOTICE` is regenerated from resolved
metadata, so attribution cannot drift from what is actually installed.

- **Tier A — free use.** MIT, BSD-2/3, Apache-2.0, ISC, 0BSD, PSF, MPL-2.0.
- **Tier B — LGPL, with constraints.** Usable only while the library stays
  unmodified and separately replaceable. Never vendor, patch or statically link a
  Tier B dependency; always ship its licence text. (`psycopg` is the load-bearing
  example.)
- **Tier C — prohibited when linked into the application.** GPL and AGPL. SIMQX
  is a proprietary web application: AGPL's network clause triggers on deployment,
  and GPL linkage would oblige SIMQX itself to be released under those terms.
- **Tier D — permitted as arm's-length services.** GPL software invoked as a
  separate process over a defined interface, or reached over a network protocol
  (`ffmpeg`, `pandoc`, `espeak-ng` as subprocesses; Neo4j Community over Bolt).

Adding a direct dependency that no first-party module imports also fails the
build — dead weight in the image is a supply-chain and size cost with no upside.

## 4. Concurrency and process boundaries

- **No blocking call on the event loop.** One async HTTP client (`httpx`).
  Unavoidable synchronous work goes through `asyncio.to_thread`.
- **No CPU-bound work in the web process.** Embeddings, document parsing,
  transcription and NER/redaction execute on the ml-worker. Lazy imports defer
  cost; they do not isolate it.
- **Free-threading-ready from the first commit.** No module-global mutable state,
  no reliance on GIL atomicity for correctness, thread-safe caches, explicit
  thread pools. CI runs the suite on 3.14t alongside 3.14. This costs nothing now
  and cannot be retrofitted cheaply.
- **Web nodes are stateless.** All shared state lives in Valkey or Postgres. Never
  run more than one worker without Valkey. Valkey rather than Redis: it is BSD-3
  under the Linux Foundation, where current Redis is AGPL — a tier §3 prohibits
  in-process, and one this project has no reason to argue about at the edge of.

## 5. Schema discipline

Every one of these answers a measured defect in the inherited data model (484
columns, 15 foreign keys, 0 `relationship()` declarations, 75 JSON columns):

- Every relationship is a declared `ForeignKey` with an explicit `ondelete`
  policy **and** a mapped `relationship()`.
- Conversations are normalised. Messages are rows. There is no conversation
  document, and no dual-write to one.
- A JSON column requires written justification in the model docstring. The
  default is a typed column or a related table.
- Primary keys are UUIDv7 (`uuid.uuid7()`, stdlib in 3.14).
- Exactly one Alembic head, always.

## 6. Privacy and security invariants

- POPIA redaction is **fail-closed**: when redaction cannot complete on a request
  bound for an external model, the send is blocked rather than leaked.
- Audit records carry **entity counts only** — never raw values, never message
  content. If it is not safe to log, it is not safe to render.
- Document parsing, NER and redaction stay on-premises.
- A disabled feature returns **404 before** a permission check returns 403 — do
  not leak the existence of features a caller cannot reach.
- Every customisation and extensibility surface is reachable by the **sysadmin
  only**.

## 7. Naming

The Python package is `simqx`; environment variables are `SIMQX_*`. No
identifier, file name, string literal, comment, log message, UI copy, error
message or configuration key in this repository contains "webui", "open_webui" or
"Open WebUI". The CI naming gate enforces this over the code tree.

**Scoped carve-out, deliberate:** the provenance, licence and requirements
documents name the upstream project, because stating a clean-room boundary
requires naming what one is clean of. P0 §9 states the ban absolutely, yet P0
itself names Open WebUI throughout — read absolutely, the rule forbids its own
source document. The rule's purpose is that no trace of the inherited product
reaches the product surface, so the gate covers `simqx/`, `web/`, `migrations/`,
configuration and deployment assets, and exempts exactly `ENGINEERING.md`,
`PROVENANCE.md`, `NOTICE`, and `docs/{specs,plans,requirements}/`. A mention
anywhere else fails the build.

## 8. Size and shape

A module past ~500 lines is a design signal and needs justification at review; a
frontend component past ~400 lines likewise. The inherited codebase's 5,702-line
middleware module is the specific outcome this rule prevents.

## 9. Working practice

- Tests first. A task's failing test is written and seen to fail before the
  implementation that satisfies it.
- Formatting is `ruff format` (backend) and prettier (frontend), enforced in CI.
- Commits are per-task and leave CI green.

## 10. This document is engineering policy, not legal advice

§1 and §3 encode an analysis that counsel should confirm before SIMQX is
distributed or sold.
