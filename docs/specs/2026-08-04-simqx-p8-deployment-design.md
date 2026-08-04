# SIMQX P8 — Deployment, Packaging & Operations (Design Spec)

**Status:** draft for approval
**Date:** 2026-08-04
**Sub-project:** P8 of the SIMQX programme. Foundation: [2026-07-30-simqx-foundation-design.md](2026-07-30-simqx-foundation-design.md) (P0).
**Depends on:** P1–P7 (it packages them). CI foundations (provenance, licence, no-exec gates) ship in P1; P8 completes the deployment story.

---

## Goal

Images, compose topology, deployment profiles, CI/CD, offline install media,
and operations runbooks. SIMQX inherits SIM's hardest-won deployment
knowledge — profile enforcement rings, wheel provenance, sidecar discipline,
airgap completeness — and closes SIM's two real gaps: **CI never ran the
backend test suite**, and **the core product had no automated backups**.

## Clean-room note

Dockerfiles, compose files and scripts are written fresh for the SIMQX
topology (Granian, Taskiq workers, ml-worker, hooks sidecars). The _rules_
they encode come from SIM's deployment-profile-separation and Python-3.14
migration designs (owner-authored) and the P8 requirements report.

## Locked decisions

| #   | Decision             | Choice                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | Rationale                                                 |
| --- | -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| D1  | Profiles             | Three from one tree: **online**, **localnet**, **airgap** — profile baked into the image as identity, runtime value defaults to it, mismatch **refuses boot**. Three enforcement rings: (1) shape-based config locks (P1 registry lock classes; endpoint-shaped keys validated private-only under airgap; loud 409s), (2) boot audit that **deletes** violating stored rows (self-healing conversion), (3) `internal: true` network + a single edge proxy as the auditable control, plus documented DOCKER-USER egress rules                          | Report §1; the rings carry verbatim                       |
| D2  | Server               | **Granian** (ASGI), workers = cores; process supervision native — no gunicorn; io-workers (Taskiq) and the ml-worker are separate services in the same image family; sidecars per D6                                                                                                                                                                                                                                                                                                                                                                  | P0 §4.1, P2 D4                                            |
| D3  | Python               | **3.14** baked; CI also runs 3.14t (P1); inherited pins: `torch<=2.9.1` (aarch64 SIGILL above), `spacy` at the last cp314-wheel release, `av>=16` never 15.x (non-FIPS OpenSSL — guard test), audioop-lts                                                                                                                                                                                                                                                                                                                                             | SIM's completed migration; measured −7.5% median latency  |
| D4  | Image build          | Multi-stage (Node frontend → Python backend); **build-time model prefetch** (embedding, whisper, tiktoken, spaCy) into pinned cache dirs; torch-from-index first + resolver excludes (uv) so the CUDA build is never silently replaced; **wheel-provenance gate** fails the build on any sdist fallback among critical compiled deps; layer order: deps → profile ENVs → prefetch, so a profile switch re-runs only the prefetch; HF token only as BuildKit secret; post-build self-verification reads baked profile + git hash back out of the image | Report §2 incl. the 75-minute lesson                      |
| D5  | Airgap completeness  | Every runtime-fetched model is a build arg and baked; baked weights live at a path no volume mounts over; airgap env template **omits** third-party credentials (grep-gated) with HF_TOKEN declared-empty; `verify-airgap` (topology + egress probe **with a control probe**) and `verify-image` (baked profile, weights actually present, imports under `--network none`, refuses online mode) ship as first-class scripts                                                                                                                           | Report §1/§2                                              |
| D6  | Sidecars             | Single-purpose services with the P7 ML-sidecar contract: pinned _verified_ torch/transformers combo per model service, weights on volumes (baked for airgap), bearer-token auth, long healthcheck start periods, no published ports; **network-per-risk**: SSRF-capable fetchers (crawler) on their own bridge + host egress guard (systemd-persisted, 5-min drift reconcile); credential-holding services never published. Explicit **VRAM budget table** for the reference single 20 GB GPU; heavy optional services behind opt-in compose profiles | Report §4                                                 |
| D7  | CI                   | Carried gates: format/i18n `git diff --exit-code`, static a11y gate, 280 KB bundle budget, vitest; ruff; **plus (new): the full backend pytest suite runs in CI on the production interpreter — redaction invariant suites blocking**; deployment-profile guards (airgap topology, dual-language endpoint-rule shared vectors, sidecar tests, env-template grep); P1's provenance/licence/zero-import/no-exec/single-head gates; release-from-CHANGELOG; GHCR multi-arch with SBOM attestation                                                        | Fixes SIM's biggest CI gap                                |
| D8  | Migrations & workers | Alembic at startup under a Postgres advisory lock (app-specific lock id, session-level so crashes self-release), fail-fast, exactly one head; **never >1 worker without Redis** (enforced: multi-worker start without Redis refuses); nofile 65536; port-in-use refusal; strong-secret enforcement with auto-rotation; derived (never hardcoded) CUDA paths                                                                                                                                                                                           | Report §6                                                 |
| D9  | Backups              | **Closed from day one**: scheduled `pg_dump` + data-volume copy **off-volume** (Taskiq schedule + host cron fallback), retention policy, and a rehearsed restore drill documented in the runbook; backup health surfaced to the sysadmin                                                                                                                                                                                                                                                                                                              | SIM's acknowledged gap                                    |
| D10 | Host ops             | Idempotent host installer (systemd units for ordered stacks, egress-guard oneshot + reconcile timer, reverse-proxy vhosts with ordering rules, `--check` drift mode, `--uninstall`); TLS terminated by the host proxy; loopback-only publishes                                                                                                                                                                                                                                                                                                        | Report §6                                                 |
| D11 | Break-glass          | Tested lockout-recovery runbook: P1's audited sysadmin recovery-token path, IdP-down local-login re-enable procedure, secret locations — shipped as product docs, not tribal knowledge                                                                                                                                                                                                                                                                                                                                                                | Report §6 + P1 D-risk                                     |
| D12 | Security headers     | Secure cookies + HSTS, load-bearing nosniff, SAMEORIGIN framing, restrictive Permissions-Policy (camera/mic self-only), CSP **enforced with nonces from day one** (SIMQX's fresh frontend has no inline-bootstrap legacy — don't inherit report-only)                                                                                                                                                                                                                                                                                                 | Report §7, improved                                       |
| D13 | Offline media        | Bundle tool: save images (+ model volumes seeded), ship the **real** production compose + overlay + env template + SHA256SUMS + generated installer; refuses profile-mismatched images; warns loudly on empty model volumes                                                                                                                                                                                                                                                                                                                           | Report §2                                                 |
| D14 | SBOM & licences      | CycloneDX from resolved manifests + image scan; `NOTICE` regenerated per build (P1 licence gate data); SBOM published with releases                                                                                                                                                                                                                                                                                                                                                                                                                   | P0 §3.5 enforcement surface                               |
| D15 | Edge (Jetson)        | **Deferred, not designed out**: SIM continues to serve Jetson deployments; SIMQX documents the pattern (native on-device build, JetPack-matched indexes, optional Nuitka compile stage, own Python lifecycle) as a future overlay                                                                                                                                                                                                                                                                                                                     | SIMQX has no edge client yet; P0 says no cutover pressure |

## Deployment topology (reference)

```
edge proxy (only published container, loopback-bound)
  └─ granian web nodes (stateless, N)
       ├─ postgres (+pgvector)         ├─ redis
       ├─ io-workers (taskiq)          ├─ ml-worker (NER/embed/parse/STT)
       ├─ neo4j (read-model)           ├─ livekit + egress (RTC overlay)
       ├─ diarization / moss / ocr / tts sidecars (GPU, token-auth)
       ├─ hooks sidecars (per client, own images)
       ├─ simate-worker                └─ crawler (own bridge + egress guard)
```

Compose: one production file + thin per-profile overlays (airgap adds
isolation + proxy + weight paths; localnet declares profile + disables
version checks); RTC, ERPNext, image-gen, observability (LGTM) as opt-in
overlays.

## CI/CD pipeline (per change → per release)

1. PR: format gates, svelte-check, vitest, ruff, **pytest (3.14) including
   redaction/profile suites**, 3.14t suite (tracked), provenance scan,
   licence gate + NOTICE diff, zero-import gate, no-exec gate, alembic
   single-head, deployment-profile guards, a11y + bundle budget.
2. Main: version-change detection → CHANGELOG-extracted release → multi-arch
   GHCR build (SBOM attested, baked-env self-verified) → verify-image matrix
   (three profiles).
3. Release artifacts: images, SBOM, offline bundle (on demand), runbooks.

## Verification

1. Boot matrix: each profile image × each runtime profile — only matching
   pairs boot; airgap image under `--network none` serves; converted install
   self-heals violating config rows and reports them.
2. `verify-airgap` in CI: internal-network topology, egress probe fails while
   control probe succeeds, credential-absence grep.
3. Wheel-provenance gate demonstrably fails on a forced sdist; licence gate
   on a planted Tier C dep; post-build env verification on a wrong-profile
   build.
4. Multi-worker smoke: 4 Granian workers + Redis — sockets, config
   invalidation, task claims, migration lock under concurrent cold start;
   1-worker-no-Redis boots, multi-worker-no-Redis refuses.
5. Backup drill: scheduled dump runs, restore to a fresh stack passes the P1
   verification suite; drill documented and repeatable.
6. Break-glass drill: sysadmin lockout recovered via the documented path;
   recovery audited.
7. VRAM budget: reference stack loads within the 20 GB budget with margins
   recorded; optional profiles verifiably release their share.

## Risks

| Risk                                          | Mitigation                                                                                                                                           |
| --------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| Full pytest in CI is slow                     | Suite sharding + the ml-worker suites stub model weights (SIM's sidecar tests prove the pattern); redaction suites are fast (spans, not models)      |
| Enforced CSP breaks a future inline need      | Nonce plumbing designed into the shell from P6; report-only fallback is a config flag, not a rewrite                                                 |
| Three-profile release cost                    | D4 layer ordering bounds a profile switch to the prefetch layer; measured target < 15 min incremental per profile                                    |
| Neo4j + sidecars widen the ops surface vs SIM | Everything optional degrades (graph routes 503, OCR falls back native, hooks fail per policy); compose overlays keep the minimal stack at 6 services |
