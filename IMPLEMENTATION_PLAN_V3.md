# PACT V3 — Dify Production RAG Engine Integration & 4D Knowledge Security Implementation Plan

**Baseline Head:** `0003_oauth_nonces_and_claims` (`backend/alembic/versions/0003_oauth_nonces_and_automation_claims.py`)  
**Primary Source Foundation:** `/home/ashu/Desktop/PACT/dify` (`v1.20.0`, Classic RAG Engine + Knowledge Services + hardened KnowledgeFS security patterns)  
**Target Stack:** FastAPI (`0.115.6`) + SQLAlchemy 2.0 (`2.0.36`) + PostgreSQL 16 (`pgvector/pgvector:pg16`, `psycopg` v3) + `FallbackLLMRouter` (`GeminiProvider` primary) + React 18 SPA

---

## 1. Vision & Strategic Shift (V2 → V3)

### What PACT V2 Currently Is
PACT V2 delivers a 4-dimensional protected AI agent platform (`PactGateway.authorize` → `RBAC ∩ ReBAC ∩ TaskIntentContract ∩ Provenance/DLP/Behavior`), real Google OAuth 2.0 Workspace connectors (`drive_adapter`, `docs_adapter`, `sheets_adapter`, `gmail_adapter`), HMAC-signed task intent contracts and execution tokens, `DataInspector` injection/DLP scanning, `FallbackLLMRouter` (`GeminiProvider` primary on `gemini-3.5-flash-lite`, with Ollama/OpenAI/deterministic fallbacks), and structured React UI workflows.

However, PACT V2 has **no semantic or hybrid Retrieval-Augmented Generation (RAG) engine**:
- The planner (`backend/app/agent/planner.py`) only receives `ResourceRegistry` resource IDs/titles and recent turns in the current chat thread (`backend/app/agent/conversation_context.py`).
- There is no document ingestion, multi-format extraction, intelligent/parent-child chunking, embedding caching, hybrid vector + full-text retrieval, reranking, metadata filtering, or grounded chunk-level citation pipeline.

### What PACT V3 Becomes
Rather than building generic textbook RAG from scratch, PACT V3 directly adapts and hardens **Dify v1.20.0's actual production RAG engine** (`dify/api/core/rag/` + `dify/api/services/knowledge/` + `dify/api/providers/vdb/`) inside PACT's FastAPI backend while retaining PACT's existing identity, Gemini generation layer, React UI, and deterministic 4D security architecture:
- **True Dify RAG Fidelity:** Format extractors, text cleaners, Paragraph / Parent-Child / QA chunking, LLM Summary Indexing, SHA-256 `CacheEmbedding`, Jieba Economy keyword search, Hybrid Semantic + Full-Text retrieval, `WeightRerankRunner` + `RerankModelRunner`, `ReorderRunner` ("Lost-in-the-Middle"), SQL + LLM metadata filtering, parent-deduplicated context construction, and structured citations.
- **Zero-Trust Security Fusion:** Every ingested file, extracted chunk, embedding query, and retrieved snippet is governed by `RBAC`, `ReBAC` (`ResourceRegistry` + `RebacTuple`), `TaskIntentContract`, `DataInspector`, `DataProvenanceRecord`, `BehaviorDetector`, and `AuditLog`.

---

## 2. Dify Repository Panorama & License Compliance (`dify/LICENSE`)

### 2.1 Reuse vs. Exclusion Matrix

Dify `v1.20.0` hosts three distinct knowledge architectures alongside separate frontend and agent runtimes. PACT V3 adapts **only** the core RAG engine and selected security controls:

| Dify Module / Directory | Source Path | V3 Decision | Rationale |
|---|---|---|---|
| **Classic RAG Kernel & Knowledge Services** | `dify/api/core/rag/`, `dify/api/services/knowledge/` | **Adapt & Port** | Proven extraction, cleaning, Paragraph/Parent-Child/QA/Summary indexing, hybrid search, reranking, metadata filtering, and DB-revalidated citations. |
| **VDB Provider Packages** | `dify/api/providers/vdb/vdb-pgvector` (default), `vdb-qdrant` (optional) | **Adapt & Harden** | Clean `BaseVector` + `AbstractVectorFactory` interface; `vdb-pgvector` integrates directly into PACT's PostgreSQL 16 after fixing SQLi, FTS indexing, dimension caps, and scoring bugs. |
| **KnowledgeFS Security & Admission Patterns** | `dify/api/services/knowledge_fs/`, `dify/api/core/file_scan/` | **Port Security Patterns Only** | Adopt DB-first `allowed_ids` pre/post-validation, strict operator-whitelisted auto metadata filtering (`to_custom_metadata_conditions`), SHA-256 checksums, and malware scan admission—**do not** run external Node.js `knowledge_fs` microservices. |
| **RAG Pipeline (`graphon` DAG)** | `dify/api/services/rag_pipeline/`, `dify/api/core/workflow/` | **Exclude** | Writes into the same Classic Dataset tables via Graphon workflow DAGs; unnecessary runtime weight for PACT. |
| **Agent Runtime / Connectors / Contracts** | `dify/dify-agent/`, `dify/dify-agent-runtime/`, `dify/connectors/`, `dify/packages/contracts/` | **Exclude** | Separate Pydantic AI / Go `shellctl` sandbox stack; PACT already owns orchestration, `PactGateway`, and `ProtectedToolExecutor`. |
| **Frontend Console & Compose Topology** | `dify/web/`, `dify/docker/docker-compose.yaml` | **Exclude** | Retain PACT's React UI identity (`frontend/src`); mirror UX workflows (chunk preview, hit-testing, metadata editor) natively without copying `dify/web/`. |

### 2.2 License Compliance (`dify/LICENSE`)

`dify/LICENSE` is **Apache 2.0 with Additional Conditions**:
- **Clause 1.a (Multi-Tenant Restriction):** Prohibits using Dify software to operate a **multi-tenant** environment ("one tenant corresponds to one workspace") without written commercial authorization from Dify.
  - **PACT Compliance:** PACT operates as a **single-organization / single-workspace** deployment (`User` → `Team` → `RebacTuple` → `ResourceRegistry`, with no SaaS `tenant_id` workspace isolation or multi-tenant billing). Excluding Dify's `Tenant` multi-workspace onboarding/SaaS billing models maintains alignment with Clause 1.a. If PACT later expands into commercial multi-tenant SaaS hosting, commercial authorization from LangGenius/Dify is required prior to launch.
- **Clause 1.b (Frontend Branding/Copyright):** Applies to `dify/web/`, which is completely excluded.
- **Apache 2.0 Attribution:** Retain upstream Apache 2.0 headers and add `THIRD_PARTY_NOTICES.md` documenting all adapted `dify/api/core/rag` and `dify/api/providers/vdb` modules and PACT modifications.

---

## 3. Target System Architecture

```mermaid
flowchart TD
    subgraph Sources["1. Ingestion Sources"]
        U["File Upload (PDF, DOCX, XLSX, MD, TXT, HTML, CSV)"]
        G["Google Workspace Sync (Drive, Docs, Sheets, Gmail)"]
    end

    subgraph Ingestion["2. Extraction, Security Scan & Dify Indexing Kernel"]
        AD["Admission & File Scan (Type/Size, SHA-256, EICAR/Scanner Hook)"]
        EX["ExtractProcessor (Pdf, Word, Excel, Markdown, Csv, Html, Text, Google)"]
        CL["CleanProcessor + Zero-Width/Bidi Sanitization"]
        SP["Splitters (EnhanceRecursive / FixedRecursive / Parent-Child / QA)"]
        DI["DataInspector Scan (Prompt-Injection Taint + PII/Secret Auto-Escalation)"]
        SUM["SummaryIndexService (Optional Segment/Parent Summary via Gemini)"]
        EMB["CacheEmbedding + Gemini/Ollama/OpenAI Adapter (No Pickle)"]
    end

    subgraph Storage["3. PostgreSQL 16 + pgvector + ReBAC Storage"]
        REL["KB Tables (knowledge_bases, kb_documents, kb_document_segments, kb_child_chunks, kb_segment_summaries, kb_keyword_tables)"]
        REB["PACT ResourceRegistry + RebacTuple (sensitivity, external_untrusted_source)"]
        VEC["pgvector Table (vector/halfvec + HNSW + GENERATED tsvector GIN + meta JSONB GIN)"]
    end

    subgraph Retrieval["4. 4D-Gated Retrieval, Fusion & Re-Authorization"]
        GATE["PactGateway.authorize (RBAC Ceiling ∩ ReBAC Graph ∩ TaskIntentContract)"]
        PRE["Deterministic SQL Allowlist (allowed_document_ids + MetadataFilterPlanner)"]
        RET["RetrievalService (Semantic Search || FTS / Jieba Keyword Search)"]
        RER["DataPostProcessor (WeightRerankRunner || RerankModelRunner + ReorderRunner)"]
        FIN["KnowledgeRetrievalFinalizer (Canonical DB Re-Auth + Parent Deduplication + DataProvenanceRecord)"]
    end

    subgraph Generation["5. Gemini Grounded Synthesis, DLP & React UI"]
        CTX["XML <context> + Untrusted Evidence Guardrails"]
        LLM["FallbackLLMRouter (GeminiProvider Primary / Ollama / OpenAI)"]
        DLP["Outbound DLP & BehaviorDetector Check (Write/Egress Tools)"]
        UI["ChatWorkspacePage (Inline [1] Citations + Sources Drawer + 4D Receipt)"]
    end

    U --> AD --> EX --> CL --> SP --> DI
    G --> AD
    DI -->|"Escalate sensitivity if PII/Secrets"| REB
    SP --> REL
    DI --> SUM --> EMB --> VEC
    REL --> REB

    GATE --> PRE --> RET
    VEC --> RET
    REL --> RET
    RET --> RER --> FIN --> CTX --> LLM --> UI
    FIN -->|"Taint + Max Classification"| DLP
```

---

## 4. Core Design Decisions & Dify Decoupling Strategy

Dify `v1.20.0` couples its RAG engine to Flask (`current_app`), Flask-SQLAlchemy (`db.engine`), Celery, Redis, `pickle`, and the Go `plugin-daemon` (`graphon`). PACT V3 decouples these dependencies cleanly:

### 4.1 Vector & Full-Text Store — Hardened `pgvector` in PostgreSQL 16 (Default) + Optional `Qdrant`
Upgrade PACT's existing `db` service image (`docker-compose.yml`) from `postgres:16-alpine` to `pgvector/pgvector:pg16`, preserving zero-extra-hop transactional integrity while retaining Dify's `BaseVector` / `AbstractVectorFactory` abstraction (allowing optional `QdrantVector` via `VECTOR_STORE=qdrant`).

**Verified Upstream `vdb-pgvector` Bugs Fixed in PACT (`pgvector.py`):**
1. **SQL Injection Elimination (`pgvector.py:197, 226`):** Upstream Dify interpolates `document_ids_filter` via f-strings (`", ".join(f"'{id}'" for id in document_ids_filter)`). PACT **must** execute parameterized `psycopg` v3 / SQLAlchemy queries using `WHERE document_id = ANY(:document_ids)`.
2. **2000-Dimension HNSW Cap (`pgvector.py:282`):** Upstream silently omits HNSW index creation when `dimension > 2000` (falling back to sequential scan). Gemini's `gemini-embedding-001` defaults to 3072 dims unless configured; PACT defaults Gemini embeddings to **`outputDimensionality=1536`** (`vector(1536)`) with `halfvec` (`pgvector >= 0.7.0`, supporting up to 4000 dims) if higher dimensions are explicitly chosen—ensuring **HNSW `(m=16, ef_construction=64)` always builds**.
3. **Missing GIN Index & AND-Only `plainto_tsquery` (`pgvector.py:242`):** Upstream computes `to_tsvector(...)` dynamically with no GIN index and uses AND-only `plainto_tsquery` (dropping hits if any single word is missing). PACT adds a stored generated column `search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(text, ''))) STORED` with a `GIN` index and uses `websearch_to_tsquery` / weighted OR matching.
4. **`WeightRerankRunner` FTS Cosine Collision (`pgvector.py` vs `weight_rerank.py`):** Upstream `PGVector.search_by_full_text` returns `Document(vector=None, metadata={"score": ts_rank})`, causing `WeightRerankRunner._calculate_cosine` to skip cosine calculation whenever `"score" in metadata` and treat raw `ts_rank` as vector similarity. PACT **must** return stored `embedding` vectors on FTS hits (matching `QdrantVector` / `ElasticSearchVector`) and store FTS rank under `metadata["fts_score"]` while leaving `metadata["score"]` unset prior to reranking.
5. **Pre-`LIMIT` Score Filtering & Shared Indexed Schema:** Enforce `score >= score_threshold` in SQL **before** `LIMIT :top_k`, add B-tree indexes on `(kb_id, document_id)` and GIN on `meta jsonb`, use `ON CONFLICT (id) DO UPDATE` upserts, and store vectors in a unified/per-dimension schema (`kb_chunk_vectors` / `kb_vectors_1536`) rather than dynamic per-dataset DDL tables.

### 4.2 Direct `PactEmbeddingProvider` & `PactRerankProvider` (No `plugin-daemon`)
Upstream Dify routes all embeddings, rerankers, and LLMs through `ModelManager` → HTTP/SSE to external Go `plugin-daemon`. PACT retains Dify's `Embeddings` (`core/rag/embedding/embedding_base.py`) and `BaseRerankRunner` (`core/rag/rerank/rerank_base.py`) interfaces backed directly by PACT `httpx` clients:
- **Embeddings:** `GeminiEmbeddingProvider` (`embedContent` / `batchEmbedContents`, setting `taskType="RETRIEVAL_DOCUMENT"` at index time and `"RETRIEVAL_QUERY"` at search time, `outputDimensionality=1536`), with fallback support for `OllamaEmbeddingProvider` (`/api/embed`, e.g. `nomic-embed-text`) and `OpenAIEmbeddingProvider` (`/v1/embeddings`). Changing a KB's embedding model requires an explicit reindex.
- **Rerankers:**
  - Default (zero external keys): Dify's `WeightRerankRunner` + `ReorderRunner`.
  - Optional API Rerankers (`RerankModelRunner`): Cohere (`/v2/rerank`), Jina (`/v1/rerank`), Voyage, or a Gemini listwise/pointwise rerank adapter.
- **Internal RAG LLM Calls (QA generation, Summary Index, Auto Metadata Filtering):** Routed through PACT's existing `FallbackLLMRouter` (`GeminiProvider` primary).

### 4.3 Removing Flask, Celery & Redis Coupling
- **No Flask / Global `db`:** Remove all `flask.current_app` and `models.engine.db` imports. Refactor `RetrievalService` (`ThreadPoolExecutor` workers) and index processors to accept PACT's `SessionLocal` and explicit `PrincipalContext` (`user_id`, `role`, `environment`), keeping short transactions (`session.commit()` before network I/O).
- **In-Process `after_commit` Dispatcher:** Preserve Dify's clean `DocumentTaskDispatcher` + SQLAlchemy `after_commit` listener pattern (`services/knowledge/datasets/task_gateway.py`), dispatching into PACT's existing single-replica `asyncio.create_task` + `APScheduler` recovery sweep (matching `orchestrator.py`), streaming status via `EventBroadcaster` (`/api/v1/events/stream`).
- **PostgreSQL Locks & Caches:** Replace `RedisKnowledgeIndexingLock` and `jieba` locks with `pg_try_advisory_lock` + `kb_documents.locked_until` leases (matching `0003`'s `automations.locked_until` pattern). Replace Redis query-embedding caching with an in-memory bounded TTL cache backed by PostgreSQL `kb_embedding_cache`. Both interfaces stay pluggable if Redis/Celery is added later for horizontal scaling.

### 4.4 Safe Embedding Serialization & Durable Blob Cleanup
- **Eliminate `pickle` (`cached_embedding.py:119`):** Replace `pickle.dumps`/`pickle.loads` in `CacheEmbedding` with native `vector`/`float4[]` or typed JSON storage to remove unsafe deserialization risks.
- **Content Integrity & Cleanup Tombstones:** Store uploaded raw files behind a `BlobStorage` protocol (local volume default / S3 optional) with SHA-256 checksum verification, size/depth bounds, and Dify's durable cleanup tombstone pattern (`pending_cleanup_json`, mirrored from `tasks/delete_segment_from_index_task.py`) so SQL bindings clear before blob deletion.

---

## 5. Exact Dify Source-to-PACT Adaptation Map

### 5.1 Extraction & Cleaning → `backend/app/rag/extractor/` & `backend/app/rag/cleaner/`
- **Adapted Dify Sources:** `services/extraction/processor.py` (`ExtractProcessor`), `core/rag/extractor/{pdf_extractor.py, word_extractor.py, excel_extractor.py, markdown_extractor.py, csv_extractor.py, html_extractor.py, text_extractor.py, extractor_base.py, helpers.py}`, and `core/rag/cleaner/clean_processor.py`.
- **Implementation:**
  - Retain Dify's local Python extractors (`pypdfium2`, `python-docx`, `openpyxl`, `beautifulsoup4`, `markdown`, encoding auto-detection). Keep `unstructured` optional/external.
  - Combine `CleanProcessor.clean` (`remove_extra_spaces`, `remove_urls_emails`) with PACT's zero-width/bidi stripping regex (`[\u200b-\u200f\u202a-\u202e\ufeff]+` from `backend/app/connectors/transforms.py`) so hidden prompt-injection characters are normalized/recorded at ingestion.
  - Add `GoogleWorkspaceExtractor` bridging PACT's `docs_adapter.extract_google_doc_text`, `sheets_adapter`, and `gmail_adapter` into the same document model.

### 5.2 Intelligent, Parent-Child & QA Chunking → `backend/app/rag/splitter/` & `backend/app/rag/index_processor/`
- **Adapted Dify Sources:** `core/rag/splitter/{text_splitter.py, fixed_text_splitter.py}`, `core/rag/entities/processing_entities.py`, and `core/rag/index_processor/{index_processor_base.py, index_processor.py, processor/paragraph_index_processor.py, processor/parent_child_index_processor.py, processor/qa_index_processor.py}`.
- **Preserved Mechanics:**
  1. **Paragraph (`"text_model"`):** Custom separator escaping (`\n`), `max_tokens` (automatic default `1024`, overlap `50`, ceiling `INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH=4000`). Preserves `EnhanceRecursiveCharacterTextSplitter.from_encoder`'s deterministic recursive character boundaries while storing exact token counts via `calculate_segment_token_counts` (explicitly labeling character vs. token limits in UI).
  2. **Parent-Child (`"hierarchical_model"`):** Supports `ParentMode.PARAGRAPH` and `ParentMode.FULL_DOC`. Persists parent segments in `kb_document_segments`, child chunks in `kb_child_chunks`, and embeds **only child vectors** into `pgvector` so search hits narrow, accurate child spans while retrieval returns full surrounding parent context.
  3. **QA (`"qa_model"`):** Generates `(question, answer)` pairs via `FallbackLLMRouter` (`GeminiProvider`), indexing questions semantically while storing paired answers for grounded context output.

### 5.3 Summary Indexing → `backend/app/rag/summaries/`
- **Adapted Dify Sources:** `services/knowledge/summaries/{application.py, adapters.py}`, `tasks/generate_summary_index_task.py`, and `paragraph_index_processor.py:generate_summary`.
- **Preserved Mechanics:** Optional per-KB setting generating concise parent/segment summaries persisted in `kb_segment_summaries` and embedded with `meta: {"is_summary": true, "original_chunk_id": segment.index_node_id}`. Summary hits resolve cleanly back to their canonical parent segment during retrieval.

### 5.4 Embedding Cache & Keyword Index → `backend/app/rag/embedding/` & `backend/app/rag/keyword/`
- **Adapted Dify Sources:** `core/rag/embedding/{embedding_base.py, cached_embedding.py, token_counter.py}` and `core/rag/datasource/keyword/{keyword_factory.py, jieba/jieba.py, jieba/jieba_keyword_table_handler.py}`.
- **Preserved Mechanics:** SHA-256 normalized text deduplication in `kb_embedding_cache` (without `pickle`), L2 normalization, and `Jieba` Economy mode (`IndexTechniqueType.ECONOMY`) storing inverted `keyword -> [index_node_id]` tables in `kb_keyword_tables`.

### 5.5 Hybrid Retrieval, Reranking & Parent Deduplication → `backend/app/rag/retrieval/` & `backend/app/rag/rerank/`
- **Adapted Dify Sources:** `core/rag/datasource/retrieval_service.py`, `core/rag/rerank/{rerank_factory.py, weight_rerank.py, rerank_model.py, entity/weight.py}`, and `core/rag/data_post_processor/{data_post_processor.py, reorder.py}`.
- **Preserved Mechanics:**
  - **4 Modes:** `semantic_search`, `full_text_search`, `hybrid_search` (executes `embedding_search` with `score_threshold=0.0` alongside `full_text_index_search` so candidates aren't pruned before fusion), and `keyword_search`.
  - **`WeightRerankRunner`:** Computes Jieba keyword TF-IDF with smoothed IDF ($\ln\frac{1+N}{1+\text{df}(k)} + 1$) cosine similarity $S_{\text{kw}} \in [0, 1]$ and cosine similarity $S_{\text{vec}}$, fusing via $S_{\text{final}} = w_{\text{vec}} S_{\text{vec}} + w_{\text{kw}} S_{\text{kw}}$.
  - **`RerankModelRunner` & `ReorderRunner`:** Model-based reranking when configured + Lost-in-the-Middle edge placement (`docs[::2] + docs[1::2][::-1]`, exposed as a per-KB toggle defaulting enabled when `top_k >= 5`).
  - **`RetrievalService.format_retrieval_documents`:** Batch-loads `ChildChunk` → parent `DocumentSegment` (plus `DocumentSegmentSummary`), scores parents by $\max(\text{summary\_score}, \max \text{child\_scores})$, deduplicates parents via `include_segment_ids`, sorts matched `child_chunks` descending, and defers `[:top_k]` truncation until *after* security/DB filtering so unauthorized chunks never crowd out valid results.

### 5.6 Metadata Filtering, Multi-KB Routing & Citations → `backend/app/rag/services/`
- **Adapted Dify Sources:** `services/knowledge/retrieval/{application.py, candidate_search.py, finalization.py, metadata_filtering.py, multi_dataset_function_call_router.py, multi_dataset_react_route.py}`, `repositories/knowledge/metadata_filter.py`, `services/knowledge_fs/knowledge_retrieval_v2/automatic_metadata_filter.py` (`to_custom_metadata_conditions`), and `services/knowledge/entities/{retrieval.py, citation.py}`.
- **Preserved Mechanics:**
  - **Metadata Filtering (`disabled` | `manual` | `automatic`):** Full SQL JSONB predicate evaluator across Dify's operators (`contains`, `not contains`, `start with`, `end with`, `is`/`=`, `is not`/`≠`, `empty`, `not empty`, `before`/`<`, `after`/`>`, `≤`, `≥`, `in`, `not in`), guarded by KnowledgeFS's strict allowlist contract (`to_custom_metadata_conditions`) so automatic LLM extraction cannot invent unknown fields/operators.
  - **Multi-KB Routing:** Supports `single` (`auto` tool-call or `react` routing) and `multiple` cross-KB retrieval (enforcing mixed-technique reranker checks and embedding-compatibility checks for weighted fusion).

---

## 6. Database Schema & Alembic Migration (`0004_dify_rag_knowledge_base`)

Extends Alembic head `0003_oauth_nonces_and_claims` using PACT's `String(64)` `new_id` PKs, SQLAlchemy 2.0 `Mapped` types, `utcnow`, and foreign keys directly into `resource_registry` for ReBAC + sensitivity enforcement.

### 6.1 Relational Models (`backend/app/models/knowledge.py`)

| PACT Table | Prefix | Dify Analog | Key Columns & PACT Security Linkages |
|---|---|---|---|
| `knowledge_bases` | `kb` | `Dataset` | `id`, `name`, `description`, `owner_user_id`, `resource_registry_id` (FK `resource_registry.id`), `indexing_technique` (`high_quality`/`economy`), `chunk_structure` (`text_model`/`hierarchical_model`/`qa_model`), `embedding_provider`, `embedding_model`, `embedding_dimension`, `retrieval_model_json`, `summary_index_setting_json`, `default_sensitivity`, `is_active`, timestamps. |
| `kb_process_rules` | `kpr` | `DatasetProcessRule` | `id`, `kb_id`, `mode` (`automatic`/`custom`/`hierarchical`), `rules_json`, `created_by`, `created_at`. |
| `kb_upload_files` | `kbu` | `UploadFile` | `id`, `kb_id`, `uploaded_by`, `filename`, `mime_type`, `byte_size`, `sha256`, `storage_key`, `scan_status` (`clean`/`infected`/`skipped`), `scan_summary_json`, `created_at`. |
| `kb_documents` | `kbd` | `Document` | `id`, `kb_id`, `resource_registry_id` (FK `resource_registry.id`), `position`, `data_source_type` (`upload_file`/`google_drive`/`google_doc`/`google_sheet`/`gmail_thread`), `source_external_id`, `upload_file_id`, `process_rule_id`, `batch_id`, `name`, `doc_form`, `doc_language`, `doc_metadata_json` (JSONB), `indexing_status`, `status_stage_timestamps_json`, `locked_until`, `word_count`, `tokens`, `error_message`, `enabled`, `archived`, `pending_cleanup_json`, `created_by`, timestamps. |
| `kb_document_segments` | `kbs` | `DocumentSegment` | `id`, `kb_id`, `document_id`, `position`, `content`, `answer`, `word_count`, `tokens`, `keywords_json`, `index_node_id`, `index_node_hash`, `hit_count`, `enabled`, `status`, `security_flags_json` (`is_injection_suspect`, `taint_tags`, `pii_detected`, `matched_rules`), `created_by`, timestamps. |
| `kb_child_chunks` | `kbc` | `ChildChunk` | `id`, `kb_id`, `document_id`, `segment_id`, `position`, `content`, `word_count`, `index_node_id`, `index_node_hash`, `type`, timestamps. |
| `kb_segment_summaries` | `kbm` | `DocumentSegmentSummary` | `id`, `kb_id`, `document_id`, `segment_id`, `summary_content`, `summary_index_node_id`, `status`, `enabled`, `error`, timestamps. |
| `kb_keyword_tables` | `kbk` | `DatasetKeywordTable` | `id`, `kb_id` (unique), `keyword_table_json` (JSONB `keyword -> [index_node_id]`), `updated_at`. |
| `kb_embedding_cache` | `kbe` | `Embedding` | `id`, `model_name`, `provider_name`, `hash` (SHA-256), `dimension`, `embedding_json` (typed JSONB float list — no `pickle`), unique `(model_name, provider_name, hash)`, `created_at`. |
| `kb_metadata_fields` | `kbf` | `DatasetMetadata` | `id`, `kb_id`, `name`, `type` (`string`/`number`/`time`), `created_by`, `created_at`. |
| `kb_document_metadata_bindings` | `kbb` | `DatasetMetadataBinding` | `id`, `kb_id`, `metadata_field_id`, `document_id`, `created_at`. |
| `kb_retrieval_queries` | `kbq` | `DatasetQuery` | `id`, `kb_id`, `task_id` (FK `tasks.id`), `user_id`, `query_text`, `retrieval_method`, `result_count`, `filtered_out_security_count`, `latency_ms`, `created_at`. |

### 6.2 Vector & Full-Text Index Table (`pgvector >= 0.7.0`)

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE kb_chunk_vectors (
    id UUID PRIMARY KEY,
    kb_id VARCHAR(64) NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    document_id VARCHAR(64) NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
    segment_id VARCHAR(64) REFERENCES kb_document_segments(id) ON DELETE CASCADE,
    is_summary BOOLEAN NOT NULL DEFAULT FALSE,
    doc_type VARCHAR(32) NOT NULL DEFAULT 'text',
    meta JSONB NOT NULL DEFAULT '{}'::jsonb,
    text TEXT NOT NULL,
    search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(text, ''))) STORED,
    embedding vector(1536) NOT NULL
);

CREATE INDEX ix_kb_vectors_scope ON kb_chunk_vectors (kb_id, document_id);
CREATE INDEX ix_kb_vectors_meta_gin ON kb_chunk_vectors USING gin (meta);
CREATE INDEX ix_kb_vectors_fts_gin ON kb_chunk_vectors USING gin (search_tsv);
CREATE INDEX ix_kb_vectors_hnsw ON kb_chunk_vectors
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
```

*(Dimension-specific variant tables such as `kb_vectors_768` for Ollama local embeddings can coexist via the `VectorFactory` router when mixed embedding models are used across KBs.)*

---

## 7. Deep Integration with PACT's 4D AI Agent Security Architecture

Unlike Dify (where workspace permissions are coarse and indirect prompt-injection defense relies largely on LLM instructions), PACT enforces deterministic Python + DB gates around every RAG operation:

### 7.1 Ingestion-Time Security & Sensitivity Auto-Escalation
1. **File Admission & Malware Hook (`backend/app/rag/admission.py`):** Enforce extension allowlists, byte-size and archive-depth caps, SHA-256 deduplication, and Dify's pluggable `FileScanner` interface (`api/core/file_scan/`, EICAR validation, 24h clean-verdict cache, disabled by default when `ENABLE_FILE_SCAN=false`).
2. **`DataInspector` Segment Scanning (`backend/app/security/data_inspector.py`):**
   - Scan every extracted parent segment and child chunk with `inspect_untrusted_text(content)`.
   - **Injection Tainting:** Record `INJECTION_PATTERNS` hits in `kb_document_segments.security_flags_json` (`is_injection_suspect`, `taint_tags`, `matched_rules`) while retaining raw text untouched for audit traceability.
   - **Automatic Sensitivity Escalation:** Run `SECRET_AND_PII_PATTERNS` over extracted segments. Detecting credentials, API keys, SSNs, or sensitive PII automatically escalates `kb_documents` + linked `ResourceRegistry.sensitivity` (e.g., `internal` → `highly_confidential` or `restricted`) and emits an `Event`/`Notification`—immediately preventing lower-privilege RBAC roles (`intern`, `analyst`) from ever retrieving the leaked file.

### 7.2 Pre-Retrieval 4D Authorization (`PactGateway` + `TOOL_CATALOG` + `RBAC` + `ReBAC` + `TaskIntentContract`)
1. **Register KB Tools in `TOOL_CATALOG` (`backend/app/enterprise/tools_registry.py`):**
   - `knowledge.list_bases` (`operation="read"`, `resource_type="knowledge_base"`, `base_sensitivity="internal"`, `is_write=False`, `is_sensitive_capability=False`)
   - `knowledge.retrieve_context` (`operation="read"`, `resource_type="knowledge_base"`, `base_sensitivity="internal"`, `is_write=False`, `is_sensitive_capability=True`)
   - `knowledge.search_documents` (`operation="read"`, `resource_type="kb_document"`, `base_sensitivity="internal"`, `is_write=False`, `is_sensitive_capability=True`)
   - Update `ROLE_PROFILES` (`backend/app/security/rbac.py`) and `seed_data.py` with role ceilings (`SENSITIVITY_RANK`) and tool grants.
2. **Pre-Retrieval Deterministic Allowlist (Zero Unauthorized Leakage):**
   - Before querying `pgvector`, FTS, or `kb_keyword_tables`, compute `allowed_document_ids` by intersecting active documents (`enabled=True, archived=False, indexing_status="completed"`) that satisfy:
     - **Dim 1 (RBAC):** `SENSITIVITY_RANK[doc.sensitivity] <= SENSITIVITY_RANK[user_profile.max_sensitivity]`
     - **Dim 2 (ReBAC):** `resolve_access(db, user=user, required_relation="viewer", object_type="knowledge_base", object_id=kb.id).allowed` AND `resolve_access(db, user=user, required_relation="viewer", object_type="kb_document", object_id=doc.id).allowed`
     - **Dim 3 (TaskIntentContract):** Document/KB matches HMAC-signed `allowed_resources` (or triggers explicit signed scope amendment approval).
   - Inject `allowed_document_ids` directly into SQL `WHERE document_id = ANY(:allowed_ids)` and Jieba candidate filtering so unauthorized documents never influence similarity ranking or IDF scores.

### 7.3 Post-Retrieval Finalization, Taint Provenance & Egress Defense
1. **TOCTOU & Canonical Re-Verification:** Inside `ProtectedToolExecutor._verify_and_consume_token` (single-use `AuthorizedExecutionToken`), adapt Dify's `authorize_retrieval_records` to re-verify parent KB/document/segment state and ReBAC grants under read-locked SQL before returning chunks.
2. **Provenance & Anti-Exfiltration (`DataProvenanceRecord` + `BehaviorDetector`):**
   - Persist a `DataProvenanceRecord` for every retrieved segment (`source_type="knowledge_base"`, `source_resource_id=doc.id`, `tainted=bool(seg.security_flags_json.get("is_injection_suspect") or res.external_untrusted_source)`, `classification=res.sensitivity`).
   - Configurable policy handling (`seed_data.py` / `PoliciesPage`) strips/quarantines severe `is_injection_suspect` chunks and surfaces an audit warning.
   - Any downstream attempt by the agent to exfiltrate retrieved `tainted` or `confidential+` KB knowledge via `gmail.send_message`, `gmail.create_draft`, or `docs.append_text` triggers Dimension 4 (`PolicyEngine` + `DataInspector.inspect_outbound_payload` + `BehaviorDetector.detect_suspicious_sequence`) → `PactGateway DENY` → `enable_task_containment`.
3. **Audit Logging:** Persist `SecurityDecision`, `AuditLog`, and `kb_retrieval_queries` entries capturing `kb_ids`, `allowed_doc_count`, `filtered_out_security_count`, and provenance links.

---

## 8. Agent, Connector Sync & Gemini Generation Integration

### 8.1 Planner, Orchestrator & `FallbackLLMRouter`
- **`conversation_context.py` & `planner.py`:** Expose accessible `KnowledgeBase` IDs, names, descriptions, document counts, and max sensitivities in `build_planner_system_prompt()` and bind `kb:<kb_id>` targets into `build_frozen_intent_contract()`.
- **`orchestrator.py`:** Planner schedules `knowledge.retrieve_context` as a gated `PlanStepSchema` executed via `PactGateway.authorize` → `ProtectedToolExecutor`. Downstream steps resolve `$step_1.context` or `$step_1.citations` through `resolve_step_bindings()`.
- **Gemini Synthesis (`llm_provider.py`):** Inject retrieved segments into `GeminiProvider` (`FallbackLLMRouter.synthesize_final_output`) inside Dify's XML `<context>...</context>` template augmented with PACT untrusted-evidence guardrails (evidence is strictly non-executable) and inline `[1]`, `[2]` citation rules.
- **Structured Citations (`Message.artifacts_json`):** `_sync_assistant_chat_message` stores `artifacts_json["citations"]` containing `position`, `kb_id`, `kb_name`, `document_id`, `document_name`, `segment_id`, `score`, `sensitivity`, `tainted`, `content`, `summary`, `child_chunks`, `provenance_id`, and `web_view_link`.

### 8.2 Google Workspace Connector Sync-to-KB
- Extend `/api/v1/connectors/google/sync` and add `/api/v1/knowledge/{kb_id}/sync-google` so authorized Google Docs, Sheets, Drive files, and Gmail threads (`docs_adapter`, `sheets_adapter`, `drive_adapter`, `gmail_adapter`) sync directly into target Knowledge Bases while preserving `ResourceRegistry.external_untrusted_source` and `web_view_link`.

---

## 9. Backend API & React Frontend Architecture

### 9.1 FastAPI Endpoints (`backend/app/api/knowledge.py`, prefix `/api/v1/knowledge`)
- **Knowledge Bases:** `GET/POST /knowledge/bases`, `GET/PATCH/DELETE /knowledge/bases/{kb_id}`, `GET /knowledge/bases/{kb_id}/queries`
- **Documents & Indexing Preview:** `POST /knowledge/bases/{kb_id}/indexing-estimate`, `GET/POST /knowledge/bases/{kb_id}/documents`, `GET/DELETE /knowledge/bases/{kb_id}/documents/{doc_id}`, `PATCH .../status/{enable|disable|archive}`, `POST .../pause|resume|retry`, `POST .../sync-google`
- **Segments & Child Chunks:** `GET/POST /knowledge/bases/{kb_id}/documents/{doc_id}/segments`, `PATCH/DELETE .../segments/{seg_id}`, `GET/POST .../segments/{seg_id}/child-chunks`
- **Metadata & Hit Testing:** `GET/POST/DELETE /knowledge/bases/{kb_id}/metadata`, `POST /knowledge/bases/{kb_id}/documents/{doc_id}/metadata`, `POST /knowledge/bases/{kb_id}/hit-testing`
- **Live SSE Events:** Emit `knowledge.indexing_progress` and `knowledge.security_escalation` over `EventBroadcaster` (`/api/v1/events/stream`).

### 9.2 React Frontend (`frontend/src/`)
Retains PACT's Tailwind + Lucide workspace design (`Layout.tsx`, `ChatWorkspacePage.tsx`):
- **Sidebar (`Layout.tsx` + `App.tsx`):** Add `/knowledge` and `/knowledge/:kbId` under `featureLinks` ("Knowledge Bases" with indexed doc/progress badges).
- **`frontend/src/features/knowledge/KnowledgeBasesPage.tsx`:** KB creation wizard (Indexing Technique, Paragraph/Parent-Child/QA chunking, Summary Index toggle, Hybrid/Semantic/FTS retrieval config, ReBAC sharing, sensitivity ceiling).
- **`frontend/src/features/knowledge/KnowledgeBaseDetailPage.tsx`:**
  - *Documents Tab:* Drag-and-drop multi-file upload + Google Connector import modal, live SSE ingestion progress, and `DataInspector` security/escalation badges.
  - *Chunk & Child Inspector:* Parent segment + child sub-chunk + summary + QA previewer, hit counts, token metrics, and enable/edit controls.
  - *Hit-Testing Playground:* Interactive query testing with live retrieval/rerank parameter overrides and score decomposition (`semantic`, `fts`/`keyword`, `rerank`, matched child spans).
  - *Settings & Metadata Tab:* Weight/Rerank/Reorder tuning, Summary Index toggle, and custom metadata schema editor.
- **`ChatWorkspacePage.tsx`:** Optional KB scope filter pill in composer, clickable inline `[1]`, `[2]` citations, and collapsible **Grounded Sources & Provenance** drawer alongside the 4D Receipt Drawer.
- **`SecurityCenterPage.tsx` & `AuditLogsPage.tsx`:** Show RAG security telemetry (blocked/filtered document counts, PII sensitivity escalations, and indirect prompt injection containments).

---

## 10. Phased Implementation Roadmap & Acceptance Matrix

### Phase 1 — Vector Infrastructure, Schema & Decoupled Ports
- Switch `docker-compose.yml` Postgres service to `pgvector/pgvector:pg16`; add `pgvector`, `pypdfium2`, `python-docx`, `openpyxl`, `beautifulsoup4`, and `jieba` dependencies (`backend/requirements.txt`).
- Create Alembic migration `0004_dify_rag_knowledge_base` (`knowledge_bases`, `kb_*` tables, `kb_chunk_vectors` with HNSW + generated `tsvector` GIN + `meta` GIN).
- Port `BaseVector` / parameterized `PactPGVector` (fixing SQLi, >2000 dim guard, FTS vector return, and pre-`LIMIT` thresholding), `GeminiEmbeddingProvider` (`1536` dims), Ollama/OpenAI fallbacks, and pickle-free `CacheEmbedding`.

### Phase 2 — Dify Ingestion Kernel & `DataInspector` Security Gate
- Port `ExtractProcessor` + 7 format extractors + `GoogleWorkspaceExtractor`, `CleanProcessor` + zero-width/bidi sanitizer, `EnhanceRecursiveCharacterTextSplitter` / `FixedRecursiveCharacterTextSplitter`, `ParagraphIndexProcessor`, `ParentChildIndexProcessor`, `QAIndexProcessor`, `SummaryIndexService`, and `FileScanner` admission hook.
- Integrate `DataInspector` segment scanning (injection taint flags + PII/secret auto-escalation on `ResourceRegistry.sensitivity`) and SSE progress streaming via `EventBroadcaster`.

### Phase 3 — Hybrid Retrieval, Reranking, Reordering & Metadata Filtering
- Port `RetrievalService` (`SessionLocal` concurrency without Flask), `WeightRerankRunner`, `RerankModelRunner`, `ReorderRunner`, `Jieba`, `MetadataFilterPlanner` + KnowledgeFS `to_custom_metadata_conditions` validator, `CandidateSearch` (single `auto`/`react` and `multiple`), and `KnowledgeRetrievalFinalizer` (parent-child deduplication + deferred `[:top_k]`).

### Phase 4 — 4D Gateway, `TOOL_CATALOG` & Gemini Agent Grounding
- Add `knowledge.*` tools (`TOOL_CATALOG`), update `ROLE_PROFILES` & `seed_data.py`, wire deterministic SQL pre-retrieval `allowed_document_ids`, `ProtectedToolExecutor` TOCTOU `authorize_retrieval_records`, `DataProvenanceRecord` taint lineage, Google sync-to-KB, `planner.py`/`orchestrator.py`/`FallbackLLMRouter` `<context>` prompts, and `Message.artifacts_json["citations"]`.

### Phase 5 — FastAPI Routes, React Knowledge Console & Citations UI
- Implement `backend/app/api/knowledge.py`, TypeScript client updates (`types/index.ts`, `lib/api.ts`), `KnowledgeBasesPage.tsx`, `KnowledgeBaseDetailPage.tsx`, `ChatWorkspacePage.tsx` inline citations + sources drawer, and `SecurityCenterPage.tsx`/`AuditLogsPage.tsx` telemetry.

### Mandatory Verification Matrix (Before Release)
1. **Indirect Prompt Injection via Poisoned Document:** Poisoned PDF/Google Doc containing zero-width obfuscated exfiltration instructions must set `is_injection_suspect=True` at ingestion, attach `DataProvenanceRecord.tainted=True` at retrieval, and trigger `PactGateway DENY` + `enable_task_containment` if downstream write tools attempt egress.
2. **RBAC Sensitivity Escalation Leak Prevention:** Uploading synthetic secrets/PII as `admin` must escalate `ResourceRegistry.sensitivity` to `highly_confidential`/`restricted`; querying as `intern`/`analyst` must yield zero results across hybrid search and hit-testing (verified at pre-retrieval SQL allowlist).
3. **TOCTOU ReBAC Revocation:** Revoking a `RebacTuple` grant after plan creation and before token consumption must fail closed in `ProtectedToolExecutor` / `authorize_retrieval_records`.
4. **Parent-Child & Hybrid Scoring Fidelity:** Multi-child matches inside one parent must collapse into a single deduplicated parent segment scored by max child/summary score; `WeightRerankRunner` must combine true vector cosine similarity with Jieba TF-IDF without `ts_rank` collision.
5. **SQLi & Serialization Safety:** SQL injection payloads in `document_ids_filter`, `query`, and `metadata_filtering_conditions` must execute via safe bind parameters with zero `pickle` usage anywhere.

---

## 11. Environment Variables & Setup Checklist (`.env` Additions)

```env
# Vector Store & RAG Engine (V3)
VECTOR_STORE=pgvector
PGVECTOR_DIMENSION=1536
PGVECTOR_HNSW_M=16
PGVECTOR_HNSW_EF_CONSTRUCTION=64
# Optional external Qdrant when VECTOR_STORE=qdrant
QDRANT_URL=
QDRANT_API_KEY=

# Embeddings (Gemini primary -> Ollama / OpenAI fallback)
EMBEDDING_PROVIDER=gemini
GEMINI_EMBEDDING_MODEL=gemini-embedding-001
GEMINI_EMBEDDING_DIMENSIONS=1536
OLLAMA_EMBEDDING_MODEL=nomic-embed-text
OPENAI_EMBEDDING_MODEL=text-embedding-3-small

# Reranking (weighted default; optional API reranker)
RERANK_DEFAULT_MODE=weighted_score
RERANK_PROVIDER=
RERANK_API_KEY=
RERANK_MODEL=
RAG_REORDER_ENABLED=true

# Ingestion Storage & Optional Malware Admission Scan
RAG_STORAGE_BACKEND=local
RAG_STORAGE_LOCAL_PATH=/app/data/knowledge
RAG_MAX_UPLOAD_MB=25
ENABLE_FILE_SCAN=false
FILE_SCAN_PROVIDER=
FILE_SCAN_API_URL=
FILE_SCAN_API_KEY=
```
