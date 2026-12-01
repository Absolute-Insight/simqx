# SIMQX S0 — Foundation Design (re-founded)

> **Status note (2026-12-01).** SIMQX is superseded by Meridian and this repository is
> archived; see the STATUS section of the [README](../../../README.md). Of the S1 plans
> derived from this design, plans 1 (licence core) and 2 (appliance image) landed in
> PR #3; plan 3 (TPM/FDE) was written but never started, and plans 4 to 7 were never
> written. The design was not built further than that.

**Status:** design for review
**Date:** 2026-08-09
**Supersedes:** `docs/specs/2026-07-30-simqx-foundation-design.md` (P0) and the eight
P-specs derived from it. Those documents framed SIMQX as a clean-room *reimplementation*
of an inherited fork; this document re-founds it as an independent, best-in-class design.
The clean-room provenance machinery (gates, indexes, `PROVENANCE.md` carry-in ledger)
is retired as unnecessary: nothing is carried across, so there is nothing to police.

---

## 1. Purpose and the one-line product

SIMQX is a **sealed, network-isolated AI appliance** for South African government, financial,
industrial and enterprise buyers who will not send their data — or their people's personal
information — to an LLM owned by someone else, and who fear data exfiltration more than
intrusion.

It is delivered as hardware on the client's premises, installed and configured by our
engineer, joined to the client's internal network, and permanently cut off from the
internet in both directions. The client's staff use it; it reaches the client's databases
and identity provider; nothing leaves the building.

The organising capability is **durable, reliable AI agents and agentic workflows** (R1)
that can securely work across the client's existing relational, vector and graph data
(R2), support encrypted internal messaging and calls (R3), produce analysis, forecasts and
predictive advice (R4), through an intuitive UI with professional dashboards (R5).

### 1.1 Governing rules (binding on every subsystem)

- **Rule 1 — Quality first.** Secure, high-performance, stable, scalable, enterprise-grade.
- **Rule 2 — Research-based decisions.** Every major choice evaluates the top three options
  against current evidence before deciding. Decision records in §10.
- **Rule 3 — Ten-year horizon.** Every structural choice is judged against where AI and
  agentic systems are going over the next decade, not only today's fit.
- **Rule 4 — Strict POPIA compliance.** §3 is binding, not advisory.
- **Rule 5 — Outbound is the primary threat.** Many buyers fear a leak more than a hack.
  The appliance enforces its own egress deny; it does not trust the client's firewall.

---

## 2. Deployment model (§1, sealed)

### 2.1 What is sold

Hardware + an immutable software image + an annual licence. Commissioned on-site, joined
to the client LAN, isolated from the internet.

**Network-isolated, not air-gapped.** It sits on the client's internal network, holds
credentials to the client's databases, and is therefore the **highest-value target on that
network**. The threat model (§3) starts from that fact.

### 2.2 Network posture

| Direction | Allowed |
| --- | --- |
| Internet inbound | None. No published services, no NAT, no VPN. |
| Internet outbound | None. No updates, telemetry, model downloads, DNS, OCSP or NTP to the internet. |
| LAN inbound | HTTPS/WSS from user workstations; SSH from a designated management subnet only. |
| LAN outbound | Client databases, client IdP (LDAPS/OIDC), client SMTP, syslog/SNMP/SIEM collectors, client internal NTP, client internal-PKI endpoints, client backup target (NFS/S3-compatible) — allow-listed by address, default-deny. |

**Dual-layer egress deny.** The appliance enforces host-level default-deny on all outbound
traffic, including DNS, and opens connections only to an allow-list of named internal
systems. This holds even when the client's own firewall is misconfigured, and it is
demonstrable during procurement — a commercial asset as much as a technical control.

### 2.3 Offline-environment obligations

Isolation breaks things that silently assume connectivity. Each needs a self-contained
answer, owned by S1:

- **Time.** No internet NTP. The appliance integrates with the client's internal NTP, and
  carries a hardware RTC as a floor. Certificate validity, token expiry and audit ordering
  depend on clock discipline.
- **PKI.** No OCSP/CRL reachability. A self-contained internal PKI; validation must not
  depend on reaching an external responder.
- **Vulnerability response.** No CVE feed, no auto-patching. Security maintenance is a
  scheduled physical process on signed media (§7).
- **Model delivery.** New weights arrive on signed physical media, verified offline.

### 2.4 Node topology and SKU line (re-anchored to 100–250 users)

Design centre: **100–250 named users, ~20–50 concurrent.** A "start here, grow later"
decision that right-sizes the programme and lowers market-entry price.

| SKU | Shape | For |
| --- | --- | --- |
| **SIMQX One** | Single node, one GPU | **Standard.** 100–250 users. The design centre. |
| **SIMQX Pair** | Two nodes, active/standby, synchronous Postgres replication, VIP | Premium — clients who contractually cannot tolerate downtime (banks, critical government). |
| **SIMQX Rack** | Role-separated, multi-GPU pool | Future / large clients. Designed-for, not built in v1. |

### 2.5 Base platform — NixOS, immutable A/B

Decided against Talos+Kubernetes and Flatcar/Bottlerocket (DR-2, §10). Reproducibility is
decisive: every field appliance is a small declarative diff from a pinned flake, any shipped
version rebuilds identically offline years later (bit-for-bit where nixpkgs permits —
**verified in CI, not assumed** — with the full build closure archived per release so the
rebuild needs no network). A/B updates are atomic with automatic rollback on a failed
health check.

Costs accepted: failover is built by us (Postgres replication + VRRP), not inherited from
an orchestrator — and **two-node failover requires split-brain protection**, a quorum
witness or IPMI fencing, designed in S1; synchronous replication alone is not a failover
design.

### 2.6 LAN integration

- A single virtual IP for user-facing services (stable across a Pair failover).
- A separate management subnet for SSH and the local admin console.
- Client IdP reachability (LDAPS/OIDC) and client database reachability are configured as
  named allow-list entries at commissioning, never wildcarded.
- Client NTP, PKI and SIEM/syslog endpoints integrated at commissioning.

---

## 3. Threat model and trust boundaries (S0 §2, sealed)

### 3.1 The inversion

With no internet path, the classic external attacker is largely designed out. The real
adversaries are **internal**: a malicious or compromised insider, a curious privileged user,
a poisoned document or prompt-injection payload steering an agent, physical tampering with
the box, and supply-chain compromise of what we ship. Rule 5 makes exfiltration the primary
harm even for an internal actor.

### 3.2 Trust zones

| Zone | Contains | Trust |
| --- | --- | --- |
| **Z0** | TPM + measured boot | Hardware root of trust |
| **Z1** | NixOS A/B image | Trusted iff attested by Z0 |
| **Z2** | Core services: gateway, identity & policy, orchestrator, Postgres, audit, credential vault, inference control | Trusted platform code |
| **Z3** | Agent runtime | **Semi-trusted:** our code, model-driven behaviour |
| **Z4** | Tool sandboxes (WASM components / microVM), data-fabric connectors | **Untrusted by design** |
| **Z5** | Model outputs | **Untrusted input, always** |

On the LAN: the client's IdP and databases are *authenticated peers, not trusted parties*;
workstations are untrusted; the management VLAN is gated.

**The defining boundary is Z3 → Z2 through the policy gate.** An agent never touches
Postgres, the vault, or a client database directly — every action passes through a policy
gate in Z2 that enforces the **invoking user's** authority, never the agent's own. Model
output influencing *which* gated action is requested is expected; model output *bypassing*
a gate is a critical-class bug. This closes the permission-laundering failure where an
agent's service account becomes a universal read key.

### 3.3 OWASP mapping

Mitigations map to the OWASP Top 10 for Agentic Applications 2026 (ASI01–ASI10) and the LLM
Top 10 2026 — notably ASI tool misuse, excessive agency, memory poisoning, rogue agents, and
code execution. Tool execution isolation (Wasmtime components; microVM for untrusted native
code) addresses code-execution risk; the policy gate addresses excessive agency and identity;
retrieval provenance and content classification address memory poisoning.

### 3.4 The seven security invariants (binding, testable in CI where testable at all)

- **INV-1** Model output is untrusted input. No model output reaches a database, filesystem,
  network call or shell except through a typed, policy-gated tool call.
- **INV-2** Agents act as the invoking user — never as themselves, never as root.
  Unresolvable identity ⇒ refusal, not best-effort.
- **INV-3** No plaintext client data leaves the rack, ever. The only data that crosses the
  wall is the PI-free diagnostic bundle and SIEM events (counts and metadata, not content).
- **INV-4** Every privileged action — human, agent, or engineer — produces a hash-chained
  audit record. No maintenance backdoor exists that bypasses it.
- **INV-5** All keys are TPM-rooted; disks never leave the rack readable; the signing chain
  for image/update/model/licence verifies fully offline.
- **INV-6** Z4 sandboxes get capability grants, never ambient authority — no network by
  default, no filesystem by default, time-boxed execution.
- **INV-7** Security degradation fails closed: if the policy gate, vault, or audit chain is
  unavailable, dependent actions stop rather than proceed unlogged.

Supporting controls: per-connector least-privilege database accounts scoped to the user
where the engine supports it (with the vault in Z2 sealed to TPM state); the two-person
rule for maintenance mode (client-admin approval + engineer key); LUKS full-disk
encryption with keys sealed to measured boot state, so disks are inert outside the
attested chassis.

---

## 4. POPIA posture and data governance (S0 §3, sealed)

### 4.1 Roles

The **client is the Responsible Party.** In the ordinary course we are **not an Operator**,
because we do not process their personal information: the appliance runs their models on
their data on their network, and diagnostics that leave are PI-free by construction (§8).
We become an Operator only in an exceptional deep-debug session that touches live data —
which requires explicit, written, time-boxed client authorisation under a mandate that
obliges us to act only on documented instructions, per POPIA's operator requirements.

### 4.2 Why data ownership, not redaction, is the compliance spine

The old counts-only redaction rule existed to protect data crossing a boundary. Here there
is no boundary crossing: the client owns the models, the data never leaves, and the audit
trail is deliberately **rich**, so the client can demonstrate their own compliance. Redaction
survives only in the diagnostic bundle (§8).

### 4.3 Eight conditions → product machinery

Each POPIA condition maps to a shipped capability, not a policy document:

| Condition | What the appliance provides |
| --- | --- |
| 1. Accountability | Information Officer console; every processing activity attributable (INV-2, INV-4) |
| 2. Processing limitation | Authorisation propagation — nothing readable beyond the user's own entitlement |
| 3. Purpose specification | Connectors and agents declare purpose at configuration; purpose recorded on audit events |
| 4. Further-processing limitation | Derived artifacts (embeddings, memories, fine-tunes) inherit source purpose tags |
| 5. Information quality | Correction workflow (§24) propagates to derived artifacts |
| 6. Openness | Processing register generatable from configuration — the §17 documentation, always current |
| 7. Security safeguards (§19) | §3 wholesale: encryption, TPM, policy gates, tamper-evident audit |
| 8. Data-subject participation | Request workflow: locate → export → correct → erase, across everything derived |

### 4.4 The POPIA invariants (binding)

- **PI-1 — Provenance.** Every artifact that may carry PI records source, purpose tag, and
  data-subject linkage where determinable.
- **PI-2 — Erasure is a first-class operation** (§23–25). Locate by linkage → destroy →
  write a what-and-when (not content) tombstone to audit. A deletion request reaches
  conversation history, embeddings (derived personal information), agent traces, and cached
  tool results. Backups honour it: restore replays the tombstone ledger.
- **PI-3 — Fine-tuned weights are potentially PI-bearing** (memorisation risk).
  Trained-on-PI models never leave the rack, are inventoried, and are destroyable on demand.
- **PI-4 — Retention limits (§14).** Retention schedules per data category, enforced by
  deletion — not flagged, executed. Conservative defaults; the Information Officer adjusts.
- **PI-5 — Special personal information (§26–33).** Classification at ingest flags health,
  biometrics, race, religion, criminal history for stricter handling: tighter default
  entitlements, shorter retention defaults, prominent audit. Diarization voiceprints are
  biometric PI.
- **PI-6 — Child data (§34–35)** is a deployment-level switch with its own consent posture,
  off by default.

Purpose-minimisation is structural rather than a numbered rule: tools retrieve the minimum
needed, and client databases are never bulk-copied into the appliance (§5.3).

### 4.5 Automated decision-making (§71)

The advisory/forecasting capability (R4) is bound by POPIA §71:

- **PI-71a — No solely-automated decisions with legal/similar effect.** Advisory output is
  decision-support for a human, never an autonomous determination about a data subject.
- **PI-71b — Human intervention & challenge.** A person can request human review, contest an
  output, and receive reasons.
- **PI-71c — Explainability.** The underlying logic of an advisory output is surfaced — inputs,
  retrieved evidence, and the basis of the recommendation.

### 4.6 Ten-year regulatory pre-positioning

South Africa's binding AI law today is POPIA §71; a National AI Policy is in draft with a
~2027 horizon and no risk-tier definitions yet. Designing §71 explainability, human-in-the-loop
and impact-assessment hooks in now positions SIMQX ahead of the transparency and
algorithmic-audit obligations that draft policy signals.

*Notice: this section is engineering posture, not legal advice. Contract language and final
compliance sign-off belong to a South African privacy attorney.*

---

## 5. Logical architecture (S0 §4, sealed)

### 5.1 Organising idea

Everything is a **durable agent workflow** or a **tool an agent can call**. One abstraction —
persisted steps, crash-resumable, typed tool calls authorised at the boundary — unifies chat
turns, scheduled forecasts, ETL over client databases, and media processing.

### 5.2 Services by zone (on the decided Rust stack)

| Service | Zone | Role | Stack anchor |
| --- | --- | --- | --- |
| Gateway | Z2 | TLS, session, routing, SSE/WS streaming | Axum + Tower |
| Identity & policy | Z2 | AuthN via client IdP, RBAC, the policy gate | Axum, SeaORM |
| Orchestrator | Z2 | Durable workflow engine — schedule, persist, resume, replay | Postgres-backed, ours (DR-6) |
| Agent runtime | Z3 | Plan, call tools, manage context | Rig |
| Tool host | Z4 | Execute every tool as a WASM component or microVM | Wasmtime; MCP client |
| Data fabric | Z4 | Connectors, schema introspection, safe query generation | SQLx + per-engine drivers |
| Inference | Z2/GPU | Serving + routing across local models (outputs are Z5) | Candle/ort/mistral.rs; vLLM/SGLang sidecar |
| Realtime | Z2 | E2EE messaging, SFU signalling for calls | Axum WS; SFU (S6) |
| Analytics | Z2 | Forecasting, predictive advisory | Rust numerics; Burn later |
| Experience | Z2 | UI, dashboards (browser itself is untrusted LAN) | Dioxus (web now; desktop/mobile via one codebase later) |

Zone placement *is* the security model: the agent runtime (Z3) reaches tools and client data
only through the Z2 policy gate, which stamps every action with the invoking user's
identity before it executes under Z4 confinement.

### 5.3 The single datastore

**Postgres is the only stateful component**, wearing five hats: relational truth,
`pgvector`/`pgvectorscale` retrieval, durable workflow state, transactional outbox, and the
append-only audit log. At ~tens of millions of vectors this holds comfortably (DR-4).
One datastore = one backup, one thing to replicate for a Pair, one encryption boundary, one
place erasure (PI-2) must reach. Client databases (R2) are **external systems** the data
fabric connects to, never bulk-copied in.

### 5.4 Request flow (worked example)

*"Summarise last quarter's arrears and flag the top risks."*
1. Gateway authenticates, opens an SSE stream, starts a workflow.
2. Orchestrator persists step 1 (crash resumes, not restarts).
3. Agent runtime plans: needs the arrears table (data fabric) + a forecast (analytics).
4. Each tool call passes the Z2 policy gate stamped with the user's identity before
   executing under Z4 confinement; the gate refuses anything that user could not read
   directly (INV-2).
5. Data fabric runs a scoped, read-only query as a least-privilege account for that user.
6. Inference summarises retrieved rows; analytics forecasts.
7. Tokens stream back; every step/tool/data-touch is written to the full-fidelity audit log.
8. Workflow completes; state retained per policy (PI-4), erasable on request (PI-2).

### 5.5 Deleted / deferred

- **Deleted:** message broker (outbox in Postgres), separate vector DB, control plane,
  metering pipeline, Kubernetes.
- **Deferred, cleanly:** Burn on-appliance fine-tuning (S8), the SFU for group calls (S6),
  multi-appliance scale-out (Gateway/Orchestrator concern, designed-for not built in v1).

### 5.6 Reproducibility spine

The entire service graph — crate versions, model hashes, config — is one pinned NixOS flake.
Version 2027.3 at a client site rebuilds identically years later from the archived release
closure (§2.5). This is what makes a decade of long-lived field versions (§7) survivable.

---

## 6. Hardware envelope, SKUs, 10-year view (S0 §5, sealed)

### 6.1 Standard machine (SIMQX One)

| Component | Standard | Rationale |
| --- | --- | --- |
| GPU | 1× RTX PRO 6000 Blackwell, 96 GB | 70B-class model + KV cache for ~50 concurrent (DR-5) |
| CPU | 32–64 core EPYC/Xeon | Rust services are light; headroom for pgvector + media pipelines |
| RAM | 256–512 GB | pgvectorscale serves disk-resident; warm working set wants room |
| Storage | 2–4 TB NVMe, mirrored, power-loss protected | Postgres (truth+vectors+audit), model weights, A/B partitions |
| Security | TPM 2.0 | Measured boot + FDE key release (INV-5) |
| Power | ~1.5–2 kW | Fits an ordinary 6–15 kW comms-room rack — no data-centre power negotiation |

96 GB is the deciding spec: a 70B Q4 model fits with headroom, and each concurrent user at
8K context costs 2–4 GB of KV cache. A 48 GB card fits the weights but starves the cache at
this concurrency.

### 6.2 Hardware Compatibility List (point 2)

Clients may buy their own machine to spec. The appliance ships a published HCL and runs a
**commissioning acceptance test** that refuses to install on unqualified hardware (GPU
model/VRAM, ECC RAM, TPM 2.0, NVMe with power-loss protection). Turns "bring your own box"
from an open-ended liability into a pass/fail gate.

### 6.3 Ten-year projection (Rule 3)

- **GPU is the depreciating, field-replaceable module;** a 2027 chassis takes a 2030 card.
  Model-quality growth is absorbed by GPU refresh, not redesign.
- **Inference decoupled by an OpenAI-compatible contract** (§5.2), so a 2030 serving engine
  drops in without touching agent code.
- **Burn trajectory matures into on-appliance fine-tuning** — the strongest model-ownership
  story: weights fine-tuned on data that never left the box, owned outright by the client.
- **Single-datastore bet scales by GPU/NVMe** until a client outgrows One → Pair/Rack (a
  hardware upgrade, not a rewrite).
- **NixOS reproducibility keeps a 2027 appliance buildable and patchable in 2035.**
- **Risk:** CUDA/NVIDIA lock-in. Mitigated (not eliminated) by `ort`/Candle/`wasi-nn`
  accelerator abstraction leaving an alternate-vendor path open.

---

## 7. Licensing, model ownership, updates (S0 §6–§7, sealed)

### 7.1 Offline licence

A signed licence file, **bound to the TPM** of the appliance (both TPMs of a Pair), with an
expiry. Renewed by hand on a maintenance visit — or by a signed renewal file the client
applies themselves; any delivery channel works because the file, not the channel, is trusted. **Fails soft:** warns for weeks before expiry, then a 90-day grace,
then degrades to **read-only** — never a hard stop. A licence that bricks a government system
is a reputational event; the read-only floor is permanent and deliberate.

### 7.2 Model ownership (point 4, corrected)

The client receives a **copy** of each deployed model's weights (à la a licensed copy of an
OS): theirs to keep or delete indefinitely, surviving contract termination. Mechanism:

- **Apache-2.0 / MIT models only** in the reference build → perpetual, irrevocable upstream
  licence, so the right to keep running the copy comes from upstream directly, not from us.
- **Contract wording:** "a copy of the weights licensed under the upstream Apache-2.0/MIT
  terms, perpetual and irrevocable, with model card and attribution" — not "sole property,"
  which fails legal review.
- **Genuine ownership assignment** only for models we fine-tune/train (legitimately ours to
  give).
- **Model licence gate in CI:** classifies every shipped model, fails on anything not cleanly
  permissive or carrying an acceptable-use rider. Same pattern as a dependency licence gate.
- **Apache §4 attribution** (NOTICE/LICENSE) ships alongside weights, in the build.

This is the core sales answer to "we will not send our data to someone else's LLM."

### 7.3 Updates & patches (point 6, resolved)

- **Annual release train** (SIMQX 2027, 2028, …), tied to licence renewal. Client chooses to
  take the year's release during a scheduled visit.
- **Support window N and N−2** — three concurrent field versions, bounded.
- **Security patches: free, out-of-band, non-optional** for every supported version; critical
  patches offered even to a lapsed client. Never a paid line item.
- **Migrations survive skipped years:** a client may jump 2027 → 2029 in one step. A hard
  constraint on every schema change from the first commit.

---

## 8. Health, diagnostics, supportability (S0 §8, sealed)

- **Sysadmin-first.** Health, capacity and failure surface to the client's own sysadmin via a
  local dashboard and their existing monitoring (syslog/SNMP/SMTP/SIEM). On a problem, the
  sysadmin contacts us. No remote access, no phone-home.
- **Predictive hardware alerts** (disk SMART, GPU health, thermal, RAID) so failures are
  caught before outage — critical when the fix is an engineer's site visit.
- **The PI-free signed diagnostic bundle** is the *only* artifact that leaves the site and the
  primary debugging channel. Structured, personal-data-free **by construction** (all service
  logging is structured events — named fields, counts, codes — never free text that could
  carry a name or document fragment). Signed by the appliance, encrypted to our support key,
  and transparent to the client: a manifest viewer shows the sysadmin exactly what is inside
  before anything leaves the building. The bundle carries the **NixOS closure hash**, so we
  can rebuild the client's exact system byte-for-byte in the lab and reproduce faults offline
  — remote debugging without remote access. Because it carries no PI, ordinary support does
  not make us an Operator (§4.1). The bundle generator is security-critical code, tested
  accordingly.
- **Deep-debug** touching live data is exceptional, on-site, and requires explicit written,
  time-boxed client authorisation recorded in *their* audit trail.

---

## 9. Backup, restore, disaster recovery (S0 §9, sealed)

- **Client-held recovery key; no escrow to us.** We cannot decrypt a client's data even if
  compelled — the strongest form of the Rule 5 / POPIA story, and it means a lost key is the
  client's documented responsibility.
- **Immutable backups** (append-only, ransomware-resilient) of the single Postgres datastore,
  to client-controlled storage on their network.
- **DR tiers:** SIMQX One restores from backup (RTO = replacement hardware + restore hours;
  a contract tier holds a cold spare; RPO in minutes via WAL shipping). SIMQX Pair fails
  over automatically (RPO ~0 via synchronous replication); its backups cover site loss and
  ransomware, not just hardware.
- **Scope:** Postgres with WAL archiving for point-in-time recovery, configuration, the
  model manifest, the audit chain, and — critically — **fine-tuned weights**, which exist
  nowhere else. Base model weights are excluded by default (re-deliverable from our media),
  includable where the client prefers total self-containment.
- **Erasure survives disaster:** restore replays the PI-2 tombstone ledger, so recovery can
  never resurrect data a data subject had erased.
- **Annual restore drill** at the maintenance visit — an untested backup is not a backup.

---

## 10. Decision records (Rule 2)

Each records the top-three options considered and the evidence basis. Full source links live
in the brainstorming session log.

- **DR-1 — Deployment model: sealed on-prem appliance** over (a) multi-tenant SaaS,
  (b) BYOC control/data-plane split. Buyers in scope will not host a vendor control plane or
  permit egress; the appliance also collapses the agent threat model (no exfiltration path).
- **DR-2 — Base OS: NixOS immutable A/B** over (a) Talos+Kubernetes, (b) Flatcar/Bottlerocket.
  Byte-reproducible offline rebuild is decisive for a decade of long-lived field versions;
  k8s is a large attack/ops surface on a single-app sealed box.
- **DR-3 — Language/stack: pure Rust backend + Dioxus** ("R2 chassis, R3 trajectory") over
  (a) Python-primary, (b) TypeScript-primary. Single static binary in an immutable image, ~4×
  lower memory (Rig/AutoAgents <1.1 GB vs Python >4.7 GB), compiler-enforced correctness across
  many field versions; Rust ML (speakrs, Candle, `ort`, mistral.rs) removes the former
  "Python-mandatory for media" blocker; LLM Rust-vs-Python coding-proficiency gap is
  statistically non-significant. Frontend on Dioxus for multi-surface reach (web now,
  desktop/mobile later) while avoiding Leptos pre-1.0 as the sole UI path.
- **DR-4 — Data layer: Postgres + pgvector/pgvectorscale as the single datastore** over
  (a) dedicated vector DB, (b) polyglot persistence. Matches/beats dedicated DBs under ~100M
  vectors, hybrid vector+relational in one query, StreamingDiskANN serves disk-resident
  corpora — right for a fixed-RAM appliance. SeaORM/SQLx for the ORM/query layer.
- **DR-5 — GPU: RTX PRO 6000 Blackwell 96 GB** over (a) RTX 6000 Ada 48 GB, (b) L40S 48 GB.
  96 GB covers a 70B-class model plus KV cache for ~50 concurrent; 48 GB starves the cache at
  target concurrency. ~1.5–2 kW fits an ordinary comms room.
- **DR-6 — Durable execution: Postgres-backed engine, ours (baseline)** over (a) Temporal,
  (b) Restate. No orchestration cluster on a sealed appliance; Temporal's LLM-payload history
  saturation is a known agent-workload problem; state co-located in the one datastore we
  already run. **Restate is the named fallback** (itself a single Rust binary, appliance-
  friendly) if hand-rolling proves costlier than expected — finalised in the S3 spec.
- **DR-7 — Tool isolation: WASM components (Wasmtime) + microVM for untrusted native** over
  (a) containers, (b) in-process. 2026 consensus: containers share a kernel and are not
  sufficient for LLM-generated code; WASM component model gives capability-scoped, deny-by-
  default tool execution and a 10-year-durable plugin surface (`wasi-nn` trajectory).
- **DR-8 — Tool/interop standard: MCP** (2026-07-28 spec) as the primary extension surface —
  universal adoption, LF Agentic AI Foundation governance, Rust support in Rig.

---

## 11. Programme decomposition (S1–S8)

S0 is this document. Each sub-project gets its own brainstorm → spec → plan → implementation
cycle. Every subsystem inherits the seven security invariants (§3.4) and the POPIA invariants
(§4.4–§4.5) as binding.

| | Subsystem | Covers | Requirement |
| --- | --- | --- | --- |
| **S1** | Appliance platform | Immutable NixOS A/B image, provisioning, offline time/PKI, TPM measured boot + FDE, offline licence, patch delivery, diagnostics bundle, backup/DR, HA-pair failover, HCL + acceptance test | Rules 1/5, §2/§7/§8/§9 |
| **S2** | Identity & access | LAN federation to client IdP (LDAPS/OIDC), RBAC, the policy gate, least-privilege credential vault, full-fidelity audit | Invariants 2/3/5, PI-1/6 |
| **S3** | Agent runtime | Durable workflow engine, Rig agents, WASM/microVM tool host, MCP, guardrails | **R1** |
| **S4** | Data fabric | Relational/vector/graph connectivity, schema introspection, user-scoped safe query generation | **R2** |
| **S5** | Analytics & forecasting | Predictive advisory under §71 (PI-71a–c) | **R4** |
| **S6** | Realtime collaboration | E2EE messaging, group calls, SFU | **R3** |
| **S7** | Experience | Dioxus UI, professional dashboards | **R5** |
| **S8** | Inference & model lifecycle | Serving/routing, model install + ownership + licence gate, GPU management, Burn fine-tuning trajectory | Rule 3, §7.2 |

### 11.1 Build order

- **Spine, in order:** S1 → S2 → S3. The appliance must boot securely and reproducibly, then
  authenticate and enforce the policy gate, before any agent runs.
- **S4 and S8** follow S3 (agents need tools and inference).
- **S5 and S7** can proceed once S3/S4 exist; S7 (UI) can start against mocked services early.
- **S6** is the outlier — E2EE messaging and an SFU share little with the rest and are a
  substantial product alone. **Open decision:** v1 or v2? It changes programme size by ~⅓.

### 11.2 Open items to carry forward

- **S6 scope (v1 vs v2)** — the one materially size-changing decision left.
- **S4 driver breadth** — Rust's database-driver coverage is thinner than the JVM/Python;
  research at S4 which client database engines are in-scope for v1.
- **S6 SFU** — the mature reference SFU is Go; decide at S6 whether to embed, wrap, or port.
- **S7 dashboards** — Rust/WASM has no mature charting ecosystem comparable to the TS world;
  S7 decides between building chart primitives (plotters/canvas) and wrapping a JS charting
  library behind one Dioxus component boundary. R5 must budget for this either way.
- **S4 confinement mechanism** — database connectors need native drivers; whether each runs
  as a WASM component, a microVM, or a seccomp-confined native process is decided per
  engine at S4. The Z4 requirement (confined, capability-scoped, user-identity-stamped)
  is invariant; the mechanism is not.

---

## 12. Stack contract (properties any subsystem implementation must satisfy)

Even where a subsystem revisits a tool choice, it must preserve:

1. **Single static deployable per node**, reproducible byte-for-byte from a pinned flake.
2. **Postgres as the only stateful dependency.** New persistence requires a decision record
   overturning DR-4.
3. **No egress.** No subsystem may introduce an outbound internet dependency.
4. **User identity across every trust boundary.** No subsystem may act on client data as
   itself.
5. **Confined tool execution.** No subsystem executes tool or plugin code outside Z4
   confinement (WASM component or microVM).
6. **Full-fidelity, tamper-evident audit** of every data touch.
7. **Skip-version migrations.** Schema changes must support N → N+2 upgrades.
8. **§71-safe advisory.** No subsystem emits a solely-automated decision with legal effect.

---

## 13. Risk register

| Risk | Mitigation |
| --- | --- |
| Dioxus is pre-1.0; breaking changes land in 0.x releases. | The UI is one subsystem behind a stable API contract; version pinned per release train; the R1 stack (Axum/SQLx core) does not depend on it. |
| Rust charting/dashboard ecosystem is thin (R5). | Contained to one component boundary (§11.2); wrapping a JS chart library is an accepted fallback that compromises no invariant. |
| Hand-rolled durable execution proves costlier than expected. | Restate is the named fallback (DR-6), itself a single Rust binary — an S3-scoped swap, not a redesign. |
| Rust database-driver breadth limits R2 coverage. | S4 scopes v1 engines explicitly; the connector confinement contract (§11.2) allows per-engine mechanisms including confined native drivers. |
| NVIDIA/CUDA lock-in over the 10-year horizon. | `ort`/Candle/`wasi-nn` accelerator abstraction; inference behind an OpenAI-compatible contract; GPU is a field-replaceable module. |
| NixOS discipline: reproducibility claims decay without enforcement. | CI rebuild-verification per release; full closure archived per release (§2.5); reproducibility is a tested property, not a slogan. |
| Programme size vs a solo maintainer + agents. | Strict subsystem boundaries with per-subsystem specs; S6 deferrable (~⅓ of scope); walking-skeleton sequencing ships value early; diagnosability-without-a-debugger is a design constraint everywhere. |
| On-site-only support scales linearly with fleet size. | Predictive alerts reduce emergency visits; the closure-hash bundle makes most faults lab-reproducible; annual maintenance batches planned work. |

---

## 14. Verification — S0 exit checks

S0 is verified when S1 (with the S2 walking skeleton) delivers, against checks that must
**fail on a planted violation**, not merely pass on the happy path:

1. The appliance installs from signed media on HCL hardware; the acceptance test **refuses**
   unqualified hardware (wrong GPU, no TPM, non-PLP NVMe).
2. Packet capture at the uplink during full operation shows **zero non-allow-listed egress**,
   including DNS; a deliberately planted exfiltration attempt from a tool sandbox is blocked
   and audited.
3. Measured boot holds: disks are unreadable on foreign hardware; a modified image fails
   key release.
4. An A/B update applies atomically and **rolls back automatically** on an induced health
   failure.
5. Licence lifecycle demonstrated end to end: expiry warnings → 90-day grace → read-only
   floor; a signed renewal file applies fully offline; the floor never degrades further.
6. The diagnostic bundle is generated against a **seeded dataset containing known PI** and
   verified to contain none of it; the manifest viewer shows its full contents; its closure
   hash rebuilds the image in the lab.
7. Backup and restore drill completes on scratch hardware; the PI-2 tombstone ledger is
   replayed and erased records stay erased.
8. A skip-version (N → N+2) migration succeeds on seeded data.
9. CI carries executable gates for the invariants and **each gate is demonstrated to fail**
   on a planted violation: an ungated tool call, an agent action without user identity, an
   unaudited privileged action, a Tier-C-licensed model in the manifest.
