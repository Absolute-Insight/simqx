---
name: gates
description: Run the programme gates locally, the way CI runs them, before committing
disable-model-invocation: true
---

# Run the programme gates

CI's `gates` job runs six checks. Each one encodes a rule from `ENGINEERING.md`
that costs money, correctness, or legal standing when broken, so a failure here
is never cosmetic. Running them locally costs seconds and saves a six-job round
trip.

## Invocation

CI runs `uv run python scripts/<gate>.py` after `uv sync`. Locally, prefer the
project venv with the repo root on the path — the gates that import `simqx`
need it, because `scripts/` becomes `sys.path[0]` otherwise:

```bash
PYTHONPATH=. .venv/bin/python scripts/<gate>.py
```

`uv run python scripts/<gate>.py` also works and matches CI exactly, at the cost
of re-syncing the editable install each time.

## The six, in CI's order

```bash
PYTHONPATH=. .venv/bin/python scripts/check-heads.py       # exactly one Alembic head (§5)
PYTHONPATH=. .venv/bin/python scripts/no_exec_gate.py      # no exec/eval/compile on runtime strings (§2)
PYTHONPATH=. .venv/bin/python scripts/naming_gate.py       # no inherited branding on the product surface (§7)
PYTHONPATH=. .venv/bin/python scripts/zero_import_gate.py  # every declared dependency is imported (§3)
PYTHONPATH=. .venv/bin/python scripts/licence_gate.py      # dependency licence tiers; verifies NOTICE (§3)
PYTHONPATH=. .venv/bin/python scripts/provenance_scan.py   # similarity against the committed indexes (§1)
```

Two of these need care:

**`licence_gate.py` verifies `NOTICE`; it only rewrites it when asked.** Run
without arguments — as CI does — it classifies every installed dependency and
fails on a Tier C licence, an unclassified licence, or a stale `NOTICE`. It does
not modify the tree. When it reports `NOTICE is stale`, regenerate and commit the
result rather than editing `NOTICE` by hand:

```bash
PYTHONPATH=. .venv/bin/python scripts/licence_gate.py --write
```

Attribution is derived from resolved metadata precisely so it cannot drift from
what is actually installed.

**`provenance_scan.py` needs both fingerprint indexes** and *fails* when either is
missing, deliberately: a misconfigured runner must not silently disable the
strongest gate in the programme, and a partial reference set used to pass. Both are
committed, so an ordinary checkout has them and there is nothing to fetch:

```
provenance-index/upstream-v0.11.0.idx
provenance-index/upstream-v0.6.5.idx
```

If one is genuinely absent, rebuild it with `scripts/provenance_index.py` — see
`provenance-index/README.md` — rather than skipping the scan. Rebuilding is the
only step that wants an upstream checkout, and it is not part of running the gates.

`.provenance/` is gitignored, read-only, and no longer read by the scan at all. Do
not read from it to understand behaviour — that is the transliteration route §1
exists to prevent, and the agent's file tools are blocked from it by a hook.
Behavioural requirements live in `docs/requirements/`.

## Also run before committing

The gates are one of five CI jobs. The rest:

```bash
.venv/bin/ruff format --check .
.venv/bin/ruff check .
.venv/bin/mypy                      # simqx, scripts and tests; config in pyproject
.venv/bin/coverage run -m pytest    # the suite, measured
.venv/bin/coverage report           # fails under 90%
```

The `PostToolUse` hook already formats and lints each Python file as it is
edited, so `ruff` should be clean by the time you get here. It does *not* run
mypy — type errors surface across files the hook never sees, so run it here.
