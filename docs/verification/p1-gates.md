# P1 gate verification

Evidence for the P0 §13 checks that the programme gates are responsible for. Each was
run against this repository, and each was demonstrated to fail on a deliberate breach —
a gate that has never failed is a gate nobody has checked.

Recorded 2026-08-04, at commit adding `scripts/*_gate.py` and `.github/workflows/ci.yml`.

## Check 6 — provenance scan passes, and fails on introduced upstream code

Run against a real shallow checkout of upstream `v0.11.0` (155 MB, the full backend and
frontend trees):

```
$ uv run python scripts/provenance_scan.py
ok: no resemblance above 75% against 1 upstream checkout(s)
```

The clean-room claim is therefore measured rather than asserted: no module in `simqx/`
resembles any upstream file above the threshold, comparing **structure** rather than
text — docstrings, comments and string contents are stripped before comparison, so
transliteration does not evade it.

Failure is demonstrated in `tests/gates/test_gates.py::test_provenance_scan_flags_a_near_identical_file`,
which plants a structurally identical file and asserts it is caught.

A scan with no upstream checkout **fails**, and this is deliberate: silence is not a
pass, and a misconfigured runner must not quietly turn the strongest control here into a
step that always succeeds.

## Check 9 — licence gate passes, and fails on a Tier C dependency

```
$ uv run python scripts/licence_gate.py
Tier A: 61   Tier B: 3
  Tier B (LGPL — must stay unmodified and replaceable): psycopg (LGPL-3.0-only)
  Tier B (LGPL — must stay unmodified and replaceable): psycopg-binary (LGPL-3.0-only)
  Tier B (LGPL — must stay unmodified and replaceable): psycopg-pool (LGPL-3.0-only)
```

64 installed distributions, every one classified, no Tier C present, and `psycopg` is
the only Tier B family — exactly what P0 §3.5 predicted it would be. `NOTICE` is
regenerated from the same metadata and CI fails when the two disagree.

Failure on `pymupdf` — the specific package P0 names — is demonstrated in
`test_licence_gate_fails_on_a_planted_prohibited_dependency`. The classifier reads a
dual "AGPL or commercial" licence as Tier C, because we hold no commercial licence.

## Check 7 — no dynamic execution of runtime-sourced code

```
$ uv run python scripts/no_exec_gate.py
ok: no dynamic execution in simqx, migrations
```

The gate rejects `exec`, `eval`, `compile` on a non-literal, `builtins.exec` reached as
an attribute, and `getattr(builtins, "eval")` — each proven by a planted case. It allows
`re.compile` on a literal pattern, because a gate that flags obviously fine code becomes
a gate people switch off.

## Check 8 — every direct dependency is imported

```
$ uv run python scripts/zero_import_gate.py
ok: every declared dependency is imported
```

`granian` is the single recorded exception, with its reason in the script: it is the
server, so it imports us.

## Naming

```
$ uv run python scripts/naming_gate.py
ok: no inherited branding on the product surface
```

Scoped per `ENGINEERING.md` §7: the code tree, migrations, configuration and deployment
assets are scanned; the four provenance and policy surfaces are exempt, because stating
a clean-room boundary requires naming what one is clean of.

## Migrations

```
$ uv run python scripts/check-heads.py
ok: one head (0002_identity)
```

CI additionally runs two concurrent upgraders against a real PostgreSQL to prove the
advisory lock serialises a cold-starting worker fleet.

## Suite

166 tests on 3.14 (one skipped: the free-threading probe, which only means something on
that build), 94 on 3.14t. The free-threading job is non-blocking per P0 §4.2 but its
result is visible, and `tests/core/test_free_threading.py` fails if any dependency
beyond the one already recorded re-enables the GIL.
