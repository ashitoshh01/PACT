from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.knowledge import KBRetrievalQuery
from app.models.rebac import ResourceRegistry
from app.models.security import DataProvenanceRecord
from app.models.user import User
from app.rag.models import RagDocument, RerankingModelConfig, WeightsConfig
from app.rag.rerank import ReorderRunner
from app.rag.retrieval.candidate_search import CandidateSearch
from app.rag.retrieval.metadata_filter import MetadataFilteringCondition
from app.rag.retrieval.retrieval_service import RetrievalSegmentRecord
from app.rag.retrieval.security_filter import authorize_retrieval_records


@dataclass
class RetrievalHitItem:
    position: int
    kb_id: str
    kb_name: str
    document_id: str
    document_name: str
    segment_id: str
    score: float
    vector_score: Optional[float]
    keyword_score: Optional[float]
    fts_score: Optional[float]
    sensitivity: str
    tainted: bool
    taint_tags: list[str]
    content: str
    answer: Optional[str]
    summary: Optional[str]
    child_chunks: list[dict[str, Any]]
    provenance_id: Optional[str]
    web_view_link: Optional[str]


@dataclass
class FinalizedRetrievalBundle:
    hits: list[RetrievalHitItem] = field(default_factory=list)
    context_xml: str = ""
    filtered_out_security_count: int = 0
    any_tainted: bool = False
    max_sensitivity: str = "internal"
    provenance_ids: list[str] = field(default_factory=list)
    metadata_filter_applied: bool = False
    metadata_conditions: Optional[dict[str, Any]] = None
    latency_ms: float = 0.0


class KnowledgeRetrievalFinalizer:
    """Dify KnowledgeRetrievalFinalizer with canonical TOCTOU DB re-auth,
    DataProvenanceRecord lineage, ReorderRunner, and structured citations."""

    @classmethod
    async def retrieve_and_finalize(
        cls,
        db: Session,
        *,
        user: User,
        query: str,
        kb_ids: Optional[Sequence[str]] = None,
        task_id: Optional[str] = None,
        step_id: Optional[str] = None,
        routing_mode: str = "multiple",
        retrieval_method: Optional[str] = None,
        top_k: int = 6,
        score_threshold: Optional[float] = None,
        reranking_mode: Optional[str] = None,
        reranking_model: Optional[RerankingModelConfig] = None,
        weights: Optional[WeightsConfig] = None,
        reorder_enabled: Optional[bool] = None,
        metadata_filtering_mode: str = "disabled",
        manual_metadata_conditions: Optional[MetadataFilteringCondition] = None,
        intent_contract: Optional[dict[str, Any]] = None,
        contract_amendments: Optional[Sequence[dict[str, Any]]] = None,
        record_provenance: bool = True,
    ) -> FinalizedRetrievalBundle:
        t0 = time.perf_counter()
        records, sec_allow, meta_info = await CandidateSearch.search(
            db,
            user=user,
            query=query,
            kb_ids=kb_ids,
            routing_mode=routing_mode,  # type: ignore[arg-type]
            retrieval_method=retrieval_method,
            top_k=top_k,
            score_threshold=score_threshold,
            reranking_mode=reranking_mode,
            reranking_model=reranking_model,
            weights=weights,
            metadata_filtering_mode=metadata_filtering_mode,
            manual_metadata_conditions=manual_metadata_conditions,
            intent_contract=intent_contract,
            contract_amendments=contract_amendments,
        )

        # Canonical TOCTOU DB re-authorization BEFORE [:top_k] truncation
        seg_ids = [r.segment.id for r in records]
        authorized_ids, toctou_blocked = authorize_retrieval_records(
            db,
            user=user,
            segment_ids=seg_ids,
            intent_contract=intent_contract,
            contract_amendments=contract_amendments,
        )
        total_blocked = sec_allow.filtered_out_security_count + toctou_blocked
        authorized_records = [r for r in records if r.segment.id in authorized_ids]

        # Truncate to top_k ONLY after security filtering
        top_records = authorized_records[: max(1, int(top_k))]

        # Optional Lost-in-the-Middle edge placement
        settings = get_settings()
        should_reorder = (
            reorder_enabled
            if reorder_enabled is not None
            else (settings.RAG_REORDER_ENABLED and len(top_records) >= 5)
        )
        if should_reorder and len(top_records) > 2:
            wrapped = [RagDocument(page_content=r.segment.id, metadata={"idx": i}) for i, r in enumerate(top_records)]
            reordered_wrapped = ReorderRunner().run(wrapped)
            top_records = [top_records[int(w.metadata["idx"])] for w in reordered_wrapped]

        from app.security.rbac import SENSITIVITY_RANK

        hits: list[RetrievalHitItem] = []
        prov_ids: list[str] = []
        any_tainted = False
        max_sens = "public"

        for idx, rec in enumerate(top_records, start=1):
            seg = rec.segment
            doc = rec.document
            kb = rec.kb
            reg = db.get(ResourceRegistry, doc.resource_registry_id) if doc.resource_registry_id else None
            sens = (
                reg.sensitivity
                if reg is not None
                else str((doc.doc_metadata_json or {}).get("sensitivity") or kb.default_sensitivity or "internal")
            )
            if SENSITIVITY_RANK.get(sens, 1) > SENSITIVITY_RANK.get(max_sens, 0):
                max_sens = sens

            sec_flags = dict(seg.security_flags_json or {})
            is_inj = bool(sec_flags.get("is_injection_suspect"))
            taint_tags = list(sec_flags.get("taint_tags") or [])
            is_ext_untrusted = bool(reg.external_untrusted_source) if reg is not None else False
            tainted = bool(is_inj or is_ext_untrusted)
            if tainted:
                any_tainted = True

            prov_id: Optional[str] = None
            if record_provenance and task_id:
                prov = DataProvenanceRecord(
                    task_id=task_id,
                    step_id=step_id,
                    source_type="knowledge_base",
                    source_id=doc.id,
                    trust_label="UNTRUSTED_EXTERNAL" if tainted else "TRUSTED_INTERNAL",
                    classification=sens,
                    parent_data_ids=[],
                )
                db.add(prov)
                db.flush()
                prov_id = prov.id
                prov_ids.append(prov.id)

            seg.hit_count = int(seg.hit_count or 0) + 1
            web_link = reg.web_view_link if reg is not None else None
            hits.append(
                RetrievalHitItem(
                    position=idx,
                    kb_id=kb.id,
                    kb_name=kb.name,
                    document_id=doc.id,
                    document_name=doc.name,
                    segment_id=seg.id,
                    score=round(float(rec.score), 4),
                    vector_score=round(rec.vector_score, 4) if rec.vector_score is not None else None,
                    keyword_score=round(rec.keyword_score, 4) if rec.keyword_score is not None else None,
                    fts_score=round(rec.fts_score, 4) if rec.fts_score is not None else None,
                    sensitivity=sens,
                    tainted=tainted,
                    taint_tags=taint_tags,
                    content=seg.content,
                    answer=seg.answer,
                    summary=rec.summary,
                    child_chunks=[
                        {
                            "id": c.id,
                            "content": c.content,
                            "score": round(float(c.score), 4),
                            "position": c.position,
                        }
                        for c in rec.child_chunks
                    ],
                    provenance_id=prov_id,
                    web_view_link=web_link,
                )
            )

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        for sel_kb_id in meta_info.get("selected_kb_ids") or []:
            db.add(
                KBRetrievalQuery(
                    kb_id=sel_kb_id,
                    task_id=task_id,
                    user_id=user.id,
                    query_text=query[:2000],
                    retrieval_method=retrieval_method or "hybrid_search",
                    result_count=len(hits),
                    filtered_out_security_count=total_blocked,
                    latency_ms=latency_ms,
                )
            )
        db.flush()

        # Build XML <context> block with PACT untrusted-evidence guardrails
        xml_parts: list[str] = ["<context>"]
        for h in hits:
            taint_attr = ' untrusted_tainted="true"' if h.tainted else ""
            body_text = f"Question: {h.content}\nAnswer: {h.answer}" if h.answer else h.content
            xml_parts.append(
                f'  <evidence index="{h.position}" kb="{h.kb_name}" document="{h.document_name}" '
                f'sensitivity="{h.sensitivity}" score="{h.score}"{taint_attr}>\n'
                f"{body_text}\n"
                f"  </evidence>"
            )
        xml_parts.append("</context>")

        return FinalizedRetrievalBundle(
            hits=hits,
            context_xml="\n".join(xml_parts),
            filtered_out_security_count=total_blocked,
            any_tainted=any_tainted,
            max_sensitivity=max_sens if hits else "internal",
            provenance_ids=prov_ids,
            metadata_filter_applied=bool(meta_info.get("metadata_filter_applied")),
            metadata_conditions=meta_info.get("metadata_conditions"),
            latency_ms=latency_ms,
        )
