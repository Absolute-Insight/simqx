---
name: subsystem
description: Add or move a subsystem — decide and record its provenance before writing code
disable-model-invocation: true
---

# Add or move a subsystem

`ENGINEERING.md` §1: **a commit that adds or moves a subsystem updates
`PROVENANCE.md` in the same commit.** The planned-entries table exists so the
boundary is decided before code is written, not rationalised afterwards. Work in
this order.

## 1. Find the planned entry

`PROVENANCE.md` has a *Planned entries* table covering the subsystems P2–P8 will
land. Look for the one being built. It already records a planned origin — treat
that as the decision unless there is a reason to revisit it, and if you revisit
it, say why in the commit.

## 2. Establish the origin

Exactly two values are permitted:

**Authored fresh** — written against behavioural requirements only. The basis is
a section of `docs/requirements/`, which deliberately contains no code, schema,
API paths or configuration key names from any inherited codebase. Cite the
section.

**Refactored (owner)** — derived from source the project owner authored in SIM,
which is the owner's own copyright, carried in and refactored onto this
architecture. **Name the source files.** This is only available for
owner-authored code; anything upstream-derived is prohibited outright, in any
licence era, and the provenance scan enforces that independently of the ledger.

If the origin is genuinely unclear, stop and ask. Guessing here is the one
mistake in this repository that cannot be fixed by a later commit.

## 3. Read the requirement, not the old implementation

Get the behaviour from `docs/requirements/`. Do not read `.provenance/` — the
agent's file tools are blocked from it by a hook, because reading inherited
implementation is how transliteration happens and the scan only catches it
afterwards.

Even for a *Refactored (owner)* subsystem, check whether the SIM file named in
the ledger is itself owner-authored or sits on upstream-derived scaffolding. A
POPIA redaction module written by the owner is carryable; the request-dispatch
function it was spliced into is not.

## 4. Design against the rules that bite

Before writing, check the subsystem against the constraints that are cheapest to
honour up front and most expensive to retrofit:

- **§5 schema** — declared `ForeignKey` with explicit `ondelete` *and* a mapped
  `relationship()`; normalised tables, no document blobs; a JSON column needs
  written justification in the model docstring; UUIDv7 primary keys
  (`uuid.uuid7()`, stdlib in 3.14).
- **§4 concurrency** — no module-global mutable state, no reliance on GIL
  atomicity, thread-safe caches, explicit thread pools. No blocking call on the
  event loop; unavoidable sync work goes through `asyncio.to_thread`. No
  CPU-bound work in the web process.
- **§6 privacy** — fail-closed redaction; audit records carry entity counts only;
  a disabled feature returns 404 *before* a permission check returns 403.
- **§7 naming** — the package is `simqx`, environment variables are `SIMQX_*`, and
  no identifier, string, comment, log message or key names the inherited project.
- **§8 shape** — a module past ~500 lines needs justification at review.

## 5. Tests first

§9 is binding: the failing test is written and *seen to fail* before the
implementation that satisfies it. `testpaths = ['tests']`, `asyncio_mode = 'auto'`,
and the suite runs under `--strict-markers --strict-config`. Use the `postgres`
marker for anything needing a real database.

## 6. Update the ledger and verify

Move the entry out of *Planned entries* into the main table with its final origin
and basis, then:

```bash
/gates
.venv/bin/pytest
```

The provenance scan is the one that matters here. A threshold breach fails the
build and requires a written justification recorded in the pull request.
