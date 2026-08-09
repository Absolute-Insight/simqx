#!/usr/bin/env bash
# Reproducibility is a tested property, not a slogan (S0 §13). `nix build --rebuild`
# rebuilds a target and fails if the output differs from the store copy.
#
#   repro_check.sh --self-test          the gate must FAIL on the planted canary
#   repro_check.sh <installable>...     the gate must PASS on real targets
set -euo pipefail

if [[ "${1:-}" == "--self-test" ]]; then
  nix build .#repro-canary -L
  # Observed on this nix (Determinate Nix 3.21.9 / Nix 2.34.8) when --rebuild
  # catches the canary's non-determinism:
  #   error: derivation '/nix/store/...-simqx-repro-canary.drv' may not be
  #   deterministic: output "/nix/store/...-simqx-repro-canary" differs
  # Anchoring on that phrase (rather than any nonzero exit) keeps a transient
  # failure — disk, sandbox — from masquerading as a tripped gate.
  if output=$(nix build .#repro-canary --rebuild 2>&1); then
    echo "repro gate BROKEN: the planted non-deterministic canary passed --rebuild" >&2
    exit 1
  elif ! grep -q "may not be deterministic" <<< "$output"; then
    echo "repro gate self-test INCONCLUSIVE: --rebuild failed for an unrelated reason:" >&2
    printf '%s\n' "$output" >&2
    exit 1
  fi
  echo "repro gate self-test ok: canary tripped it"
  exit 0
fi

[[ $# -ge 1 ]] || { echo "usage: $0 --self-test | <installable>..." >&2; exit 2; }
for target in "$@"; do
  nix build "$target" -L
  nix build "$target" --rebuild -L
  echo "reproducible: $target"
done
