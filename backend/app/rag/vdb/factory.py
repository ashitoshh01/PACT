from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.rag.vdb.base import AbstractVectorFactory, BaseVector
from app.rag.vdb.pgvector_store import PactPGVector
from app.rag.vdb.qdrant_store import QdrantVector


class VectorFactory(AbstractVectorFactory):
    """Selects PactPGVector (default) or QdrantVector via VECTOR_STORE config."""

    def init_vector(
        self,
        *,
        kb_id: str,
        dimension: int = 1536,
        session: Session,
    ) -> BaseVector:
        settings = get_settings()
        store = (settings.VECTOR_STORE or "pgvector").strip().lower()
        if store == "qdrant" and settings.QDRANT_URL.strip():
            return QdrantVector(kb_id=kb_id, dimension=dimension)
        return PactPGVector(session=session, kb_id=kb_id, dimension=dimension)


def get_vector_store(*, kb_id: str, dimension: int = 1536, session: Session) -> BaseVector:
    return VectorFactory().init_vector(kb_id=kb_id, dimension=dimension, session=session)
