#!/usr/bin/env bash
# The per-release closure archive (S0 §2.5): everything needed to rebuild and re-serve
# this release offline, years later, plus the manifest whose closure hash the
# diagnostics bundle (Plan 4) carries. Usage: release_closure.sh <outdir>
set -euo pipefail

outdir="${1:?usage: release_closure.sh <outdir>}"
mkdir -p "$outdir"

targets=(.#toplevel .#applianceImage .#updateBundle)
declare -A outpaths
for t in "${targets[@]}"; do
  nix build "$t" -L
  outpaths[$t]="$(nix path-info "$t")"
done

# The closure itself, as a file:// binary cache any future nix can substitute from.
nix copy --to "file://$outdir/closure" "${targets[@]}"

# The manifest: every store path + narHash in the closure, and the toplevel hash that
# names this release.
nix path-info --recursive --json "${targets[@]}" > "$outdir/closure-manifest.json"
python3 - "$outdir" <<'EOF'
import json, sys, pathlib
out = pathlib.Path(sys.argv[1])
paths = json.loads((out / "closure-manifest.json").read_text())
entries = paths if isinstance(paths, list) else list(paths.values())
print(f"closure paths: {len(entries)}")
EOF

for t in "${targets[@]}"; do
  # Completeness proof: the archived store can answer for the target on its own.
  nix path-info --store "file://$outdir/closure" "${outpaths[$t]}" > /dev/null
  echo "archived: $t -> ${outpaths[$t]}"
done

echo "release closure archived to $outdir"
echo "WARNING: archived updateBundle is DEV-signed — production re-signing happens at the Plan 7 release ceremony" >&2
