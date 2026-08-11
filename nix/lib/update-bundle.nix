# A signed update bundle: the split store partition image, the UKI, and the SQXU1
# manifest over both. Signed at build time with the committed DEV key — the same
# key `nix/keys/dev-update.key` puts in this repo's git history, so this bundle is
# for tests and development only and MUST NOT ship. Production re-signing with a
# real production key, and the release-build assert that `verifyingKeyFile` is not
# this dev key, are deferred to S1 Plan 7's signing ceremony; scripts/release_closure.sh
# has no signing step today.
# --issued-at is pinned so the bundle is byte-reproducible.
{
  pkgs,
  rustTools,
  devKey,
}:
{
  version,
  image,
  uki,
  ukiFile,
}:
pkgs.runCommand "simqx-update-bundle-${version}" { } ''
  mkdir -p $out
  cp ${image}/simqx_${version}.store.raw $out/
  cp ${uki}/${ukiFile} $out/simqx_${version}.efi
  chmod u+w $out/*
  ${rustTools}/bin/simqx-sign-update sign \
    --key ${devKey} \
    --version ${version} \
    --dir $out \
    --out $out/manifest.sqxu \
    --issued-at 1970-01-01T00:00:00Z
''
