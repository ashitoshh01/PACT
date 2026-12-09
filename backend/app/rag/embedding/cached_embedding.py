from __future__ import annotations

from collections import OrderedDict
import hashlib
import threading
import time
from typing import Optional

from sqlalchemy.orm import Session

from app.models.knowledge import KBEmbeddingCache
from app.rag.embedding.base import Embeddings, l2_normalize


class _BoundedQueryVectorCache:
    """Thread-safe bounded TTL cache replacing Redis/pickle query embedding caching."""

    def __init__(self, max_entries: int = 512, ttl_seconds: int = 600):
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._store: OrderedDict[tuple[str, str, str], tuple[float, list[float]]] = OrderedDict()

    def get(self, provider: str, model: str, text_hash: str) -> Optional[list[float]]:
        key = (provider, model, text_hash)
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            exp, vec = entry
            if exp < now:
                self._store.pop(key, None)
                return None
            self._store.move_to_end(key)
            return list(vec)

    def put(self, provider: str, model: str, text_hash: str, vec: list[float]) -> None:
        key = (provider, model, text_hash)
        exp = time.monotonic() + self.ttl_seconds
        with self._lock:
            self._store[key] = (exp, list(vec))
            self._store.move_to_end(key)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)


_QUERY_VECTOR_CACHE = _BoundedQueryVectorCache()


def _text_sha256(text: str) -> str:
    normalized = " ".join((text or "").split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class CacheEmbedding:
    """SHA-256 embedding cache backed by PostgreSQL kb_embedding_cache (zero pickle)."""

    def __init__(self, provider: Embeddings, db: Optional[Session] = None):
        self.provider = provider
        self.db = db

    @property
    def provider_name(self) -> str:
        return self.provider.provider_name

    @property
    def model_name(self) -> str:
        return self.provider.model_name

    @property
    def dimension(self) -> int:
        return self.provider.dimension

    @classmethod
    def get_cached_query_embedding(
        cls,
        provider_name: str,
        model_name: str,
        query: str,
    ) -> Optional[list[float]]:
        return _QUERY_VECTOR_CACHE.get(provider_name, model_name, _text_sha256(query))

    def embed_documents(self, texts: list[str], *, session: Optional[Session] = None) -> list[list[float]]:
        if not texts:
            return []
        db = session or self.db
        hashes = [_text_sha256(t) for t in texts]
        cached_map: dict[str, list[float]] = {}

        if db is not None:
            unique_hashes = list(dict.fromkeys(hashes))
            rows = (
                db.query(KBEmbeddingCache)
                .filter(
                    KBEmbeddingCache.provider_name == self.provider_name,
                    KBEmbeddingCache.model_name == self.model_name,
                    KBEmbeddingCache.hash.in_(unique_hashes),
                )
                .all()
            )
            for row in rows:
                if row.dimension == self.dimension and isinstance(row.embedding_json, list):
                    cached_map[row.hash] = [float(x) for x in row.embedding_json]

        missing_indices: list[int] = []
        missing_texts: list[str] = []
        seen_missing_hashes: set[str] = set()
        for idx, (txt, h) in enumerate(zip(texts, hashes, strict=False)):
            if h not in cached_map and h not in seen_missing_hashes:
                seen_missing_hashes.add(h)
                missing_indices.append(idx)
                missing_texts.append(txt)

        if missing_texts:
            computed = self.provider.embed_documents(missing_texts)
            for idx, vec in zip(missing_indices, computed, strict=False):
                h = hashes[idx]
                norm_vec = l2_normalize([float(x) for x in vec])
                cached_map[h] = norm_vec
                if db is not None:
                    existing = (
                        db.query(KBEmbeddingCache)
                        .filter(
                            KBEmbeddingCache.provider_name == self.provider_name,
                            KBEmbeddingCache.model_name == self.model_name,
                            KBEmbeddingCache.hash == h,
                        )
                        .first()
                    )
                    if existing is None:
                        db.add(
                            KBEmbeddingCache(
                                provider_name=self.provider_name,
                                model_name=self.model_name,
                                hash=h,
                                dimension=len(norm_vec),
                                embedding_json=norm_vec,
                            )
                        )
            if db is not None:
                db.flush()

        return [list(cached_map[h]) for h in hashes]

    def embed_query(self, query: str) -> list[float]:
        q_hash = _text_sha256(query)
        cached = _QUERY_VECTOR_CACHE.get(self.provider_name, self.model_name, q_hash)
        if cached is not None and len(cached) == self.dimension:
            return cached
        vec = l2_normalize([float(x) for x in self.provider.embed_query(query)])
        _QUERY_VECTOR_CACHE.put(self.provider_name, self.model_name, q_hash, vec)
        return vec
