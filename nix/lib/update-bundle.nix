# A signed update bundle: the split store partition image, the UKI, and the SQXU1
# manifest over both. Signed at build time with the committed DEV key — release
# bundles are re-signed by scripts/release_closure.sh with the production key.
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
