from __future__ import annotations

import json
import logging
from typing import Any, Optional

import httpx

from app.agent.llm_provider import FallbackLLMRouter
from app.core.config import get_settings
from app.rag.models import QueryType, RagDocument
from app.rag.rerank.base import BaseRerankRunner

logger = logging.getLogger(__name__)


class RerankModelRunner(BaseRerankRunner):
    """External API reranker (Cohere / Jina / Voyage) or Gemini listwise reranker."""

    def __init__(
        self,
        *,
        provider: str = "",
        model: str = "",
        api_key: str = "",
    ):
        settings = get_settings()
        self.provider = (provider or settings.RERANK_PROVIDER or "").strip().lower()
        self.model = (model or settings.RERANK_MODEL or "").strip()
        self.api_key = (api_key or settings.RERANK_API_KEY or "").strip()

    def run(
        self,
        query: str,
        documents: list[RagDocument],
        score_threshold: Optional[float] = None,
        top_n: Optional[int] = None,
        query_type: QueryType = QueryType.TEXT_QUERY,
    ) -> list[RagDocument]:
        _ = query_type
        if not documents:
            return []

        unique_docs: list[RagDocument] = []
        seen_ids: set[str] = set()
        for doc in documents:
            did = str((doc.metadata or {}).get("doc_id") or "")
            if did and did in seen_ids:
                continue
            if did:
                seen_ids.add(did)
            unique_docs.append(doc)

        ranked_indices_scores: list[tuple[int, float]] | None = None
        if self.provider in ("cohere", "jina", "voyage") and self.api_key:
            try:
                ranked_indices_scores = self._call_http_rerank(query, unique_docs, top_n=top_n)
            except Exception as exc:
                logger.warning("External reranker '%s' failed (%s); retaining vector/FTS scores.", self.provider, exc)

        if ranked_indices_scores is None:
            # Keep existing score or fts_score ordering cleanly
            scored = []
            for idx, doc in enumerate(unique_docs):
                meta = dict(doc.metadata or {})
                sc = float(meta.get("score") if meta.get("score") is not None else meta.get("fts_score", 0.5))
                if score_threshold is not None and score_threshold > 0.0 and sc < score_threshold:
                    continue
                meta["score"] = sc
                scored.append((sc, RagDocument(page_content=doc.page_content, vector=doc.vector, metadata=meta, provider=doc.provider, children=doc.children, answer=doc.answer)))
            scored.sort(key=lambda item: item[0], reverse=True)
            out = [item[1] for item in scored]
            return out[:top_n] if top_n else out

        reranked: list[RagDocument] = []
        for idx, sc in ranked_indices_scores:
            if idx < 0 or idx >= len(unique_docs):
                continue
            if score_threshold is not None and score_threshold > 0.0 and sc < score_threshold:
                continue
            src = unique_docs[idx]
            meta = dict(src.metadata or {})
            meta["score"] = float(sc)
            reranked.append(
                RagDocument(
                    page_content=src.page_content,
                    vector=src.vector,
                    metadata=meta,
                    provider=src.provider,
                    children=src.children,
                    answer=src.answer,
                )
            )
        reranked.sort(key=lambda d: float((d.metadata or {}).get("score", 0.0)), reverse=True)
        return reranked[:top_n] if top_n else reranked

    def _call_http_rerank(
        self, query: str, docs: list[RagDocument], *, top_n: Optional[int]
    ) -> list[tuple[int, float]]:
        texts = [d.page_content[:4000] for d in docs]
        if self.provider == "cohere":
            url = "https://api.cohere.com/v2/rerank"
            payload: dict[str, Any] = {
                "model": self.model or "rerank-v3.5",
                "query": query,
                "documents": texts,
                "top_n": top_n or len(texts),
            }
        elif self.provider == "jina":
            url = "https://api.jina.ai/v1/rerank"
            payload = {
                "model": self.model or "jina-reranker-v2-base-multilingual",
                "query": query,
                "documents": texts,
                "top_n": top_n or len(texts),
            }
        else:  # voyage
            url = "https://api.voyageai.com/v1/rerank"
            payload = {
                "model": self.model or "rerank-2",
                "query": query,
                "documents": texts,
                "top_k": top_n or len(texts),
            }

        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                url,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()

        items = data.get("results") or data.get("data") or []
        return [
            (int(item["index"]), float(item.get("relevance_score", 0.0)))
            for item in items
            if "index" in item
        ]
