from __future__ import annotations

from abc import ABC, abstractmethod
import math


def l2_normalize(vector: list[float]) -> list[float]:
    """Return an L2-normalized copy of a dense float vector."""
    norm_sq = sum(x * x for x in vector)
    if norm_sq <= 0.0:
        return list(vector)
    norm = math.sqrt(norm_sq)
    return [float(x) / norm for x in vector]


class Embeddings(ABC):
    """PACT embedding interface adapted from Dify core.rag.embedding.embedding_base."""

    provider_name: str = "base"
    model_name: str = "base"
    dimension: int = 1536

    @abstractmethod
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of indexable document texts."""

    @abstractmethod
    def embed_query(self, text: str) -> list[float]:
        """Embed a single retrieval query."""
