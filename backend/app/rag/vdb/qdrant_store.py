from __future__ import annotations

import logging
from typing import Any, Optional, Sequence
import uuid

import httpx

from app.core.config import get_settings
from app.rag.models import RagDocument
from app.rag.vdb.base import BaseVector

logger = logging.getLogger(__name__)


class QdrantVector(BaseVector):
    """Optional external Qdrant vector store adapter enabled when VECTOR_STORE=qdrant."""

    def __init__(self, *, kb_id: str, dimension: int = 1536):
        super().__init__(collection_name=f"pact_kb_{kb_id}")
        settings = get_settings()
        self.kb_id = kb_id
        self.dimension = int(dimension or 1536)
        self.base_url = (settings.QDRANT_URL or "").rstrip("/")
        self.api_key = (settings.QDRANT_API_KEY or "").strip()

    def get_type(self) -> str:
        return "qdrant"

    def _headers(self) -> dict[str, str]:
        hdrs = {"Content-Type": "application/json"}
        if self.api_key:
            hdrs["api-key"] = self.api_key
        return hdrs

    def _ensure_collection(self) -> None:
        if not self.base_url:
            raise RuntimeError("QDRANT_URL is required when VECTOR_STORE=qdrant")
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(f"{self.base_url}/collections/{self._collection_name}", headers=self._headers())
            if resp.status_code == 404:
                create_resp = client.put(
                    f"{self.base_url}/collections/{self._collection_name}",
                    headers=self._headers(),
                    json={"vectors": {"size": self.dimension, "distance": "Cosine"}},
                )
                create_resp.raise_for_status()

    def create(self, texts: list[RagDocument], embeddings: list[list[float]], **kwargs: Any) -> list[str]:
        self._ensure_collection()
        return self.add_texts(texts, embeddings, **kwargs)

    def add_texts(
        self, documents: list[RagDocument], embeddings: list[list[float]], **kwargs: Any
    ) -> list[str]:
        if not documents:
            return []
        self._ensure_collection()
        points: list[dict[str, Any]] = []
        pks: list[str] = []
        for doc, vec in zip(documents, embeddings, strict=False):
            raw_id = (doc.metadata or {}).get("doc_id") or str(uuid.uuid4())
            point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, str(raw_id)))
            pks.append(point_id)
            points.append(
                {
                    "id": point_id,
                    "vector": [float(x) for x in vec],
                    "payload": {
                        "page_content": doc.page_content,
                        "metadata": dict(doc.metadata or {}),
                    },
                }
            )
        with httpx.Client(timeout=30.0) as client:
            resp = client.put(
                f"{self.base_url}/collections/{self._collection_name}/points?wait=true",
                headers=self._headers(),
                json={"points": points},
            )
            resp.raise_for_status()
        return pks

    def delete_by_ids(self, ids: list[str]) -> None:
        if not ids or not self.base_url:
            return
        point_ids = [str(uuid.uuid5(uuid.NAMESPACE_URL, str(i))) for i in ids]
        with httpx.Client(timeout=15.0) as client:
            client.post(
                f"{self.base_url}/collections/{self._collection_name}/points/delete?wait=true",
                headers=self._headers(),
                json={"points": point_ids},
            )

    def delete_by_document_id(self, document_id: str) -> None:
        if not self.base_url:
            return
        with httpx.Client(timeout=15.0) as client:
            client.post(
                f"{self.base_url}/collections/{self._collection_name}/points/delete?wait=true",
                headers=self._headers(),
                json={
                    "filter": {
                        "must": [{"key": "metadata.document_id", "match": {"value": str(document_id)}}]
                    }
                },
            )

    def delete_by_kb_id(self, kb_id: str) -> None:
        if not self.base_url:
            return
        with httpx.Client(timeout=15.0) as client:
            client.delete(
                f"{self.base_url}/collections/{self._collection_name}",
                headers=self._headers(),
            )

    def search_by_vector(
        self,
        query_vector: list[float],
        *,
        kb_id: str,
        top_k: int = 6,
        score_threshold: float = 0.0,
        document_ids_filter: Optional[Sequence[str]] = None,
    ) -> list[RagDocument]:
        if document_ids_filter is not None and len(document_ids_filter) == 0:
            return []
        self._ensure_collection()
        body: dict[str, Any] = {
            "vector": [float(x) for x in query_vector],
            "limit": top_k,
            "score_threshold": float(score_threshold or 0.0),
            "with_payload": True,
            "with_vector": True,
        }
        if document_ids_filter is not None:
            body["filter"] = {
                "must": [{"key": "metadata.document_id", "match": {"any": [str(d) for d in document_ids_filter]}}]
            }
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                f"{self.base_url}/collections/{self._collection_name}/points/search",
                headers=self._headers(),
                json=body,
            )
            resp.raise_for_status()
            results = resp.json().get("result", [])
        docs: list[RagDocument] = []
        for hit in results:
            payload = hit.get("payload") or {}
            meta = dict(payload.get("metadata") or {})
            meta["score"] = float(hit.get("score") or 0.0)
            docs.append(
                RagDocument(
                    page_content=str(payload.get("page_content") or ""),
                    vector=hit.get("vector"),
                    metadata=meta,
                )
            )
        return docs

    def search_by_full_text(
        self,
        query: str,
        *,
        kb_id: str,
        top_k: int = 6,
        document_ids_filter: Optional[Sequence[str]] = None,
    ) -> list[RagDocument]:
        if document_ids_filter is not None and len(document_ids_filter) == 0:
            return []
        self._ensure_collection()
        must: list[dict[str, Any]] = [{"key": "page_content", "match": {"text": query}}]
        if document_ids_filter is not None:
            must.append({"key": "metadata.document_id", "match": {"any": [str(d) for d in document_ids_filter]}})
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                f"{self.base_url}/collections/{self._collection_name}/points/scroll",
                headers=self._headers(),
                json={"filter": {"must": must}, "limit": top_k, "with_payload": True, "with_vector": True},
            )
            resp.raise_for_status()
            points = resp.json().get("result", {}).get("points", [])
        docs: list[RagDocument] = []
        for pt in points:
            payload = pt.get("payload") or {}
            meta = dict(payload.get("metadata") or {})
            meta.pop("score", None)
            meta["fts_score"] = 0.5
            docs.append(
                RagDocument(
                    page_content=str(payload.get("page_content") or ""),
                    vector=pt.get("vector"),
                    metadata=meta,
                )
            )
        return docs
