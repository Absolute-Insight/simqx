# Upstream fingerprint indexes

One file per upstream licence era. `scripts/provenance_scan.py` compares every module in
`simqx/` against these and fails on resemblance above 75% — the enforcement behind
`ENGINEERING.md` §1.

**These are not source.** Each index holds, per upstream file, a redacted path and a
sequence of integer symbol ids, plus one 64-bit digest per distinct normalised line. There
is no text in them, and nothing in them can be rendered back into code. That is the point:
a committed index lets the gate run with no checkout, so upstream source never has to be
present in the working tree, in this repository's history, or on a CI runner.

| File                    | Era                                    |
| ----------------------- | -------------------------------------- |
| `upstream-v0.11.0.idx`  | current                                |
| `upstream-v0.6.5.idx`   | last release before the licence change |

Both are required. §1 forbids derivation from upstream in *any* licence era, and each era
is a separate index, so the scan fails when either is missing rather than checking one and
reporting success.

## Rebuilding

Only needed to add or move an era — the indexes do not change as SIMQX changes. It takes a
checkout or an archive of that tag, on a machine where having one is acceptable:

```bash
PYTHONPATH=. python scripts/provenance_index.py \
    --reference .provenance/upstream-v0.11.0 \
    --tag upstream-v0.11.0
```

An archive works in place of a directory and is streamed, never extracted, so no upstream
file is written to disk. Output is deterministic: the same input produces identical bytes,
so a rebuild that changes the artefact means the input changed.

`scripts/provenance_index.py` carries the full rationale, including why the fingerprint
reproduces a source comparison exactly rather than approximating it.
