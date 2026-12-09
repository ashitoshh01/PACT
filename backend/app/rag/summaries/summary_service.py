from __future__ import annotations

import logging
import uuid
from typing import Optional

from sqlalchemy.orm import Session

from app.agent.llm_provider import FallbackLLMRouter
from app.core.config import get_settings
from app.models.knowledge import KBDocumentSegment, KBSegmentSummary, KnowledgeBase
from app.rag.embedding import CacheEmbedding, resolve_embedding_provider
from app.rag.models import RagDocument
from app.rag.vdb import get_vector_store

logger = logging.getLogger(__name__)


def _deterministic_summary(content: str, max_chars: int = 240) -> str:
    clean = " ".join((content or "").split())
    if len(clean) <= max_chars:
        return clean
    # Take first 1-2 sentences up to max_chars
    sentences = [s.strip() for s in clean.split(". ") if s.strip()]
    out = ""
    for sent in sentences:
        candidate = f"{out}. {sent}".strip(". ") if out else sent
        if len(candidate) > max_chars:
            break
        out = candidate
    return out or (clean[: max_chars - 3].rstrip() + "...")


class SummaryIndexService:
    """Dify SummaryIndexService generating and indexing segment summaries into pgvector."""

    @staticmethod
    async def generate_summary_text(content: str, custom_prompt: str | None = None) -> str:
        settings = get_settings()
        if settings.effective_primary_llm != "deterministic":
            router = FallbackLLMRouter()
            sys_prompt = (
                custom_prompt
                or "Summarize the following knowledge segment in 1-2 crisp factual sentences preserving all key names, numbers, dates, and policy IDs."
            )
            for prov in router._ordered_providers():
                try:
                    txt = await prov.generate_text(system_prompt=sys_prompt, user_prompt=content[:4000])
                    if txt and txt.strip():
                        return txt.strip()[:800]
                except Exception as exc:
                    logger.warning("Summary generation failed on '%s' (%s); using extractive summary.", prov.provider_name, exc)
        return _deterministic_summary(content)

    @classmethod
    async def generate_and_index_summaries(
        cls,
        db: Session,
        *,
        kb: KnowledgeBase,
        segments: list[KBDocumentSegment],
        custom_prompt: str | None = None,
    ) -> list[KBSegmentSummary]:
        if not segments:
            return []

        summaries: list[KBSegmentSummary] = []
        vec_docs: list[RagDocument] = []
        texts_to_embed: list[str] = []

        for seg in segments:
            if not seg.enabled or not seg.content.strip():
                continue
            summary_txt = await cls.generate_summary_text(seg.content, custom_prompt=custom_prompt)
            summary_node_id = str(uuid.uuid4())
            rec = KBSegmentSummary(
                kb_id=kb.id,
                document_id=seg.document_id,
                segment_id=seg.id,
                summary_content=summary_txt,
                summary_index_node_id=summary_node_id,
                status="completed",
                enabled=True,
            )
            db.add(rec)
            summaries.append(rec)
            if kb.indexing_technique == "high_quality":
                texts_to_embed.append(summary_txt)
                vec_docs.append(
                    RagDocument(
                        page_content=summary_txt,
                        metadata={
                            "doc_id": summary_node_id,
                            "kb_id": kb.id,
                            "document_id": seg.document_id,
                            "segment_id": seg.id,
                            "original_chunk_id": seg.index_node_id,
                            "is_summary": True,
                            "doc_type": "summary",
                        },
                    )
                )

        db.flush()
        if vec_docs:
            emb_provider = resolve_embedding_provider(
                provider_name=kb.embedding_provider,
                model_name=kb.embedding_model,
                dimension=kb.embedding_dimension,
            )
            cache = CacheEmbedding(emb_provider, db=db)
            vectors = cache.embed_documents(texts_to_embed, session=db)
            vdb = get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db)
            vdb.create(vec_docs, vectors)
        return summaries
