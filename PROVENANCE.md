# SIMQX Provenance Ledger

Per-subsystem record of origin, required by `ENGINEERING.md` §1 and the P0
foundation design §3.3. Every commit that adds or moves a subsystem updates this
file in the same commit.

**Origin values:**

- **Authored fresh** — written for SIMQX against behavioural requirements only.
  The requirement source is `docs/requirements/`, which contains no code, schema,
  API paths or configuration key names from any inherited codebase.
- **Refactored (owner)** — derived from source the project owner authored in SIM,
  which is the owner's own copyright, carried in and refactored onto this
  architecture. Source files are named.

No subsystem may be derived from Open WebUI, in any licence era. The CI
provenance scan enforces this independently of this ledger.

| Subsystem                        | Origin           | Source / requirement basis                    |
| -------------------------------- | ---------------- | --------------------------------------------- |
| `simqx/core` (app, env, errors, logging) | Authored fresh | `docs/requirements/p1-identity.md` §6 |
| `simqx/platform/identity` (schema, auth, permissions, grants, accounts, groups) | Authored fresh | `docs/requirements/p1-identity.md` §1–5 — entities, invariants and behaviours only; no inherited schema, column names or API paths |
| `simqx/api` (controllers, DI, guards) | Authored fresh | P1 spec §API shape; route names are SIMQX's own |
| `simqx/platform/identity/services/oidc.py` | Authored fresh | `docs/requirements/p1-identity.md` §2 (OIDC behaviours) + the OpenID Connect specification |
| `simqx/platform/identity/scim`, `simqx/api/scim.py` | Authored fresh | `docs/requirements/p1-identity.md` §5 + RFC 7643/7644. SCIM paths come from the standard — the only names SIMQX inherits, and it inherits them from a specification rather than from an implementation |
| `simqx/platform/audit`, `simqx/api/audit.py` | Authored fresh | `docs/requirements/p1-identity.md` §7 — the two-plane design and the counts-only rule are carried as requirements; the queryable table replaces the inherited log-file-only trail |
| `simqx/core/valkey.py`, `core/http.py` | Authored fresh | `docs/requirements/p2-platform.md` §2–3 (shared state, notification) and P0 §4 (one HTTP client) |
| `simqx/core/security/netloc.py`  | Authored fresh   | `docs/requirements/p2-platform.md` §4 invariant 6 — endpoint-locality classification stated as behaviour: parser agreement, embedded-address unwrapping, all-addresses-non-global, refuse-on-failure |
| `simqx/platform/tasks`, `simqx/worker.py` | Authored fresh | `docs/requirements/p2-platform.md` §3 — the queue and its declaration convention. The broker is `taskiq-redis`, a third-party package; nothing of the inherited scheduler is carried |
| `simqx/platform/events`, `simqx/api/webhooks.py` | Authored fresh | `docs/requirements/p2-platform.md` §7 — catalog, sanitizing envelope, filtered and targeted webhooks. P1's audit catalog moved here rather than being duplicated; it was authored fresh and stays so |
| `migrations`                     | Authored fresh   | P1 spec data model                             |
| CI gates (`scripts/`)            | Authored fresh   | P1 spec §CI, P8 spec D7                        |
| `crates/licence`, `crates/licence-issuer` (offline licence core + issuer CLI, Rust) | Authored fresh | `docs/superpowers/specs/2026-08-09-simqx-s0-foundation-design.md` §7.1 and INV-5; implemented per `docs/superpowers/plans/2026-08-09-s1-plan1-licence-core.md` |
| `flake.nix`, `nix/` (appliance platform, NixOS A/B image) | Authored fresh | S0 §2.5/§5.6, DR-2 |
| `crates/envelope` (generic signed-envelope wire format, Rust) | Authored fresh | S0 §7.3/INV-5 — generalised from `crates/licence`'s envelope, magic and payload type made parameters; implemented per `docs/superpowers/plans/2026-08-09-s1-plan2-appliance-image.md` |
| `crates/update` (`SQXU1` update manifest, atomic verifying stager, `simqx-stage-update`, Rust) | Authored fresh | S0 §7.3/INV-5; implemented per `docs/superpowers/plans/2026-08-09-s1-plan2-appliance-image.md` |
| `crates/update-signer` (`simqx-sign-update` CLI, Rust) | Authored fresh | S0 §7.3/INV-5; implemented per `docs/superpowers/plans/2026-08-09-s1-plan2-appliance-image.md` |

## Planned entries

Recorded ahead of implementation so the boundary is decided before code is
written, not after. Sub-projects P2–P8 fill these in as they land.

| Subsystem                            | Planned origin   | Notes                                                                                       |
| ------------------------------------ | ---------------- | ------------------------------------------------------------------------------------------- |
| `platform/storage`, `realtime`, `observability` | Authored fresh | Inherited equivalents are Open WebUI-derived. `tasks` and `events` have landed and moved to the table above |
| `platform/privacy` (POPIA redaction) | Refactored (owner) | SIM `backend/sim/utils/redact.py`, `routers/redaction.py` and their test suites — behaviour-preserving, incl. the SA gazetteer and stream-restore semantics |
| `platform/graph` (projector, queries) | Authored fresh (projector) / Refactored (owner) (query contracts) | SIM `backend/sim/graph/*` supplies the query shapes; the outbox projector is new machinery |
| `platform/inference`, `dispatch`, `hooks`, `tools`, `images` | Authored fresh | Replaces Open WebUI-derived provider routers, middleware and the `exec()` plugin loader |
| `domains/conversation`, `knowledge`  | Authored fresh   | Inherited equivalents are Open WebUI-derived                                                |
| `domains/meetings` (+ audio, speakers) | Refactored (owner) | SIM `routers/meetings.py`, `models/meetings.py`, `models/speaker_*.py`, `utils/{livekit,diarization,moss_*,meeting_merge,speaker_*,consent_notice}.py`, `services/{diarization,moss}` |
| `simate-worker`                      | Refactored (owner) | SIM `simate-agent/*`, `routers/simate.py`, `utils/simate_*.py`                             |
| `domains/sales` (+ connectors)       | Refactored (owner) | SIM `backend/sim/graph/*`, `sales_ingestion/*`, `sales_sync/*`, `sales_reports/*`, `routers/sales_*.py`, `routers/{xero,erpnext}.py`, `utils/{credential_encryption,erpnext_client}.py` |
| `domains/calendar`                   | Refactored (owner) | SIM `routers/calendar.py`, `models/calendar.py`, `utils/calendar.py`                        |
| `domains/notes`                      | Refactored (owner) | SIM `routers/notes.py`, `models/notes.py` — realtime CRDT moves to `platform/realtime`      |
| `domains/insight` (analytics, evaluations, analyze) | Refactored (owner) | SIM `routers/{evaluations,analytics,analyze}.py`, `models/evaluations.py`      |
| `domains/automations`                | Refactored (owner) | SIM `routers/automations.py`, `models/automations.py`, `utils/automations.py`                |
| Frontend (`web/`)                    | Authored fresh   | `docs/requirements/p6-frontend.md`; framework retained deliberately, no component carried    |
| Deployment (images, compose, scripts) | Authored fresh  | Rules from SIM's deployment-profile-separation and Python-3.14 migration designs (owner-authored) |
