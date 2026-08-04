# P8 — Deployment, Packaging, CI/CD, Operations (SIM behavioral requirements)

Sources: repo root Dockerfiles/compose/scripts, `.github/workflows/`, `sim-deploy/`, `services/`,
`docs/superpowers/specs/2026-07-27-deployment-profile-separation-design.md`,
`docs/superpowers/specs/2026-07-29-python-314-migration-design.md`,
`docs/SECURITY.md`, `docs/PERFORMANCE_OPTIMIZATIONS.md`.
Requirements and behavior only — no source reproduced.

## 1. Deployment profiles (the core P8 concept)

SIM ships **three independently buildable, shippable, provable deployment profiles from one git tree**:

| Profile      | Meaning                                                         | Egress posture    | Image name                | Baked whisper |
| ------------ | --------------------------------------------------------------- | ----------------- | ------------------------- | ------------- |
| **online**   | Heavy AI on cloud APIs (OpenAI/Groq/Anthropic); light local box | Internet required | `sim` (~17.9 GB)          | `base`        |
| **localnet** | All AI local; internet still used for web search/SMTP/SSO       | Internet optional | `sim-localnet` (~23.6 GB) | `large-v3`    |
| **airgap**   | Zero egress, enforced; offline install media                    | None, provable    | `sim-airgap` (~23.6 GB)   | `large-v3`    |

Key design decisions worth preserving in SIMQX:

- **Profile is baked into the image AND asserted at runtime.** The image carries an immutable
  "baked profile" env var (its identity) and a runtime profile var defaulting to the baked value. If
  they disagree, the app **refuses to boot** (hard failure, not a warning) — this stops "just run the
  airgap image in online mode to get it working". A plain `docker run` of an airgap image is
  air-gapped by default with no operator action.
- **Three enforcement rings**, explicitly ordered by audit weight:
  1. **Config lock** (drift prevention): the DB-persisted config write path classifies keys _by
     shape_, not by a hand-maintained blocklist (~430 keys, ~120 cloud credentials — a list would rot).
     Under airgap: engine selectors (openai.enable, stt engine, web-search engine — a short stable
     list) are locked and stop resolving from DB; endpoint-shaped keys (`*_url`, `*_base_urls`) are
     not locked but **validated on write** — private addresses accepted, public refused; credentials
     are not locked (local LDAP/Authentik passwords match every "looks like a secret" rule) but
     reported at boot. Locked writes raise a typed error mapped to HTTP 409 in one handler. Two
     upstream defects were found and must not be reintroduced: the config upsert must not silently
     mutate in-memory defaults and report success for a non-persistent key, and get-all must overlay
     defaults for locked keys so converted installs don't report stale cloud rows.
  2. **Startup validation + self-healing**: boot refuses on baked/runtime mismatch, and a boot audit
     **deletes** stored config rows that violate the profile (reverting them to env defaults) rather
     than only logging — necessary because refusing future writes does nothing about rows already
     present; makes profile conversion a supported operation.
  3. **Network isolation (the auditable control)**: the airgap compose overlay puts the whole stack
     on an `internal: true` Docker network (no route out even if all app code is wrong). Because
     `internal: true` disables port publishing, a dedicated Caddy edge proxy is the _only_ container
     on a bridge network, forwarding inbound only, published loopback-only. Belt-and-braces: a
     documented host `DOCKER-USER` firewall rule dropping egress from the stack subnet.
- **Air-gapped model completeness**: every runtime-fetched model must be baked. The historical defect:
  whisper model was a runtime env over a base-only image, so the documented `large-v3` config
  downloaded on first transcription — impossible offline. Fix: whisper model is a **build arg**, so
  the weights that get used are the weights that get baked. Airgap also bakes gated pyannote
  diarization weights (needs a build-time HF token via BuildKit secret; build fails early without it),
  and sets HF-hub-offline. spaCy model for POPIA redaction is a pinned pip requirement (no runtime fetch).
- **Airgap sidecar weight location**: baked weights must live at a path (`/opt/models`) the compose
  volume does **not** mount over — a volume over `/models` hides baked weights behind an empty dir,
  failing identically to a blocked download.
- **Env-file hygiene**: per-profile env templates; the airgap template **omits** third-party
  credentials entirely (not blank) so their presence on a deployed box is itself a detectable
  violation; HF_TOKEN must be declared and empty. CI enforces this with a grep gate.
- **Overlay layering, not forks**: one 506-line/11-service production compose + thin per-profile
  overlays (airgap adds isolation + proxy, resets the app's port mapping, blanks Authentik SMTP,
  excludes SearXNG via a never-activated compose profile; localnet only declares the profile and
  disables model auto-update/version check). RTC and ERPNext remain separate overlays.

## 2. Images & build pipeline

**Main Dockerfile** (multi-stage):

- Frontend stage: Node 26 alpine, `npm ci --force`, production build; git build hash injected as env.
- Backend stage: **Python 3.14.6-slim-bookworm** (migrated from 3.11; see spec). Build args: CUDA
  on/off + CUDA version (cu128), slim mode, permission hardening, embedding model
  (default all-MiniLM-L6-v2) + auxiliary embedding model (bge-micro-v2) + optional reranker, whisper
  model, profile, tiktoken encoding, UID/GID (root default; non-root untested).
- **Model prefetch at build time** (skipped only for slim CPU builds): sentence-transformers main +
  auxiliary embedding models, faster-whisper weights, tiktoken encoding, nltk punkt — all into cache
  dirs under `/app/backend/data/cache/...` with `SENTENCE_TRANSFORMERS_HOME`/`HF_HOME`/
  `TIKTOKEN_CACHE_DIR`/`WHISPER_MODEL_DIR` pinned so first request is never a multi-GB download.
- **Dependency install discipline**: torch installed first from the PyTorch index (pinned `<=2.9.1`
  — 2.10 aarch64 wheels SIGILL on Cortex-A72), then `uv pip install -r requirements.txt --excludes
excludes.txt`. The excludes file removes exactly two packages from resolution: a declared-but-unused
  misaki extra whose transitive dep has no cp314 wheel (source build kills the image build), and torch
  (so uv doesn't silently replace the pinned CUDA build with a newer CPU wheel from PyPI — a silent
  failure where TTS/embeddings fall off the GPU). Requires uv >= 0.11.7 for the excludes flag.
- **Wheel-provenance gate**: a build step fails the image if any of ~30 critical compiled deps was
  installed from an sdist instead of a portable wheel (bare `linux_x86_64` tag vs `manylinux*`/`any`).
  Rationale: a missing cp314 wheel fails _silently_ (install succeeds, only build time changes), and
  spaCy backs the POPIA redaction control — a silent source build there is a compliance problem.
- UV link mode set to copy (prevents 0-byte corruption in QEMU arm64 cross-builds). HF token passed
  as BuildKit secret, never an ARG/ENV. Telemetry killed at build (Scarf, DNT, anonymized-telemetry
  off; Chroma telemetry ID zeroed). Optional Ollama-in-image install. Optional OpenShift permission
  hardening (group-0 ownership, SGID dirs) behind a build arg.
- Healthcheck: curl `/health` and assert `status == true` via jq.
- Entrypoint is a start script (see Ops).

**build.sh (profile-aware builder)** — behavior to replicate:

- `--profile online|localnet|airgap` selects image name + whisper model; `--diarization` also builds
  the sidecar for that profile (with the airgap weight-path switch); `--cpu-torch` drops ~6.5 GB when
  GPU work runs in sibling containers (documented trade-off).
- Refuses airgap builds without HF_TOKEN **before** the expensive layers run.
- **Disk hygiene**: BuildKit cache capped (60 GB — measured floor that keeps torch/CUDA layers warm;
  30 GB evicted them; uncapped grew past 500 GB) and a pre-build free-space check (~60 GB) that
  refuses to start rather than fail mid-build with a full disk.
- **Post-build self-verification**: reads the baked profile and build-version envs back out of the
  built image and fails on mismatch with the requested profile / git HEAD. (Vite mangles bundle
  bindings, so grepping the built assets proves nothing — env is the reliable provenance check.)
- `build-gpu.sh` retained as a deprecated shim delegating to online profile (runbook muscle memory).
- Known cost issue recorded in the spec: profile ENVs placed before the expensive RUN layers make a
  profile switch a cold ~25-min rebuild (~75 min for three profiles); fix is split install/prefetch
  layers and move profile ENVs between them. SIMQX should get this ordering right from day one.

**Verification scripts** (both must exist in SIMQX in some form):

- `verify-airgap.sh` — topology check, no image needed: resolves the airgap overlay and asserts
  invariants (internal network, only proxy on edge, app publishes nothing, SearXNG absent, diarization
  weights path correct, profile env set); live egress probe on a real internal network **with a
  control probe** so "blocked" can't pass merely because the CI runner has no internet; runs the
  profile unit tests.
- `verify-image.sh <image> <profile>` — artifact check: baked vs runtime profile, whisper model
  matches profile _and weights actually present_, spaCy + tiktoken cached; airgap additionally
  imports the app under `--network none` and asserts the image refuses to run as online.

**Packaging/distribution**:

- `pack-gpu.sh`: docker-save + gzip of the built image for rsync/USB transfer.
- `prepare-offline-bundle.sh`: full offline install media — saves SIM + Ollama (+ diarization)
  images, **seeds an Ollama model volume** (spins a throwaway container, pulls requested models,
  tars the volume), copies the real production compose + profile overlay + env template + deployment
  guide + airgap Caddyfile, writes SHA256SUMS and a generated `install.sh` (verify checksums → load
  images → restore model volume → create env from template → compose up). Refuses a bundle whose
  image's baked profile disagrees with the requested profile. Warns loudly if no models given (an
  airgap stack with an empty Ollama volume can never fill it). Lesson encoded: the script previously
  shipped a stale 2-service compose that "deployed something that was not SIM" — bundles must ship
  the real production compose.
- `Dockerfile.qa`: overlay pattern — run branch code on a proven release base when the dependency
  delta is verified tiny; must delete the base's migrations before overlaying to avoid multiple
  alembic heads.
- SBOM: `generate-sbom.sh` produces CycloneDX via Syft from **resolved manifests only** (uv pip
  compile for Python transitives + package-lock.json), or from the built Docker image for best
  license coverage; has a validate mode (format, serial, phantom local-path packages, license %).
  GHCR builds also pass `sbom: true` to buildx.

## 3. CI/CD inventory (.github/workflows)

- **frontend.yaml** (push/PR to main/dev, skips backend-only paths): npm install → `npm run format`
  → `npm run i18n:parse` → **`git diff --exit-code`** (formatting/i18n drift fails as a whitespace
  diff) → static a11y gate (every button/dialog has an accessible name, every img has alt; explicitly
  not an axe substitute) → production build → **gzipped critical-path bundle budget** (default
  280 KB, fails over) ; separate vitest job.
- **backend.yaml**: ruff `format --check` + `ruff check --select=F` (with several F-ignores) on a
  3.11/3.12/3.14 matrix. **The backend pytest suite is never run by CI** — including the POPIA
  redaction suites; running them is a local/manual obligation (documented in CLAUDE.md).
- **deployment-profiles.yaml** — the contractual-claim guard, all on plain runners (no GPU, no HF
  token, no big build; deliberate scope: cheap properties most likely broken by an ordinary edit):
  (a) air-gap topology + egress probe via verify-airgap.sh; (b) backend profile/config-lock pytest +
  frontend vitest for the same rules, plus a **cross-language shared-vector check**: the
  private/public endpoint rule is implemented in both Python and TypeScript against one shared JSON
  vector file, and CI asserts both languages agree on every vector (guards against the file being
  moved and the parametrised suites silently collapsing to zero cases); (c) diarization sidecar's own
  tests (they stub torch/pyannote so need only pytest — previously these tests ran nowhere, which is
  how a profile-dependent credential check reached main untested); (d) the airgap env-template
  credential grep (no third-party secrets; HF_TOKEN present and empty). CI installs torch from the
  CPU index _first_ because torch is pinned in the Dockerfile, not requirements.txt.
- **release.yml**: on main push, if package.json version changed — extract that version's CHANGELOG
  section, create GitHub release `vX.Y.Z`, dispatch the Docker build workflow at the tag.
- **sim-image.yml**: GHCR multi-arch (amd64+arm64) buildx publish with metadata-action tags (branch,
  tag, sha, semver, latest-on-default), GHA layer cache, SBOM attestation, HF token as secret-env.
- **docker.yaml / docker-build.yaml**: inherited upstream Open WebUI multi-variant matrix builds
  (per-arch runners, cuda/ollama/slim variants) — largely superseded by sim-image.yml for the fork.
- **release-pypi.yml**: builds the Python wheel (Node 26 + Python 3.14, `python -m build`) and
  publishes to PyPI via OIDC trusted publishing. Packaging quirk: the wheel builds from `backend/`
  while the project name stays `open-webui` though the package is `sim` — declared intentional and
  load-bearing.
- Disabled: codespell, upstream lint workflows.

## 4. Sidecar services (the pattern)

The architecture deliberately splits GPU/model workloads into single-purpose FastAPI sidecars rather
than growing the main image. Recurring pattern: own pinned torch/CUDA stack, HF weights on a named
volume (or baked for airgap), bearer-token auth between backend and service, `/health` endpoint,
docker healthcheck with a long `start_period` to cover first-boot model download, `restart:
unless-stopped`, configured in the admin UI by base-URL + shared token.

- **diarization** (pyannote): keeps torch/CUDA + gated weights out of the main image; API =
  `/health` (reports model_loaded/device) + authenticated `/diarize` (multipart audio,
  optional exact/min/max speaker counts → speaker timeline only; transcript alignment stays in the
  backend). Gated model requires accepted HF terms + read token online; airgap variant bakes weights.
  Torch 2.8/cu128, with the audio _decoder_ deliberately the CPU wheel (the CUDA build needs
  toolkit libs the torch wheel doesn't bundle and crashes at decode; decode is trivial, inference
  stays on GPU).
- **moss** (MOSS-Transcribe-Diarize): exists as a separate image purely because its verified stack
  (torch 2.9.1+cu128, transformers 5.5.4 hard-pinned for trust_remote_code model code) matches
  neither sibling; "this feature has already shipped inert twice on unverified assumptions" —
  requirement: pin the _proven_ combination per model service. One uvicorn worker on purpose (GPU is
  the bottleneck; extra workers each hold a CUDA context). 600 s healthcheck start period for cold
  weight download.
- **crawl4ai** (web crawler): SSRF containment as deployment topology — no published host port; its
  own bridge network (not the main stack network, so it can't reach postgres/redis/ollama); fixed
  subnet so host DOCKER-USER rules can deny it RFC1918 + link-local (cloud metadata) while keeping
  public egress. Docker alone can't express "internet yes, private no", so the firewall script is a
  **required** third step, with systemd units for boot persistence and a 5-minute drift-reconcile
  timer (iptables rules are kernel-memory only; a flush is silent because nothing else fails).
- **crew-service** (CrewAI research): inbound-risk mirror of crawl4ai — unauthenticated POST spends a
  privileged service-account token, so the port is simply never published (compose-network only);
  CrewAI telemetry explicitly disabled (a container holding a live credential must not phone home).
- **simate-agent** (LiveKit voice agent, Python 3.12, separate lifecycle) + **livekit/egress**
  overlay; prod reuses the main data volume for egress output (mounting a fresh volume over the
  meetings path shadows existing recordings — documented hazard).
- **ovis-ocr** (vLLM serving an OCR VLM): version pinned with a validation record (byte-identical
  output across pin bump); `--gpu-memory-utilization` floor measured and documented (below 0.20 the
  KV cache starves and the engine crash-loops); note that plain Docker restarts on exit, not
  unhealthy, so the healthcheck is observability, not self-healing — the backend's degradation path
  keeps uploads working.
- **VRAM budget**: one RTX A4500 (20 GB, no MIG, no per-container cap possible) shared by all GPU
  services; the only control is bounding each service's appetite, maintained as an explicit budget
  table in the compose file (ovis ~4 GB, simate ~4 GB, comfyui reserve, diarization ~1.5 GB, sim
  whisper-tiny ~0.5 GB, ollama bounded; measured 15.9/20.4 GB in use with nothing loaded in Ollama).
  ComfyUI only exists under an opt-in compose profile; its share returns to the pool otherwise.

## 5. Edge (Jetson) & offline

- **Dockerfile.jetson** (Orin NX/AGX, JetPack 6/L4T r36): NVIDIA L4T CUDA base so the _app's_ ML
  (embeddings, reranking, faster-whisper) uses the integrated GPU, not just Ollama; Python 3.11 via
  deadsnakes (stock JetPack is 3.10; ARM deliberately deferred from the 3.14 migration); Jetson-
  specific torch wheels from per-JetPack pip indexes (base image + index must match the device's
  JetPack — table maintained: JP6.0→r36.3/cu124, JP6.1/6.2→r36.4/cu126). **Built natively on the
  Jetson**, not cross-built (wheels are device-matched).
- **Source protection**: optional compile stage — `nuitka` (default; compiles the backend package to
  native .so in module mode preserving package layout, then deletes the .py) | `pyc` (bytecode only)
  | `none`. Migrations and `__init__.py` files stay as .py (alembic loads by file path). Explicitly
  positioned as anti-casual-copy hardening, not DRM. The compile stage shares the runtime base so the
  ABI matches.
- **pack-jetson-build.sh**: produces a single transferable build-context tarball (git-tracked source
  minus private/irrelevant dirs) with a bundled build wrapper that **auto-detects JetPack from the
  device** and picks base/index, plus a README; workflow = scp, extract, build on device.
- **jetson-setup.sh** (one-time host prep): MAXN power model + max clocks with a systemd unit to
  persist clocks across reboots (jetson_clocks is volatile), and NVIDIA container runtime config.
- **docker-compose.jetson.yaml** overlay (over the simple deploy compose): nvidia runtime for both
  app and Ollama; edge tuning — model keep-alive 30 m, one parallel request / one loaded model on
  16 GB shared memory, flash attention on, whisper on CUDA, 1 uvicorn worker default (multi-worker
  needs Redis).
- Simple-deploy compose (`docker-compose.deploy.yaml`): 2-service (ollama + sim) stack with
  production hardening flags (strong-secret enforcement, production flag, loopback bind default).
  `sim-deploy-arm64/` carries Jetson deployment/troubleshooting docs.

## 6. Ops: startup, migrations, config, backups, observability

**Startup contract** (start script + app init):

- Refuses to start if the port already has a listener (with diagnostics).
- Secret handling: if no secret env, load/generate a key file (umask 077); with
  strong-secret-enforcement on, a sub-32-char persisted key is **rotated automatically** (sessions
  invalidated) — production compose sets this.
- Derives User-Agent and CORS origin from the public URL in production mode; forwarded-allow-ips
  configurable; CUDA library path derived from the interpreter's site-packages (a hardcoded version
  path silently disabled CUDA across the 3.11→3.14 migration — derive, never hardcode).
- Optional in-container Ollama; optional Playwright browser install stamped into the data dir;
  HuggingFace-Space bootstrap path (auto-create admin). Then exec uvicorn with `UVICORN_WORKERS`
  (default 1).

**Migrations**: Alembic `upgrade head` runs at import/startup (gated by an enable flag), wrapped in a
**Postgres session-level advisory lock** with a fixed app-specific lock ID (documented to avoid
collision with Authentik, which shares the cluster). Session-level so a crashed worker auto-releases
and cannot wedge future boots; SQLite skips the lock. **Fail-fast**: a failed migration aborts
startup rather than serving requests on a half-applied schema. Multi-worker + SQLite + migrations is
a known-invalid configuration (workers race the migration); rule: never >1 worker without Redis.
Exactly one alembic head is a repo invariant (checked by a project skill). The performance-patch doc
shows the expected release shape: additive, idempotent, reversible index migrations that apply on
first boot of a new image with no manual step.

**Multi-worker enablement** (4 workers in prod on a 32-core host, deliberately not nproc since each
worker loads the model stack): only safe because every process singleton is gated — socket.io via
Redis websocket manager, migrations via the advisory lock, the scheduler via a Redis lease, startup
orphan-recovery/pip-install via startup leases, and the per-process config cache invalidated over
Redis pub/sub. Documented caveat: non-persistent config keys are per-process; with OAuth persistent
config off, an admin-UI oauth change lands on one worker only — prod avoids it by setting all oauth
values from env.

**Config/runtime performance**: config reads are cached in-process with a short TTL (env-tunable,
0 disables), invalidated on every write locally and cross-pod via Redis within the TTL; per-call
defaults applied at read time, never cached.

**Observability**: OpenTelemetry behind env flags (master enable + separate traces/metrics/logs
toggles), OTLP endpoint/service-name/insecure envs; a dev compose overlay runs a Grafana
otel-lgtm all-in-one (Grafana UI + OTLP gRPC/HTTP) with the app pointed at it. Health endpoint
filtered out of access logs. Uvicorn access logs otherwise standard.

**Production host management** (`sim-deploy/`): an idempotent `install-production.sh` makes the host
self-sufficient across reboots — installs systemd units (main stack up via compose, crawl4ai stack
ordered before it, egress-guard oneshot + reconcile timer), installs nginx vhosts (ordering-aware:
the default vhost must sort first because the first server block fixes protocol options per socket),
`--check` drift mode, `--uninstall`. WSL2 deployment note: systemd units need a Windows-side trigger
to start WSL at boot. Host nginx terminates TLS (certbot) in front of loopback-bound app ports.

**Recovery/break-glass runbook** (RECOVERY.md): SSO-only access normally (Authentik authenticates;
roles/groups live in SIM; new SSO users arrive pending); documented break-glass #1 = flip two env
values to re-enable local login form for the pinned super-admin (env is authoritative over DB config
on recreate); break-glass #2 = Authentik restart/recreate procedure; akadmin password reset command;
where secrets live. Requirement for SIMQX: an explicit, tested lockout-recovery path.

**Backups**: the only automated backup is ERPNext's (cron `bench backup` + copy **out of the Docker
volume** to a host directory — an in-volume backup only survives a bad migration, not a dropped
volume; documented restore). There is **no automated Postgres/data-volume backup for SIM itself** —
a real gap SIMQX must close (pg_dump schedule + off-volume copy + restore drill, following the
erpnext-backup pattern).

**File-descriptor limit**: the app container raises nofile to 65536 (default 1024 exhausted under
websockets + HTTP pools + uploads).

## 7. Security posture (deployment-relevant)

- **docs/SECURITY.md** is a vulnerability-intake policy, not a hardening guide: GitHub-Security-
  Advisories-only channel; strict report requirements (PoC mandatory, remediation plan required,
  default-config reproduction, CVSS accuracy, mandatory AI-use disclosure); threat-model declarations
  that matter for SIMQX's design: Tools/Functions **are** arbitrary code execution by design and the
  tools permission is documented root-equivalent (deployment must treat it accordingly); admin
  actions are in the trusted base; self-affecting issues are not vulnerabilities. Plus a
  REJECT/DISPUTED posture toward CNAs overriding vendor disposition.
- Deployment-layer hardening actually in force (production compose): secure/lax session cookies with
  HSTS (rationale: the JWT otherwise goes out on the first plaintext request before the 301);
  nosniff is load-bearing (user uploads served same-origin can otherwise be sniffed into HTML and
  executed in the app origin, bypassing DOMPurify); SAMEORIGIN framing (app frames its own previews);
  restrictive Permissions-Policy (camera/mic self-only for meetings — only allowlisted features may
  appear or the header collapses); **CSP report-only** pending nonces for the inline theme/splash
  bootstrap (enforced CSP would blank the app); loopback-only port publishing everywhere with the
  reverse proxy as the sole public entry.
- Build-chain security: HF tokens only as BuildKit secrets; telemetry disabled at build (Scarf,
  Chroma, posthog removed with chromadb, CrewAI telemetry off); SBOM generation; wheel-provenance
  gate; airgap env-template credential-absence gate; image self-verification of profile + git hash.
- Python 3.14 migration security notes to carry: `av` must never be 15.x (bundles non-FIPS OpenSSL —
  a guard test blocks it); spaCy pinned to the last cp314-wheel release because Presidio/spaCy back
  the POPIA control and a silent sdist fallback is a compliance failure.

## 8. Rebuild recommendations for SIMQX

1. **Make the profile a first-class product axis from day one**: one profile module resolved before
   all other config; baked-vs-runtime identity check; shape-based config locking at the single write
   path; boot-time self-healing reconciliation; `internal: true` + edge-proxy overlay as the
   auditable control. Ship verify-airgap + verify-image equivalents and the four cheap CI guards
   (topology, dual-language rule vectors, sidecar tests, env-template credential absence).
2. **Bake what you run**: model choice must be a build arg wherever a profile can be offline; baked
   weights must live outside any volume mount path; bundle tooling must ship the _real_ production
   compose and refuse profile-mismatched images.
3. **Order Dockerfile layers so a profile switch only re-runs the prefetch** (dep install → profile
   ENVs → model prefetch) — SIM measured ~75 min for a 3-profile release because it didn't.
4. Keep the **wheel-provenance gate**, the torch-from-index + resolver-excludes discipline, the
   build-cache cap + free-space preflight, and post-build baked-env verification (never grep bundles).
5. Keep the **sidecar pattern** with its rules: pin the verified torch/transformers combo per model
   service; volume-cached weights with long healthcheck start periods; bearer-token service auth; no
   published ports for internal services; network-per-risk-direction (dedicated bridge + host egress
   guard with boot persistence and drift reconcile for SSRF-capable fetchers; unpublished port for
   credential-holding inbound services).
6. **Fix SIM's two real CI gaps**: run the backend pytest suite (especially redaction) in CI, and
   run it on the production interpreter; keep the format/i18n `git diff --exit-code` gate, a11y gate,
   and bundle budget.
7. **Ops invariants**: migrations at startup under a Postgres advisory lock, fail-fast on error, one
   alembic head, never multi-worker without Redis; secret auto-generation with strong-secret
   rotation; port-in-use refusal; derived (never hardcoded) CUDA paths; nofile 65536.
8. **Close the backup gap**: scheduled Postgres + data-volume backups copied off-volume with a
   documented, rehearsed restore — ERPNext's script is the in-repo template; SIM core has none.
9. **Document and enforce the VRAM budget** for the single RTX A4500 (20 GB, no MIG): explicit
   per-service appetite bounds in compose comments/config, opt-in profiles for heavy optional
   services (image gen), measured floors for vLLM memory fractions.
10. Target **Python 3.14** from the start (SIM's migration is complete and benchmarked: −7.5% median
    request latency, asyncio up to −19%), inherit its pins (`torch<=2.9.1`, `spacy==3.8.13`,
    `av>=16, never 15.x`, audioop-lts) and its verification ladder (build → provenance → full suite →
    multi-worker smoke with Redis → feature smokes → benchmark). Keep Jetson on its own 3.11
    lifecycle until proven.
11. Ship the **break-glass runbook** (SSO-down local-login re-enable, IdP recovery, super-admin
    pinning) and the idempotent host installer (systemd units, ordered stacks, nginx vhosts, drift
    check) as part of the product, not tribal knowledge.
