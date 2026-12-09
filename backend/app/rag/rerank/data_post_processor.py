from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from app.rag.models import QueryType, RagDocument, RerankMode, RerankingModelConfig, WeightsConfig
from app.rag.rerank.base import BaseRerankRunner
from app.rag.rerank.reorder import ReorderRunner
from app.rag.rerank.rerank_model import RerankModelRunner
from app.rag.rerank.weight_rerank import WeightRerankRunner


class DataPostProcessor:
    """Dify DataPostProcessor orchestrating Weight/Model reranking + Lost-in-the-Middle ReorderRunner."""

    def __init__(
        self,
        *,
        reranking_mode: str = RerankMode.WEIGHTED_SCORE,
        reranking_model: Optional[RerankingModelConfig] = None,
        weights: Optional[WeightsConfig] = None,
        reorder_enabled: bool = False,
        db: Optional[Session] = None,
    ):
        self.reranking_mode = reranking_mode
        self.reorder_runner = ReorderRunner() if reorder_enabled else None
        self.rerank_runner: Optional[BaseRerankRunner] = None
        if reranking_mode == RerankMode.WEIGHTED_SCORE:
            self.rerank_runner = WeightRerankRunner(weights=weights or WeightsConfig(), db=db)
        elif reranking_mode == RerankMode.RERANKING_MODEL:
            cfg = reranking_model or RerankingModelConfig()
            self.rerank_runner = RerankModelRunner(
                provider=cfg.reranking_provider_name,
                model=cfg.reranking_model_name,
            )

    def invoke(
        self,
        *,
        query: str,
        documents: list[RagDocument],
        score_threshold: Optional[float] = None,
        top_n: Optional[int] = None,
        query_type: QueryType = QueryType.TEXT_QUERY,
    ) -> list[RagDocument]:
        if not documents:
            return []
        docs = list(documents)
        if self.rerank_runner is not None:
            docs = self.rerank_runner.run(
                query=query,
                documents=docs,
                score_threshold=score_threshold,
                top_n=top_n,
                query_type=query_type,
            )
        if self.reorder_runner is not None:
            docs = self.reorder_runner.run(docs)
        return docs
