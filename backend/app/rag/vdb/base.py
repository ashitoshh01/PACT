from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.rag.models import RagDocument


class BaseVector(ABC):
    """PACT vector store interface adapted from Dify core.rag.datasource.vdb.vector_base."""

    def __init__(self, collection_name: str):
        self._collection_name = collection_name

    @abstractmethod
    def get_type(self) -> str:
        """Return vector backend identifier."""

    @abstractmethod
    def create(self, texts: list[RagDocument], embeddings: list[list[float]], **kwargs: Any) -> list[str]:
        """Ensure vector collection/table exists and upsert documents with embeddings."""

    @abstractmethod
    def add_texts(
        self, documents: list[RagDocument], embeddings: list[list[float]], **kwargs: Any
    ) -> list[str]:
        """Upsert documents and their embeddings."""

    @abstractmethod
    def delete_by_ids(self, ids: list[str]) -> None:
        """Delete vector rows by primary ID / index_node_id."""

    @abstractmethod
    def delete_by_document_id(self, document_id: str) -> None:
        """Delete all vectors belonging to a document."""

    @abstractmethod
    def delete_by_kb_id(self, kb_id: str) -> None:
        """Delete all vectors belonging to a knowledge base."""

    @abstractmethod
    def search_by_vector(
        self,
        query_vector: list[float],
        *,
        kb_id: str,
        top_k: int = 6,
        score_threshold: float = 0.0,
        document_ids_filter: Optional[Sequence[str]] = None,
    ) -> list[RagDocument]:
        """Execute cosine-similarity nearest-neighbor search scoped by kb_id and allowed document IDs."""

    @abstractmethod
    def search_by_full_text(
        self,
        query: str,
        *,
        kb_id: str,
        top_k: int = 6,
        document_ids_filter: Optional[Sequence[str]] = None,
    ) -> list[RagDocument]:
        """Execute full-text search returning stored embeddings + fts_score without setting metadata['score']."""


class AbstractVectorFactory(ABC):
    @abstractmethod
    def init_vector(
        self,
        *,
        kb_id: str,
        dimension: int,
        session: Session,
    ) -> BaseVector:
        """Initialize a vector store handle for a KnowledgeBase."""
