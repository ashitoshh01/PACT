from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import logging
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.knowledge import (
    KBChildChunk,
    KBDocument,
    KBDocumentSegment,
    KBSegmentSummary,
    KnowledgeBase,
)
from app.rag.embedding import CacheEmbedding, resolve_embedding_provider
from app.rag.keyword import JiebaKeywordIndex
from app.rag.models import (
    IndexStructureType,
    IndexTechniqueType,
    QueryType,
    RagDocument,
    RerankMode,
    RerankingModelConfig,
    RetrievalMethod,
    VectorSetting,
    WeightsConfig,
)
from app.rag.rerank import DataPostProcessor
from app.rag.vdb import get_vector_store

logger = logging.getLogger(__name__)


@dataclass
class RetrievalChildChunk:
    id: str
    content: str
    score: float
    position: int


@dataclass
class RetrievalSegmentRecord:
    segment: KBDocumentSegment
    document: KBDocument
    kb: KnowledgeBase
    score: float
    vector_score: Optional[float] = None
    keyword_score: Optional[float] = None
    fts_score: Optional[float] = None
    child_chunks: list[RetrievalChildChunk] = field(default_factory=list)
    summary: Optional[str] = None


class RetrievalService:
    """Dify RetrievalService adapted for PACT V3 (Flask-free SessionLocal concurrency + parent deduplication)."""

    @classmethod
    def _embedding_search(
        cls,
        *,
        kb_id: str,
        embedding_provider: str,
        embedding_model: str,
        embedding_dimension: int,
        query: str,
        top_k: int,
        score_threshold: float,
        allowed_document_ids: Optional[Sequence[str]],
    ) -> list[RagDocument]:
        with SessionLocal() as db:
            emb_prov = resolve_embedding_provider(
                provider_name=embedding_provider,
                model_name=embedding_model,
                dimension=embedding_dimension,
            )
            qvec = CacheEmbedding(emb_prov, db=db).embed_query(query)
            vdb = get_vector_store(kb_id=kb_id, dimension=embedding_dimension, session=db)
            docs = vdb.search_by_vector(
                qvec,
                kb_id=kb_id,
                top_k=top_k,
                score_threshold=score_threshold,
                document_ids_filter=allowed_document_ids,
            )
            for d in docs:
                d.metadata["_retrieval_source_kb_id"] = kb_id
            return docs

    @classmethod
    def _full_text_search(
        cls,
        *,
        kb_id: str,
        embedding_dimension: int,
        query: str,
        top_k: int,
        allowed_document_ids: Optional[Sequence[str]],
    ) -> list[RagDocument]:
        with SessionLocal() as db:
            vdb = get_vector_store(kb_id=kb_id, dimension=embedding_dimension, session=db)
            docs = vdb.search_by_full_text(
                query,
                kb_id=kb_id,
                top_k=top_k,
                document_ids_filter=allowed_document_ids,
            )
            for d in docs:
                d.metadata["_retrieval_source_kb_id"] = kb_id
            return docs

    @classmethod
    def _keyword_search(
        cls,
        *,
        kb_id: str,
        query: str,
        top_k: int,
        allowed_document_ids: Optional[Sequence[str]],
    ) -> list[RagDocument]:
        with SessionLocal() as db:
            docs = JiebaKeywordIndex(session=db, kb_id=kb_id).search(
                query,
                top_k=top_k,
                allowed_document_ids=allowed_document_ids,
            )
            for d in docs:
                d.metadata["_retrieval_source_kb_id"] = kb_id
            return docs

    @staticmethod
    def _deduplicate_documents(docs: list[RagDocument]) -> list[RagDocument]:
        """Deduplicate vector & FTS candidate chunks, preferring hits that carry a vector cosine score."""
        by_id: dict[str, RagDocument] = {}
        for doc in docs:
            meta = doc.metadata or {}
            doc_id = str(meta.get("doc_id") or "")
            if not doc_id:
                continue
            existing = by_id.get(doc_id)
            if existing is None:
                by_id[doc_id] = doc
            else:
                # Merge fts_score and vector score cleanly onto the surviving candidate
                merged_meta = dict(existing.metadata or {})
                if "fts_score" in meta and "fts_score" not in merged_meta:
                    merged_meta["fts_score"] = meta["fts_score"]
                if "score" in meta and meta["score"] is not None:
                    merged_meta["score"] = meta["score"]
                existing_vec = existing.vector or doc.vector
                by_id[doc_id] = RagDocument(
                    page_content=existing.page_content,
                    vector=existing_vec,
                    metadata=merged_meta,
                    provider=existing.provider,
                    children=existing.children,
                    answer=existing.answer,
                )
        return list(by_id.values())

    @classmethod
    def retrieve_raw(
        cls,
        db: Session,
        *,
        kb: KnowledgeBase,
        query: str,
        retrieval_method: str = RetrievalMethod.HYBRID_SEARCH,
        top_k: int = 6,
        score_threshold: float = 0.0,
        reranking_mode: str = RerankMode.WEIGHTED_SCORE,
        reranking_model: Optional[RerankingModelConfig] = None,
        weights: Optional[WeightsConfig] = None,
        allowed_document_ids: Optional[Sequence[str]] = None,
        use_threads: bool = True,
    ) -> list[RagDocument]:
        if not (query or "").strip():
            return []
        if allowed_document_ids is not None and len(allowed_document_ids) == 0:
            return []

        effective_method = retrieval_method
        if kb.indexing_technique == IndexTechniqueType.ECONOMY:
            effective_method = RetrievalMethod.KEYWORD_SEARCH

        # In hybrid search, pass score_threshold=0.0 into vector search so FTS hits aren't prematurely dropped before fusion
        vec_threshold = 0.0 if effective_method == RetrievalMethod.HYBRID_SEARCH else float(score_threshold or 0.0)
        candidate_k = max(top_k * 3, 12) if effective_method == RetrievalMethod.HYBRID_SEARCH else top_k

        # SQLite does not share uncommitted transaction state across threads cleanly; run inline on SQLite
        dialect = db.get_bind().dialect.name
        can_thread = use_threads and dialect == "postgresql"

        raw_docs: list[RagDocument] = []
        if effective_method == RetrievalMethod.KEYWORD_SEARCH:
            raw_docs = JiebaKeywordIndex(session=db, kb_id=kb.id).search(
                query, top_k=top_k, allowed_document_ids=allowed_document_ids
            )
            for d in raw_docs:
                d.metadata["_retrieval_source_kb_id"] = kb.id
        elif can_thread:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = []
                if RetrievalMethod.is_support_semantic_search(effective_method):
                    futures.append(
                        pool.submit(
                            cls._embedding_search,
                            kb_id=kb.id,
                            embedding_provider=kb.embedding_provider,
                            embedding_model=kb.embedding_model,
                            embedding_dimension=kb.embedding_dimension,
                            query=query,
                            top_k=candidate_k,
                            score_threshold=vec_threshold,
                            allowed_document_ids=allowed_document_ids,
                        )
                    )
                if RetrievalMethod.is_support_fulltext_search(effective_method):
                    futures.append(
                        pool.submit(
                            cls._full_text_search,
                            kb_id=kb.id,
                            embedding_dimension=kb.embedding_dimension,
                            query=query,
                            top_k=candidate_k,
                            allowed_document_ids=allowed_document_ids,
                        )
                    )
                for fut in futures:
                    raw_docs.extend(fut.result())
        else:
            if RetrievalMethod.is_support_semantic_search(effective_method):
                emb_prov = resolve_embedding_provider(
                    provider_name=kb.embedding_provider,
                    model_name=kb.embedding_model,
                    dimension=kb.embedding_dimension,
                )
                qvec = CacheEmbedding(emb_prov, db=db).embed_query(query)
                vdb = get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db)
                v_docs = vdb.search_by_vector(
                    qvec,
                    kb_id=kb.id,
                    top_k=candidate_k,
                    score_threshold=vec_threshold,
                    document_ids_filter=allowed_document_ids,
                )
                for d in v_docs:
                    d.metadata["_retrieval_source_kb_id"] = kb.id
                raw_docs.extend(v_docs)
            if RetrievalMethod.is_support_fulltext_search(effective_method):
                vdb = get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db)
                f_docs = vdb.search_by_full_text(
                    query,
                    kb_id=kb.id,
                    top_k=candidate_k,
                    document_ids_filter=allowed_document_ids,
                )
                for d in f_docs:
                    d.metadata["_retrieval_source_kb_id"] = kb.id
                raw_docs.extend(f_docs)

        if not raw_docs:
            return []

        if effective_method == RetrievalMethod.HYBRID_SEARCH:
            deduped = cls._deduplicate_documents(raw_docs)
            eff_weights = weights or WeightsConfig(
                vector_setting=VectorSetting(
                    vector_weight=0.7,
                    embedding_provider_name=kb.embedding_provider,
                    embedding_model_name=kb.embedding_model,
                )
            )
            post = DataPostProcessor(
                reranking_mode=reranking_mode,
                reranking_model=reranking_model,
                weights=eff_weights,
                reorder_enabled=False,
                db=db,
            )
            return post.invoke(
                query=query,
                documents=deduped,
                score_threshold=float(score_threshold or 0.0),
                top_n=None,
                query_type=QueryType.TEXT_QUERY,
            )

        if effective_method == RetrievalMethod.FULL_TEXT_SEARCH:
            for d in raw_docs:
                if "score" not in d.metadata or d.metadata["score"] is None:
                    d.metadata["score"] = float(d.metadata.get("fts_score", 0.0))
            raw_docs.sort(key=lambda d: float(d.metadata.get("score", 0.0)), reverse=True)
        return raw_docs

    @classmethod
    def format_retrieval_documents(
        cls,
        db: Session,
        *,
        documents: list[RagDocument],
    ) -> list[RetrievalSegmentRecord]:
        """Batch-load ChildChunk -> Segment -> Summary, deduplicate parents, and score via max(summary, max(child))."""
        if not documents:
            return []

        doc_by_node_id: dict[str, RagDocument] = {}
        summary_node_ids: list[str] = []
        chunk_node_ids: list[str] = []

        for d in documents:
            meta = d.metadata or {}
            nid = str(meta.get("doc_id") or "")
            if not nid:
                continue
            doc_by_node_id[nid] = d
            if meta.get("is_summary"):
                summary_node_ids.append(nid)
            else:
                chunk_node_ids.append(nid)

        segment_ids_needed: set[str] = set()
        summary_score_map: dict[str, float] = {}
        summary_text_map: dict[str, str] = {}

        if summary_node_ids:
            sum_rows = (
                db.query(KBSegmentSummary)
                .filter(
                    KBSegmentSummary.enabled.is_(True),
                    KBSegmentSummary.summary_index_node_id.in_(summary_node_ids),
                )
                .all()
            )
            for srow in sum_rows:
                segment_ids_needed.add(srow.segment_id)
                summary_text_map[srow.segment_id] = srow.summary_content
                hit_doc = doc_by_node_id.get(srow.summary_index_node_id)
                hit_score = float((hit_doc.metadata or {}).get("score", 0.0)) if hit_doc else 0.0
                summary_score_map[srow.segment_id] = max(summary_score_map.get(srow.segment_id, 0.0), hit_score)

        # Match child chunks and direct segments
        child_rows = (
            db.query(KBChildChunk)
            .filter(KBChildChunk.index_node_id.in_(chunk_node_ids))
            .all()
            if chunk_node_ids
            else []
        )
        matched_child_by_seg: dict[str, list[KBChildChunk]] = {}
        for cr in child_rows:
            matched_child_by_seg.setdefault(cr.segment_id, []).append(cr)
            segment_ids_needed.add(cr.segment_id)

        direct_segs = (
            db.query(KBDocumentSegment)
            .filter(
                KBDocumentSegment.enabled.is_(True),
                KBDocumentSegment.status == "completed",
                KBDocumentSegment.index_node_id.in_(chunk_node_ids),
            )
            .all()
            if chunk_node_ids
            else []
        )
        for ds in direct_segs:
            segment_ids_needed.add(ds.id)

        if not segment_ids_needed:
            return []

        all_segs = (
            db.query(KBDocumentSegment)
            .filter(
                KBDocumentSegment.enabled.is_(True),
                KBDocumentSegment.status == "completed",
                KBDocumentSegment.id.in_(list(segment_ids_needed)),
            )
            .all()
        )
        doc_ids = list({s.document_id for s in all_segs})
        kb_ids = list({s.kb_id for s in all_segs})
        docs_map = {
            d.id: d
            for d in db.query(KBDocument)
            .filter(
                KBDocument.id.in_(doc_ids),
                KBDocument.enabled.is_(True),
                KBDocument.archived.is_(False),
                KBDocument.indexing_status == "completed",
            )
            .all()
        }
        kbs_map = {k.id: k for k in db.query(KnowledgeBase).filter(KnowledgeBase.id.in_(kb_ids)).all()}

        # Fetch all existing summaries for matched segments even when matched via child/segment directly
        existing_sums = (
            db.query(KBSegmentSummary)
            .filter(
                KBSegmentSummary.enabled.is_(True),
                KBSegmentSummary.segment_id.in_(list(segment_ids_needed)),
            )
            .all()
        )
        for es in existing_sums:
            summary_text_map.setdefault(es.segment_id, es.summary_content)

        included_segment_ids: set[str] = set()
        results: list[RetrievalSegmentRecord] = []

        for seg in all_segs:
            if seg.id in included_segment_ids:
                continue
            parent_doc = docs_map.get(seg.document_id)
            kb = kbs_map.get(seg.kb_id)
            if parent_doc is None or kb is None:
                continue
            included_segment_ids.add(seg.id)

            max_score = summary_score_map.get(seg.id, 0.0)
            vec_score: Optional[float] = None
            kw_score: Optional[float] = None
            fts_score: Optional[float] = None
            child_details: list[RetrievalChildChunk] = []

            if parent_doc.doc_form == IndexStructureType.PARENT_CHILD_INDEX:
                for ch in matched_child_by_seg.get(seg.id, []):
                    hit_doc = doc_by_node_id.get(ch.index_node_id)
                    ch_meta = (hit_doc.metadata or {}) if hit_doc else {}
                    ch_score = float(ch_meta.get("score") or 0.0)
                    max_score = max(max_score, ch_score)
                    if ch_meta.get("vector_score") is not None:
                        vec_score = max(vec_score or 0.0, float(ch_meta["vector_score"]))
                    if ch_meta.get("keyword_score") is not None:
                        kw_score = max(kw_score or 0.0, float(ch_meta["keyword_score"]))
                    if ch_meta.get("fts_score") is not None:
                        fts_score = max(fts_score or 0.0, float(ch_meta["fts_score"]))
                    child_details.append(
                        RetrievalChildChunk(
                            id=ch.id,
                            content=ch.content,
                            score=ch_score,
                            position=ch.position,
                        )
                    )
                child_details.sort(key=lambda c: c.score, reverse=True)
            else:
                seg_hit = doc_by_node_id.get(seg.index_node_id)
                if seg_hit is not None:
                    s_meta = seg_hit.metadata or {}
                    max_score = max(max_score, float(s_meta.get("score") or 0.0))
                    if s_meta.get("vector_score") is not None:
                        vec_score = float(s_meta["vector_score"])
                    if s_meta.get("keyword_score") is not None:
                        kw_score = float(s_meta["keyword_score"])
                    if s_meta.get("fts_score") is not None:
                        fts_score = float(s_meta["fts_score"])

            results.append(
                RetrievalSegmentRecord(
                    segment=seg,
                    document=parent_doc,
                    kb=kb,
                    score=float(max_score),
                    vector_score=vec_score,
                    keyword_score=kw_score,
                    fts_score=fts_score,
                    child_chunks=child_details,
                    summary=summary_text_map.get(seg.id),
                )
            )

        results.sort(key=lambda r: r.score, reverse=True)
        return results
