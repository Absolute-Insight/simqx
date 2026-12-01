# An engineering system: binding rules, fail-closed gates, agent hooks

> Extracted from a private repository and generalised. Product names, people, hosts,
> statistics and licence wording have been removed, so this file is safe to copy into
> another repository or publish as is. "The product" is the codebase being governed;
> "the upstream project" is any third-party codebase it must stay clean of.

This describes a governance system for a codebase written largely by AI coding agents
under human direction. It has four layers:

1. **Rules** in one binding document. Each rule states the cost of breaking it.
2. **Gates**: small scripts that enforce the rules in CI and **fail closed**. Each one
   has a test proving it fails on a planted violation.
3. **Agent hooks** that run the same gates while the agent edits, and stop it from
   reading material it must not read.
4. **Review agents and skills** for the rules no script can check.

The organising idea: **a rule that CI does not enforce is not a rule.** Where a rule
cannot be enforced mechanically, say so and name who enforces it instead.

## 1. The rules, as generic principles

Keep the rules in a single `ENGINEERING.md` at the repository root and call it
binding. Give each rule a number so gates, comments and reviews can cite it ("§2").
Write the reason next to each rule: a rule without a reason gets relaxed by the first
person it inconveniences.

### 1.1 Clean-room boundary (stated abstractly)

When a product must be demonstrably independent of an upstream codebase it replaces
(for licensing, ownership or quality reasons):

- **Nothing is copied or transliterated** from upstream: no file, function, block or
  expression, in any licence era.
- **Go beyond copyright where it helps.** Do not reproduce upstream's database schema,
  API paths or configuration key names either. Designing your own removes any argument
  about derivation, and an inherited schema is often defective anyway.
- **Behaviour comes from requirements, not code.** Keep a `docs/requirements/` tree
  written in behavioural terms, deliberately free of upstream code, names and schema.
  Agents implement from that.
- **Keep a provenance ledger.** `PROVENANCE.md` records each subsystem's origin:
  *authored fresh* (citing a requirements section) or *refactored from code the owner
  wrote* (naming the source files). A commit that adds or moves a subsystem updates the
  ledger **in the same commit**.
- **Enforce it with a structural similarity scan** (section 2.6), not with intent.

### 1.2 No dynamic execution of runtime-sourced code

No `exec`, no `eval`, and no `compile` on a string that did not come from the
repository, at any privilege level. `re.compile` on a literal stays allowed: banning it
would turn the gate into something people switch off. Extensions run **out of process**
behind a typed contract (HTTP, MCP, subprocess), not in a sandbox inside the request
process. A sandbox is a promise; a process boundary is a fact.

### 1.3 Dependency licences by tier

Classify every resolved dependency on every build:

| Tier | Licences | Rule |
|---|---|---|
| A | MIT, BSD, Apache-2.0, ISC, 0BSD, PSF, MPL-2.0 | free use |
| B | LGPL | only unmodified and separately replaceable; never vendored, patched or statically linked; ship its licence text |
| C | GPL, AGPL | prohibited when linked into a proprietary application |
| D | GPL tools at arm's length | allowed as a separate process or a network service |

An **unclassified** licence fails the build too: permitted-by-default is a decision
nobody made. Attribution (`NOTICE`) is **generated** from the same resolved metadata,
so it cannot drift from what is installed. A declared dependency that no first-party
module imports also fails: dead weight is supply-chain surface with no upside.

### 1.4 Concurrency and process boundaries

- No blocking call on the event loop. One async HTTP client. Unavoidable synchronous
  work goes through `asyncio.to_thread`.
- No CPU-bound work in the web process; it belongs to a worker process. Lazy imports
  defer cost; they do not isolate it.
- **Free-threading-ready from the first commit**: no module-global mutable state, no
  reliance on GIL atomicity, thread-safe caches, explicit and bounded thread pools.
  This costs little early and is expensive to retrofit.
- Web nodes are stateless; shared state lives in the database or a shared cache.

### 1.5 Schema discipline

- Every relationship is a declared foreign key with an explicit `ondelete` policy
  **and** a mapped ORM relationship.
- Normalise. No "document" column holding what should be rows.
- A JSON column needs a written justification in the model docstring.
- Time-ordered UUID primary keys (UUIDv7).
- Exactly one migration head, always.

### 1.6 Size and shape

A module past about 500 lines (a frontend component past about 400) is a design signal
that needs justifying at review. The rule exists because the failure it prevents, one
module that absorbs every cross-cutting concern, grows one reasonable commit at a time.

### 1.7 Working practice

- **Tests first**: a task's failing test is written and *seen to fail* before the
  implementation.
- Formatting is enforced in CI (`ruff format`, prettier).
- Commits are per task and leave CI green.

### 1.8 How to write a carve-out

Absolute rules tend to forbid their own source document. The naming rule ("never name
the upstream project") is the example: the provenance ledger and the rules document
must name it to state what they are clean of. Do not quietly ignore the contradiction.
Write a **scoped, enumerated** carve-out (exactly these files and directories are
exempt) and make the gate implement the same list.

## 2. Gate catalogue

Every gate should follow the same contract (section 2.9 lists where the reference
implementation fell short of it):

- A standalone script under `scripts/`, runnable locally exactly as CI runs it.
- Exit 0 with a short success summary; non-zero with findings on stderr.
- **Fails closed**: missing inputs, missing roots, unparsable or undecodable files and
  empty comparison sets are failures, never silent passes.
- **Scans an allowlist of roots**, not "everything minus a denylist". A denylist walk
  breaks the day someone adds a directory nobody listed (a second virtualenv, a tool
  cache), and the gate starts reading third-party code.
- Has **planted-violation tests** in `tests/gates/` (section 3).

| Gate | Enforces | Fails closed by |
|---|---|---|
| `check-heads.py` | one migration head | zero heads is an error, not "nothing to check" |
| `no_exec_gate.py` | §1.2 | an unparsable file is a finding |
| `zero_import_gate.py` | §1.3, dead dependencies | allowlisted roots; exceptions need a written reason |
| `licence_gate.py` | §1.3 tiers and NOTICE | unclassified licence fails; stale NOTICE fails |
| `naming_gate.py` | banned terms on the product surface | explicit roots and suffixes; enumerated exemptions |
| `provenance_scan.py` | §1.1 clean-room | a missing index for *any* era fails |
| `test-free-threading.sh` | §1.4 | asserts the GIL is really off |
| `repro_check.sh`, `release_closure.sh` | reproducible, archivable releases | self-test must trip on a planted canary |

### 2.1 One migration head

Exactly one head passes. More than one prints the merge command; **zero** is an error,
since an empty versions directory is a broken checkout. Two heads surface late: a
deployment migrates one lineage and silently lacks the other's tables.

### 2.2 No dynamic execution (AST, not grep)

Walk the AST of the product and migration trees:

- any call to `exec` or `eval`, bare or as an attribute;
- `builtins.exec` reached as an attribute, called or not;
- `getattr(builtins, "eval")`, the obvious way around a name check: mark the string
  arguments of every `getattr` call and flag banned names among them;
- `compile(...)` whose first argument is not a literal, unless the owner is `re`,
  `regex` or `typing`.

De-duplicate findings, since `builtins.exec(x)` matches two checks. Self-test: plant
each form in a temp file and assert exactly one finding; plant `re.compile(r'...')`
and assert none.

### 2.3 Zero-import

Parse `pyproject.toml` dependencies; parse every `import` in the allowlisted
first-party roots; map distribution names to import names where they differ
(`PyYAML` to `yaml`, `beautifulsoup4` to `bs4`). Anything declared and never imported
fails, unless it is listed in a short `JUSTIFIED_WITHOUT_IMPORT` map whose values are
the reasons (a server that imports the application rather than the reverse; a database
driver loaded by name from a connection URL). Self-test: a temp project declaring a dependency nothing imports.

The bug worth knowing about: walking the whole repository with a skip-list once made
this gate pass vacuously. A second virtualenv contained each dependency's own source,
so every dependency "was imported". A vacuous pass is worse than a failure, because it
reads as proof.

### 2.4 Licence tiers and generated NOTICE

Read each installed distribution's licence from its metadata (the SPDX
`License-Expression`, then the classifiers, then the first line of the plain `License`
field, then the licence *file* it ships, since some packages state it nowhere else).
Tier A also covers Unlicense, CC0 and public-domain dedications. Classify with ordered regular expressions. **Order matters**: test
Affero and AGPL first, then LGPL, then bare GPL, or "Lesser General Public License"
matches "General Public License" and an LGPL dependency reads as prohibited. A dual
"AGPL or commercial" licence must read as tier C unless you hold the commercial one.

Run without arguments, the gate only **verifies**: it fails on tier C, on an
unclassified licence, or when `NOTICE` differs from what it would generate. `--write`
regenerates the block between two markers. Never hand-edit the generated block.
Self-tests: a planted tier C dependency, a nonsense licence string, a licence stated
only in a shipped file, a distribution stating none at all (stays unclassified, fails),
and `NOTICE` matching the live environment.

Mirror it for other ecosystems: `cargo-deny` with a third-party-only allow list does
the same job for Rust.

### 2.5 Banned-term naming gate

One compiled, case-insensitive pattern for the banned terms. It scans named roots
(product code, migrations, frontend, scripts, deploy, tests) and named suffixes, and
exempts exactly the enumerated carve-out paths (section 1.8). The gate exempts itself
and its test, which must contain the pattern to look for it. Self-tests: a planted
term in product code fails; the same term in an exempt document passes.

### 2.6 Structural provenance fingerprinting

A similarity scan of the product against the upstream project, built so the gate
needs **no upstream checkout**:

1. **Normalise to structure.** Parse each file to an AST, blank every string constant
   (which removes docstrings and string contents), dump it with one node per line, and
   keep non-blank lines. Comments and string contents vanish entirely. Identifiers stay
   in the dump, so renaming changes only the lines that carry a name, while the
   structural lines (calls, control flow, operators) still match: a renamed copy scores
   below 100% but well above unrelated code. Stripping identifiers too would make the
   scan rename-proof at the cost of more false positives.
2. **Fingerprint.** Hash each normalised line (BLAKE2b, 64 bits) and intern the
   hashes: each distinct line gets a symbol id once, and each file becomes a sequence
   of ids. Normalised AST lines repeat heavily, so the index stays small: on the order of
   a few bytes per source line.
3. **Commit the index**, one per upstream licence era. It holds hashes, counts and
   redacted paths, never source, so committing it does not put upstream code into your
   history. The gate then has nothing to fetch and no fetch step to misconfigure.
4. **Compare.** `difflib.SequenceMatcher` only tests elements for equality, so ratios
   over symbol ids equal ratios over the normalised lines. A test asserts that
   equivalence rather than trusting it. Lines of yours that the index lacks all map to
   one `UNKNOWN` id that never matches.
5. **Threshold and skip rules.** Flag pairs above a threshold (0.75 worked). Ignore
   files under about 12 significant lines, since short files resemble each other in
   every codebase. Skip pairs whose lengths cannot reach the threshold, using the
   *correct* bound: for lengths `s <= l` the ratio is at most `2s/(s+l)`, so skip only
   when `s/l < t/(2-t)`. Using `t` as the floor silently skips pairs up to `2t/(1+t)`
   similar (86% at 0.75).

**Silence is not a pass.** Every expected index must exist. A missing index for one
era fails the run: checking one era of two and printing `ok` is the failure that
reads as proof. Self-tests: a near-identical planted file is flagged; unrelated code
is not; the index contains no source text and no banned terms; a missing index and a
partial index set both fail.

Build an index with an archive streamed member by member, never extracted, so no
upstream file is written to disk.

### 2.7 Free-threading test runner

Run the suite on the free-threaded interpreter in a **separate environment directory**
(for example `.venv-ft`), or the tool rebuilds the main environment with the wrong
interpreter. Deselect the tests whose drivers have no free-threaded wheel.

The trap: importing a C extension that has not declared free-threading support
**silently re-enables the GIL** for the whole process, with only an import warning. The
suite then passes under a GIL and proves nothing. So:

- build offending packages from source without their C extensions in that environment;
- a test imports the application in a subprocess, records which modules re-enabled the
  GIL, and compares them against a `KNOWN_GIL_ENABLERS` allowlist (each entry with a
  reason) in both directions: a new enabler fails, and an entry that no longer enables
  the GIL fails so the list only shrinks;
- a test asserts the GIL is actually off on a free-threaded build, keyed on the
  *build* (`Py_GIL_DISABLED`), not on the current GIL state, which another test may
  already have flipped.

### 2.8 Reproducibility and release closure

For image or appliance builds (Nix here, but the shape is general):

- `repro_check.sh <targets>` rebuilds each target and fails if the output differs.
- `repro_check.sh --self-test` builds a **planted non-deterministic canary** and
  requires the check to trip on it. Match the build tool's specific error text (for
  `nix build --rebuild`, "may not be deterministic"), not just a non-zero exit, so a disk or sandbox failure cannot pass as a tripped gate.
  An unrelated failure is reported as inconclusive.
- `release_closure.sh <dir>` archives the full build closure as a local binary cache
  plus a manifest of every store path and hash, then proves completeness by querying
  the archive alone for each target.

### 2.9 Known gaps in the reference implementation

Stated so they are not copied as if they were guarantees:

- Several Python gates skip a missing root, and skip files that fail to decode or
  read, and still print `ok`. Make each one count such files as findings, and fail
  when a root it was explicitly given does not exist.
- The migration-head gate had no planted test for two heads or zero heads; only the
  one-head case on the real tree was exercised.
- Only the provenance scan had missing-input tests. Section 3's third test belongs in
  every gate's suite.
- The PreToolUse guard (section 4.1) matched a bare pattern only on its first path
  segment and did not inspect Grep's `glob` argument.

## 3. The planted-violation pattern

> A gate that has never failed is a gate nobody has checked.

For every gate, the test module should hold at least:

1. **Passes on this repository**: the real tree is clean.
2. **Fails on a planted violation**: write a minimal offender into `tmp_path` and
   assert the finding names it.
3. **Fails when its inputs are missing**: no index, no heads, no metadata.
4. **Allows the sanctioned exception**: `re.compile` on a literal, the exempt document.

```python
def test_no_exec_gate_rejects_dynamic_execution(tmp_path):
    from scripts.no_exec_gate import scan_tree

    (tmp_path / 'offender.py').write_text('def run(p):\n    exec(p)\n')
    findings = scan_tree(tmp_path)
    assert len(findings) == 1 and 'offender.py' in findings[0]
```

Make gates importable functions (`scan_tree`, `evaluate`, `resolve_indexes`) with a
thin `main()`, so tests call the logic directly. Let callers pass the roots to scan as
a parameter instead of reading a module constant, so a test with its own layout has to
say where first-party code lives. Mark these tests (`@pytest.mark.gate`) so they can be
selected on their own. Add a module docstring telling scanners that the banned strings
in it are fixture text.

## 4. Agent hooks

Hooks give the agent the gate's verdict at edit time instead of after a CI round trip,
and enforce what a post-hoc gate cannot.

### 4.1 PreToolUse guard

Runs before file tools. It covers only what a *pre* check can do that the gates
cannot:

- **Deny reads** of the upstream reference directory to `Read`, `Grep` and `Glob`.
  Gates check committed code, not what the agent read on the way; reading upstream
  implementation into context is the contamination route. The denial reason points to
  `docs/requirements/` instead.
- **Deny writes** to that directory and to generated files such as `uv.lock` (edit the
  manifest and re-resolve instead).

Resolve each path (relative to the project root, through symlinks). For glob patterns,
match the directory name in **any** path segment (so `**/.reference/**` is caught too),
and inspect every path-like argument, including Grep's `glob`. Emit a JSON permission decision:

```json
{"hookSpecificOutput": {"hookEventName": "PreToolUse",
  "permissionDecision": "deny", "permissionDecisionReason": "..."}}
```

It cannot block shell commands. Say so in the docstring, which is one reason the
fingerprint index (holding no readable source) beats a checkout.

### 4.2 PostToolUse verify-on-edit

Runs after `Edit`/`Write` on a Python file: apply `ruff format`, run `ruff check` and
the fast gates (`no_exec_gate.py`, an AST walk; `naming_gate.py`, a line regex) when the file is under a gated
root. **Report, do not fix**: `ruff check --fix` can change behaviour, and a gate
violation needs a decision. Exit 2 with findings on stderr so they reach the agent; cap
the report length. It **calls the gate scripts** rather than reimplementing them, so
each rule has exactly one implementation. It does not run the type checker, since type
errors surface in files the hook never sees; the gates skill covers that.

### 4.3 Settings wiring

```json
{
  "hooks": {
    "PreToolUse": [{"matcher": "Edit|MultiEdit|Write|NotebookEdit|Read|Grep|Glob",
      "hooks": [{"type": "command", "timeout": 10,
        "command": "\"${CLAUDE_PROJECT_DIR:-.}/.claude/hooks/guard.py\""}]}],
    "PostToolUse": [{"matcher": "Edit|MultiEdit|Write",
      "hooks": [{"type": "command", "timeout": 180,
        "command": "\"${CLAUDE_PROJECT_DIR:-.}/.claude/hooks/verify_edited.py\""}]}]
  }
}
```

### 4.4 Hook pitfalls

- **Hooks run under the interpreter on `PATH`**, which may be older than the project's.
  A formatter targeting the project's newer Python can rewrite syntax (for example
  unparenthesised multi-exception `except`) into something the older one cannot parse,
  and a hook that will not parse **fails open** and silently stops protecting. Write
  hooks in syntax the oldest likely interpreter accepts and say why in a comment.
- A malformed payload must exit 0, not crash, and a guard must never block on its own
  bug. Keep guards small enough to review in one sitting.

## 5. Review agents and skills

For rules that no script can enforce, define **read-only** reviewer agents in
`.claude/agents/`. Give each one a narrow remit and a statement of where its value lies.

### 5.1 Clean-room reviewer (shape)

```markdown
---
name: clean-room-reviewer
description: Use before committing a change that adds or moves product code. Read-only.
tools: Read, Grep, Glob, Bash
---
Gates catch thresholds and strings. They miss reproduced names below the similarity
threshold, transliterated design, and a missing ledger update: your value is that gap.
Never read the upstream reference; judge from the requirement side.
Checks: ledger entry in the same commit; origin plausibility; names (tables, routes,
config keys, env vars); specificity beyond the requirement; banned terms.
Report: verdict per check (clear / at risk / breached, file:line), findings ranked by
exposure, ledger rows to add. Say plainly if you found nothing.
```

The **requirement-side asymmetry** is the key technique: the reviewer never sees
upstream code, so it asks where each constant, ordering or edge case came from if the
requirement does not mention it.

### 5.2 Free-threading reviewer

Covers the lane CI does not block. It looks for module-global mutable state,
read-modify-write without a lock (`d[k] = d.get(k, 0) + 1`, check-then-act), caches
around non-idempotent factories, implicit or unbounded thread pools, blocking calls
reached through helper layers inside `async def`, CPU-bound work in the web process,
and in-process state that assumes one worker. **A theoretical race with no interleaving
story is not a finding**: each finding names the two operations that interleave and the
wrong value that results.

### 5.3 Skills

- **`/gates`**: every gate as CI runs it, in CI's order, with the gotchas inline
  (`PYTHONPATH`, verify versus `--write`, missing indexes fail), plus format, lint,
  types and tests under coverage, so one invocation reproduces the pipeline.
- **`/subsystem`**: find the planned ledger entry, establish the origin (two permitted
  values; if unclear, stop and ask), read the requirement rather than the old code,
  and write the ledger row in the same commit.

Set `disable-model-invocation: true` on skills that should run only when a human asks.

## 6. CI wiring

- **One job per concern**: format, lint and types; tests under coverage; the gates;
  migrations from an empty database; each other language's toolchain and licence gate;
  image builds.
- **A broad lint ruleset**, run in full in CI. Include security (`S`), async
  (`ASYNC`), naive datetimes (`DTZ`) and bugbear (`B`); selecting `ALL` with explicit
  ignores is stricter still. A type checker runs too: annotations that
  nothing checks are another unenforced rule.
- **Migrations test what production does**: two concurrent upgraders against a service
  database, which must both succeed under an advisory lock.
- **Comment the why in the workflow**, next to the step. The next reader wants to know
  why a step exists, not what it does.
- **Split lanes by cost** when CI minutes are scarce: the cheap, blocking lanes run on
  push and pull request; expensive or non-blocking lanes (image builds with VM tests, the
  free-threading run) run on manual dispatch with a lane input. Put the event name in
  the concurrency group so a manual run and a push run on the same branch do not cancel
  each other, and cap the expensive jobs with `timeout-minutes`.
- **Fail-closed inputs**: no CI step fetches what a gate compares against. Commit it.

### Coverage floor practice

Run tests **under coverage in CI** in branch mode, and set the floor **just under the
measured figure** (a point or so below it):

```toml
[tool.coverage.report]
# A floor, not a target: it sits just under the measured figure so a change
# that drops coverage fails, while nobody is tempted to write a test for the number.
fail_under = 90
```

Raise it when the measurement rises. A floor far below the measurement catches nothing;
a target above it invites tests written for the number.

## 7. Lessons

**What was not gated, and why that matters.** Two rules had no gate: the size rule
(§1.6) and tests-first (§1.7). Both depended on review and habit. Size is easy to gate
(a line count per module with an allowlist of justified exceptions) and should have
been. Tests-first cannot be checked from the final tree, since a test written after
the code looks identical. The only evidence is commit order (a red test commit before
the green one) or a recorded red run. Treat every ungated rule as the first one that
will drift, and write down, next to the rule, who enforces it instead.

**A non-blocking lane is review-enforced.** A `continue-on-error` job shows a yellow
mark that nobody acts on. If a rule's only automated signal does not block, a reviewer
agent has to carry it, and the rule text should say so.

**Vacuous passes are the worst failure.** Three separate bugs here produced `ok` while
checking nothing: a denylist walk that read the dependencies' own source, a scan that
passed with one of two reference indexes, and a free-threading run that re-enabled the
GIL on import. Each gate needs a test that it fails when its input is missing or
degenerate, not only when it finds a violation.

**Carve-outs belong in the gate.** An exemption that lives only in prose becomes an
argument; one enumerated in the gate's code is a fact.
