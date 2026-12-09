# Third-Party Notices

PACT V3 adapts and hardens selected Classic RAG and security patterns from **Dify (`v1.20.0`)** under the **Apache License 2.0 with Additional Conditions** (`dify/LICENSE`), operating strictly as a single-organization / single-workspace deployment (non-multi-tenant, compliant with Clause 1.a).

## Adapted Dify Modules (`dify/api/`)

1. **`core/rag/extractor/` & `services/extraction/processor.py` -> `backend/app/rag/extractor/`**
   - Adapted multi-format extraction (`PdfExtractor`, `WordExtractor`, `ExcelExtractor`, `MarkdownExtractor`, `CsvExtractor`, `HtmlExtractor`, `TextExtractor`) and `ExtractProcessor` routing.
   - PACT modifications: Removed Flask/Dify storage globals; added `GoogleWorkspaceExtractor` bridging PACT OAuth Workspace adapters.

2. **`core/rag/cleaner/clean_processor.py` -> `backend/app/rag/cleaner/`**
   - Adapted whitespace, invalid-symbol, and URL/email cleaning rules.
   - PACT modifications: Integrated zero-width/bidi sanitization (`[\u200b-\u200f\u202a-\u202e\ufeff]+`) and ingestion-time `DataInspector` security scanning.

3. **`core/rag/splitter/` & `core/rag/index_processor/` -> `backend/app/rag/splitter/`, `backend/app/rag/index_processor/`, `backend/app/rag/summaries/`**
   - Adapted `RecursiveCharacterTextSplitter`, `EnhanceRecursiveCharacterTextSplitter`, `FixedRecursiveCharacterTextSplitter`, Paragraph (`text_model`), Parent-Child (`hierarchical_model`), QA (`qa_model`), and Summary Indexing patterns.
   - PACT modifications: Replaced Flask/Celery/ModelManager coupling with `SessionLocal` and `FallbackLLMRouter`.

4. **`core/rag/embedding/` & `core/rag/datasource/keyword/jieba/` -> `backend/app/rag/embedding/`, `backend/app/rag/keyword/`**
   - Adapted `CacheEmbedding` SHA-256 deduplication and `JiebaKeywordTableHandler` economy inverted indexing.
   - PACT modifications: Eliminated `pickle` serialization in favor of typed JSONB / float arrays; replaced Redis locks with PostgreSQL `pg_try_advisory_lock` and `locked_until` leases.

5. **`providers/vdb/vdb-pgvector/src/dify_vdb_pgvector/pgvector.py` -> `backend/app/rag/vdb/`**
   - Adapted `BaseVector` and `PGVector` (`PactPGVector`).
   - PACT modifications: Fixed f-string SQL injection (`WHERE document_id = ANY(:document_ids)`), prevented >2000-dim HNSW skip (`1536` default / `halfvec` option), added stored `GENERATED ALWAYS` `tsvector` GIN index + `websearch_to_tsquery`, returned stored embeddings on FTS hits without `metadata["score"]` collision (`fts_score`), and enforced pre-`LIMIT` score thresholding.

6. **`core/rag/rerank/`, `core/rag/data_post_processor/`, `core/rag/datasource/retrieval_service.py`, `services/knowledge/retrieval/`, `services/knowledge_fs/` -> `backend/app/rag/rerank/`, `backend/app/rag/retrieval/`**
   - Adapted `WeightRerankRunner` (Jieba TF-IDF + cosine fusion), `RerankModelRunner`, `ReorderRunner`, `RetrievalService` parent-child deduplication, `MetadataFilterPlanner`, and KnowledgeFS strict operator/field validation (`to_custom_metadata_conditions`).
   - PACT modifications: Added deterministic pre-retrieval 4D SQL allowlisting (`RBAC ∩ ReBAC ∩ TaskIntentContract`), TOCTOU `authorize_retrieval_records` verification, and `DataProvenanceRecord` taint propagation.
