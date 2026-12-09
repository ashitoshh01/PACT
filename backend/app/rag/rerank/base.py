from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from app.rag.models import QueryType, RagDocument


class BaseRerankRunner(ABC):
    @abstractmethod
    def run(
        self,
        query: str,
        documents: list[RagDocument],
        score_threshold: Optional[float] = None,
        top_n: Optional[int] = None,
        query_type: QueryType = QueryType.TEXT_QUERY,
    ) -> list[RagDocument]:
        """Rerank retrieved candidate RagDocuments."""
