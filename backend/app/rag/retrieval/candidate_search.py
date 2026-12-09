from __future__ import annotations

import json
import logging
from typing import Any, Literal, Optional, Sequence

from sqlalchemy.orm import Session

from app.agent.llm_provider import FallbackLLMRouter
from app.core.config import get_settings
from app.models.knowledge import KnowledgeBase
from app.models.user import User
from app.rag.models import RagDocument, RerankMode, RerankingModelConfig, RetrievalMethod, WeightsConfig
from app.rag.retrieval.metadata_filter import MetadataFilterPlanner, MetadataFilteringCondition
from app.rag.retrieval.retrieval_service import RetrievalSegmentRecord, RetrievalService
from app.rag.retrieval.security_filter import AllowedDocsResult, compute_allowed_document_ids

logger = logging.getLogger(__name__)


def _score_kb_for_query(kb: KnowledgeBase, query: str) -> int:
    q_words = set((query or "").lower().split())
    text = f"{kb.name} {kb.description}".lower()
    return sum(1 for w in q_words if len(w) >= 3 and w in text)


class CandidateSearch:
    """Single-KB (auto/react) and Multi-KB cross-collection candidate search adapted from Dify."""

    @classmethod
    async def select_kbs(
        cls,
        db: Session,
        *,
        query: str,
        candidate_kbs: Sequence[KnowledgeBase],
        routing_mode: Literal["single", "multiple"] = "multiple",
        single_strategy: Literal["auto", "react"] = "auto",
    ) -> list[KnowledgeBase]:
        active = [k for k in candidate_kbs if k.is_active]
        if not active or routing_mode == "multiple" or len(active) == 1:
            return active

        settings = get_settings()
        if settings.effective_primary_llm != "deterministic":
            router = FallbackLLMRouter()
            kb_list = "\n".join(
                f"- id={k.id} | name={k.name} | description={k.description}" for k in active
            )
            sys_prompt = (
                f"Select the single most relevant Knowledge Base ID ({single_strategy} routing) for the query.\n"
                f"Available Knowledge Bases:\n{kb_list}\n"
                'Return JSON: {"kb_id": "<id>"}.'
            )
            for prov in router._ordered_providers():
                try:
                    raw = await prov.generate_json(system_prompt=sys_prompt, user_prompt=query)
                    chosen_id = str(json.loads(raw).get("kb_id") or "").strip()
                    match = next((k for k in active if k.id == chosen_id), None)
                    if match is not None:
                        return [match]
                except Exception as exc:
                    logger.warning("Single-KB routing failed on '%s' (%s)", prov.provider_name, exc)

        ranked = sorted(active, key=lambda k: _score_kb_for_query(k, query), reverse=True)
        return [ranked[0]]

    @classmethod
    async def search(
        cls,
        db: Session,
        *,
        user: User,
        query: str,
        kb_ids: Optional[Sequence[str]] = None,
        routing_mode: Literal["single", "multiple"] = "multiple",
        retrieval_method: Optional[str] = None,
        top_k: int = 6,
        score_threshold: Optional[float] = None,
        reranking_mode: Optional[str] = None,
        reranking_model: Optional[RerankingModelConfig] = None,
        weights: Optional[WeightsConfig] = None,
        metadata_filtering_mode: str = "disabled",
        manual_metadata_conditions: Optional[MetadataFilteringCondition] = None,
        intent_contract: Optional[dict[str, Any]] = None,
        contract_amendments: Optional[Sequence[dict[str, Any]]] = None,
    ) -> tuple[list[RetrievalSegmentRecord], AllowedDocsResult, dict[str, Any]]:
        if kb_ids:
            kbs = (
                db.query(KnowledgeBase)
                .filter(KnowledgeBase.id.in_(list(kb_ids)), KnowledgeBase.is_active.is_(True))
                .all()
            )
        else:
            kbs = db.query(KnowledgeBase).filter(KnowledgeBase.is_active.is_(True)).all()

        selected_kbs = await cls.select_kbs(
            db, query=query, candidate_kbs=kbs, routing_mode=routing_mode
        )
        selected_ids = [k.id for k in selected_kbs]
        if not selected_ids:
            return [], AllowedDocsResult(), {"metadata_filter_applied": False}

        # 1. Deterministic 4D security pre-retrieval allowlist
        sec_allow = compute_allowed_document_ids(
            db,
            user=user,
            kb_ids=selected_ids,
            intent_contract=intent_contract,
            contract_amendments=contract_amendments,
        )

        # 2. Metadata filtering intersection (within allowed docs only!)
        meta_plan = await MetadataFilterPlanner.plan_async(
            db,
            kb_ids=selected_ids,
            query=query,
            mode=metadata_filtering_mode,
            manual_conditions=manual_metadata_conditions,
        )

        # Enforce mixed embedding-model check if multiple KBs use weighted fusion
        eff_rerank_mode = reranking_mode or RerankMode.WEIGHTED_SCORE
        if len(selected_kbs) > 1 and eff_rerank_mode == RerankMode.WEIGHTED_SCORE:
            emb_sigs = {(k.embedding_provider, k.embedding_model, k.embedding_dimension) for k in selected_kbs}
            if len(emb_sigs) > 1:
                eff_rerank_mode = RerankMode.RERANKING_MODEL

        raw_candidates: list[RagDocument] = []
        for kb in selected_kbs:
            allowed_docs = sec_allow.allowed_by_kb.get(kb.id, [])
            if meta_plan.applied and meta_plan.document_ids_by_kb is not None:
                meta_set = set(meta_plan.document_ids_by_kb.get(kb.id, []))
                allowed_docs = [d for d in allowed_docs if d in meta_set]
            if not allowed_docs:
                continue

            kb_ret = kb.retrieval_model_json or {}
            method = retrieval_method or str(kb_ret.get("search_method") or RetrievalMethod.HYBRID_SEARCH)
            kb_thresh = (
                float(score_threshold)
                if score_threshold is not None
                else (float(kb_ret.get("score_threshold") or 0.0) if kb_ret.get("score_threshold_enabled") else 0.0)
            )
            kb_top_k = max(top_k, int(kb_ret.get("top_k") or top_k))
            raw_candidates.extend(
                RetrievalService.retrieve_raw(
                    db,
                    kb=kb,
                    query=query,
                    retrieval_method=method,
                    top_k=kb_top_k,
                    score_threshold=kb_thresh,
                    reranking_mode=eff_rerank_mode,
                    reranking_model=reranking_model,
                    weights=weights,
                    allowed_document_ids=allowed_docs,
                )
            )

        records = RetrievalService.format_retrieval_documents(db, documents=raw_candidates)
        meta_info = {
            "selected_kb_ids": selected_ids,
            "metadata_filter_applied": meta_plan.applied,
            "metadata_conditions": meta_plan.condition.model_dump() if meta_plan.condition else None,
        }
        return records, sec_allow, meta_info
