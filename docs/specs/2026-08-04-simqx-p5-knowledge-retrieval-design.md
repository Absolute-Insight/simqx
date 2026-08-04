# SIMQX P5 — Knowledge & Retrieval (Design Spec)

**Status:** draft for approval
**Date:** 2026-08-04
**Sub-project:** P5 of the SIMQX programme. Foundation: [2026-07-30-simqx-foundation-design.md](2026-07-30-simqx-foundation-design.md) (P0).
**Depends on:** P1 (grants), P2 (storage, ml-worker, tasks, redaction locality service), P3 (dispatch RAG stage, task model, builtin tools). **Blocks:** P4's knowledge-attached chat features, P7 domains that ingest documents.

---

## Goal

Knowledge bases, the file ingestion pipeline, and retrieval: Docling-based
extraction, pgvector storage with native hybrid search, reranking with
relevance thresholds, web search and SSRF-safe web loading, and the RAG
integration contract the dispatcher (P3) consumes. Deliberately smaller than
SIM: **one vector store, one primary extraction stack, two or three search
providers** — behind seams that allow more.

## Clean-room note (binding)

SIM's knowledge/files/retrieval code is Open WebUI-derived → authored fresh
from the P5 requirements report. External-knowledge, external-relational-DB,
the hybrid OCR path and the sync-diff API are SIM-authored designs whose
behavior carries forward. The eleven unused vector drivers, three langchain
packages and `unstructured` are not carried (P0 §2.5, §5.4, §8).

## Locked decisions

| #   | Decision               | Choice                                                                                                                                                                                                                                                                                                                                                                                                                                              | Rationale                                                         |
| --- | ---------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| D1  | Vector store           | **pgvector only**, in the application Postgres: one chunk table, collection = column value, safe-name regex `[A-Za-z0-9_-]{1,255}`, GIN FTS index for native hybrid, optional pgcrypto at-rest encryption, configurable index method. Scale path per P0 §5.2 (pgvectorscale / VectorChord change the index, not the code). One interface, one implementation                                                                                        | P0 §5.2                                                           |
| D2  | Extraction             | **Docling service** (remote HTTP, Apache-2.0 stack incl. Granite-Docling) as the primary engine; native fallback loaders (pypdfium2 PDF text layer, CJK-aware text/CSV, HTML, DOCX, spreadsheet) for degraded operation; **auto hybrid PDF mode**: native text layer per page, vision-OCR (OpenAI-compatible endpoint, e.g. OvisOCR2-style) only for scanned pages, backend chosen by reachability probe. No pymupdf, no langchain, no unstructured | P0 §5.4 + SIM's OCR lessons                                       |
| D3  | Embeddings             | In-process sentence-transformers on the **ml-worker** (never the web process) or API engines (OpenAI-compatible/Azure); asymmetric query/content prefixes; batching with concurrency cap; engine+model stamped into chunk metadata                                                                                                                                                                                                                  | P2 D4; report §4                                                  |
| D4  | Search                 | **Native in-database hybrid only** (FTS + vector, BM25 weight 0..1, weight 1 skips query embedding), rerank stage (in-process cross-encoder on ml-worker, or external reranker service, cosine fallback), relevance threshold r drops low scorers; defaults k=3, k-rerank=3, r=0.0, weight=0.5, all per-request overridable; per-collection failure isolation                                                                                       | pgvector-only makes the in-memory BM25 tier dead code — not built |
| D5  | Web search             | One dispatch interface; first-class providers: **SearXNG** (self-hosted default, POPIA-friendly), one API engine (Tavily), DuckDuckGo (keyless fallback). Concurrent multi-query with semaphore cap, order-preserving URL dedup, allow/deny domain filters                                                                                                                                                                                          | Collapse SIM's ~30-engine roster; seam stays open                 |
| D6  | Web loading            | Safe HTTP loader (default), Playwright (remote ws endpoint), Crawl4AI (self-hosted) — all behind **one shared SSRF policy module**: validate-before-fetch, connect-time re-resolution pinning, no redirect without re-validation, content-length caps; BFS site crawl with frontier re-validation and adversarial-response guards (pages ≤500, depth ≤5)                                                                                            | Report §8; one policy, three consumers                            |
| D7  | Collections            | Central naming + access module from day one: per-KB collection (KB id), per-file (`file-` prefix), ephemeral per-user web-search, per-user memories, system KB-metadata meta-collection; prefix-based access policy with **deny-unknown-by-default**, no legacy bypass flags                                                                                                                                                                        | SIM's correct end state, without its escape hatches               |
| D8  | POPIA                  | Force-local embeddings enforced **at every embed call**; force-local OCR classified by endpoint locality (P2's hardened classifier); refusals audited (engine names + counts only); blocked egress = blocked send                                                                                                                                                                                                                                   | P0 §10 Privacy; carried verbatim                                  |
| D9  | KB model               | KB = named container with grants (read/write), nested directory tree, per-file link records; add-to-KB requires KB write **and** file read; processed-content precondition; batch add with per-file warnings; update = add-new-then-delete-old vectors (stale beats empty); reindex continues past failures                                                                                                                                         | Report §1                                                         |
| D10 | Sync API               | Manifest-based incremental folder sync (raw-bytes SHA-256 at upload, path+name diff, shallow-first directory creation, children-first cleanup) — kept as a first-class API for CLI/agent KB mirroring                                                                                                                                                                                                                                               | Report §10.10                                                     |
| D11 | External knowledge     | Read-only federated KBs over admin-managed connections (Qdrant, Milvus, pgvector), write-only credentials, field mapping with strict identifier validation and parameterized queries, query-prefix parity, per-item failure isolation, refcounted connection deletion, non-admin retrieve-test, real health probes                                                                                                                                  | SIM-authored design incl. all its audit fixes                     |
| D12 | External relational DB | Admin-managed Postgres/MySQL connections exposed as a model-pinned query tool: read-only transaction + keyword backstop (DDL always blocked), statement + socket timeouts, 200-row cap with truncation notice, credentials never returned, per-call connections                                                                                                                                                                                     | SIM-authored design, carried                                      |
| D13 | Full-context modes     | Per-item full-context flag, global full-context, and global bypass-embedding mode (extract-only, no vectors)                                                                                                                                                                                                                                                                                                                                        | Report §4/§7                                                      |

## Components

### `domains/knowledge`

- KB service (lifecycle, directories, grants via P1 service, metadata
  embedding into the meta-collection — never queryable by non-sysadmins,
  re-embed batch op), file-link service, pending-files view with SSE
  (poll with backoff, capped duration, no DB connection held across polls),
  sync-diff + cleanup endpoints, admin export (zip of extracted text),
  audit events on every mutation.
- Deletion contract: KB delete scrubs model attachments, drops the
  collection, removes meta-embedding, and (external) refcounts the
  connection; file delete unlinks everywhere, deletes vectors by file id
  **and** content hash, preserves reference-file bytes owned by other
  features.

### `domains/knowledge/ingest`

- Upload → storage (P2) → processing task (Taskiq on ml-worker): content-type
  routing (mislabeled-text sniff; audio → P7 transcription when present;
  video stored; images only when the engine can OCR; else document
  extraction), server-side re-auth before KB auto-link, status records with
  SSE stream, post-process cloud-cache cleanup.
- Loader dispatcher: engine registry keyed by (engine, extension/MIME);
  mojibake repair on all output; per-page documents from Docling page breaks.
- OCR resilience (carried verbatim): reachability probe ≠ readiness; on
  request-level OCR failure retry once with the native loader; exactly one
  loud degradation log; admin test = real one-token generation with cache
  cleared, testing values as typed before save.
- Chunking: recursive 1000/100 default; token splitter option; markdown
  header pre-split with min-size merge (forward then backward, never across
  file boundaries, same length function as the splitter); whole-text hash
  dedup with same-file reindex exception; chunk metadata (scalar-filtered
  loader meta, owner, file id, source, hash, engine+model).

### `domains/knowledge/retrieval`

- Query service: single/multi-collection, hybrid per D4, merged by content
  hash keeping best score; batched config read; central collection access
  filter on every path.
- RAG-in-chat contract (consumed by P3's dispatch stage): typed items
  (text / note / chat / url / file / KB / web-search), per-item mode
  resolution, model-generated queries (task model, schema-validated, last-
  message fallback, status event), one-turn collection dedup, sources →
  numbered-citation template (admin-editable), tool results normalized into
  the same citation shape, workspace path attachments excluded, per-item
  failure isolation (an external KB failure never zeroes the turn).
- Web search service: feature gates (global toggle + user permission +
  optional confirm-first UX), bypass-loader and bypass-embedding modes,
  ephemeral per-user collections; YouTube transcript loader routed by URL
  pattern without HTTP probing.

## Non-functional acceptance

- Web process never embeds, parses or OCRs (P2 boundary; CI-asserted).
- No DB connection held across any embed/OCR/external call.
- Ingestion of the reference corpus (mixed PDF/scan/office/CJK) completes
  with per-file status and zero event-loop stalls > 100 ms.
- Licence: Docling Apache-2.0, pypdfium2 Apache/BSD, sentence-transformers
  Apache-2.0 — no Tier C anywhere in the extraction tree (the P1 gate
  enforces).

## Verification

1. End-to-end: upload → extract (Docling) → chunk → embed → attach to KB →
   query via chat with citations; repeat with Docling down (native fallback,
   one loud log, upload still succeeds degraded).
2. Hybrid search: weight sweep 0/0.5/1 behaves per contract (1 = no query
   embedding generated); threshold drops sub-r chunks; rerank ordering
   stable; per-collection failure leaves other collections serving.
3. Access: prefix policy matrix (file-_, memories, web-search-_, meta-
   collection, unknown-name deny); add-to-KB with KB-write-but-no-file-read
   → 403; content-search of a foreign KB → 403.
4. POPIA: force-local embeddings on → cloud engine blocked at embed call
   (config unchanged), audit row counts-only; force-local OCR → cloud
   extraction refused, hybrid mode still serves via local backend.
5. SSRF corpus (P2's parser-differential + rebinding cases) against URL
   ingest, search-result loading, and crawl frontier; crawl caps hold under
   an adversarial loader returning excess documents.
6. Sync-diff: manifest round-trip produces correct add/modify/delete sets;
   cleanup deletes children-first; foreign-owned bytes survive.
7. External knowledge: mapping test-before-create, rollback on KB-create
   failure, read-only mutations rejected, retrieve-test available to
   non-admin readers, connection delete blocked while referenced.
8. External DB tool: DDL blocked always; write blocked when read-only;
   row cap + truncation notice; credentials absent from every error.

## Risks

| Risk                                                        | Mitigation                                                                                                                                 |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| Docling service throughput (~3.1 s/page CPU) on big corpora | Ingestion is queued background work on the ml-worker with progress SSE; GPU-backed vision-OCR only for scanned pages                       |
| Two search providers too few for a client                   | The dispatch seam is the contract; adding a provider is one adapter file (SIM proves the shape)                                            |
| pgvector ceiling (~10M vectors/node)                        | Documented scale path (P0 §5.2) changes the index type only; collection layout already partition-friendly                                  |
| Dropping the in-memory BM25 tier loses enriched-text recall | Native FTS documents can be enriched at index time (filename/title/breadcrumbs into the tsvector) — same recall, no whole-collection fetch |
