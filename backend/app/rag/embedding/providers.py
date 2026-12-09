from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Any

import httpx

from app.core.config import get_settings
from app.rag.embedding.base import Embeddings, l2_normalize

logger = logging.getLogger(__name__)
_WORD_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")


class DeterministicEmbeddingProvider(Embeddings):
    """Deterministic L2-normalized sparse-hashed dense embeddings for offline/test execution."""

    def __init__(self, dimension: int = 1536, model_name: str = "deterministic-hash-v1"):
        self.provider_name = "deterministic"
        self.model_name = model_name
        self.dimension = max(64, int(dimension))

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimension
        tokens = _WORD_RE.findall((text or "").lower())
        if not tokens:
            vec[0] = 1.0
            return vec

        # Add unigrams + character trigrams for robust semantic + substring similarity in offline mode
        features: list[tuple[str, float]] = []
        for tok in tokens:
            features.append((f"w:{tok}", 2.0))
            if len(tok) >= 4:
                for i in range(len(tok) - 2):
                    features.append((f"g:{tok[i:i+3]}", 0.5))
        for i in range(len(tokens) - 1):
            features.append((f"b:{tokens[i]}_{tokens[i+1]}", 1.5))

        for feat, weight in features:
            digest = hashlib.sha256(feat.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimension
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight
        return l2_normalize(vec)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed_one(text)


class GeminiEmbeddingProvider(Embeddings):
    """Direct Gemini Embeddings provider using embedContent / batchEmbedContents."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model_name: str | None = None,
        dimension: int | None = None,
        timeout: float = 30.0,
    ):
        settings = get_settings()
        self.provider_name = "gemini"
        self.api_key = (api_key if api_key is not None else settings.effective_gemini_api_key).strip()
        self.model_name = (model_name or settings.GEMINI_EMBEDDING_MODEL or "gemini-embedding-001").strip()
        self.dimension = int(dimension or settings.GEMINI_EMBEDDING_DIMENSIONS or 1536)
        self.timeout = timeout

    def _model_path(self) -> str:
        return self.model_name if self.model_name.startswith("models/") else f"models/{self.model_name}"

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured for GeminiEmbeddingProvider")
        model_path = self._model_path()
        url = f"https://generativelanguage.googleapis.com/v1beta/{model_path}:batchEmbedContents"
        results: list[list[float]] = []
        # Gemini batchEmbedContents allows up to 100 requests per call
        for start in range(0, len(texts), 50):
            batch = texts[start : start + 50]
            requests_payload: list[dict[str, Any]] = [
                {
                    "model": model_path,
                    "content": {"parts": [{"text": t or " "}]},
                    "taskType": "RETRIEVAL_DOCUMENT",
                    "outputDimensionality": self.dimension,
                }
                for t in batch
            ]
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, params={"key": self.api_key}, json={"requests": requests_payload})
                resp.raise_for_status()
                data = resp.json()
            for item in data.get("embeddings", []):
                vals = [float(v) for v in item.get("values", [])]
                results.append(l2_normalize(vals))
        return results

    def embed_query(self, text: str) -> list[float]:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured for GeminiEmbeddingProvider")
        model_path = self._model_path()
        url = f"https://generativelanguage.googleapis.com/v1beta/{model_path}:embedContent"
        payload = {
            "model": model_path,
            "content": {"parts": [{"text": text or " "}]},
            "taskType": "RETRIEVAL_QUERY",
            "outputDimensionality": self.dimension,
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, params={"key": self.api_key}, json=payload)
            resp.raise_for_status()
            data = resp.json()
        vals = [float(v) for v in data.get("embedding", {}).get("values", [])]
        return l2_normalize(vals)


class OllamaEmbeddingProvider(Embeddings):
    """Local Ollama embedding provider using /api/embed."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model_name: str | None = None,
        dimension: int = 768,
        timeout: float = 45.0,
    ):
        settings = get_settings()
        self.provider_name = "ollama"
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model_name = (model_name or settings.OLLAMA_EMBEDDING_MODEL or "nomic-embed-text").strip()
        self.dimension = int(dimension)
        self.timeout = timeout

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                f"{self.base_url}/api/embed",
                json={"model": self.model_name, "input": [t or " " for t in texts]},
            )
            resp.raise_for_status()
            data = resp.json()
        vectors = data.get("embeddings") or []
        return [l2_normalize([float(x) for x in vec]) for vec in vectors]

    def embed_query(self, text: str) -> list[float]:
        vecs = self.embed_documents([text])
        return vecs[0] if vecs else [0.0] * self.dimension


class OpenAIEmbeddingProvider(Embeddings):
    """OpenAI-compatible /v1/embeddings provider."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model_name: str | None = None,
        dimension: int | None = None,
        timeout: float = 30.0,
    ):
        settings = get_settings()
        self.provider_name = "openai"
        self.api_key = (api_key if api_key is not None else settings.effective_openai_api_key).strip()
        self.base_url = (base_url or settings.OPENAI_BASE_URL).rstrip("/")
        self.model_name = (model_name or settings.OPENAI_EMBEDDING_MODEL or "text-embedding-3-small").strip()
        self.dimension = int(dimension or settings.PGVECTOR_DIMENSION or 1536)
        self.timeout = timeout

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured for OpenAIEmbeddingProvider")
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                f"{self.base_url}/embeddings",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json={"model": self.model_name, "input": [t or " " for t in texts], "dimensions": self.dimension},
            )
            resp.raise_for_status()
            data = resp.json()
        items = sorted(data.get("data", []), key=lambda x: x.get("index", 0))
        return [l2_normalize([float(x) for x in item.get("embedding", [])]) for item in items]

    def embed_query(self, text: str) -> list[float]:
        vecs = self.embed_documents([text])
        return vecs[0] if vecs else [0.0] * self.dimension


class FallbackEmbeddingProvider(Embeddings):
    """Resilient embedding wrapper failing over to DeterministicEmbeddingProvider if remote providers are offline."""

    def __init__(self, primary: Embeddings, fallback: Embeddings):
        self.primary = primary
        self.fallback = fallback
        self.provider_name = primary.provider_name
        self.model_name = primary.model_name
        self.dimension = primary.dimension

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        try:
            vecs = self.primary.embed_documents(texts)
            if len(vecs) == len(texts) and (not vecs or len(vecs[0]) == self.dimension):
                return vecs
        except Exception as exc:
            logger.warning("Primary embedding provider '%s' failed (%s); falling back to '%s'.", self.primary.provider_name, exc, self.fallback.provider_name)
        return self.fallback.embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        try:
            vec = self.primary.embed_query(text)
            if vec and len(vec) == self.dimension:
                return vec
        except Exception as exc:
            logger.warning("Primary query embedding provider '%s' failed (%s); falling back.", self.primary.provider_name, exc)
        return self.fallback.embed_query(text)


def resolve_embedding_provider(
    provider_name: str | None = None,
    model_name: str | None = None,
    dimension: int | None = None,
) -> Embeddings:
    """Resolve configured embedding provider with safe deterministic fallback when keys/hosts are unavailable."""
    settings = get_settings()
    dim = int(dimension or settings.PGVECTOR_DIMENSION or 1536)
    prov = (provider_name or settings.EMBEDDING_PROVIDER or "gemini").strip().lower()
    primary_llm = settings.effective_primary_llm

    if prov == "deterministic" or primary_llm == "deterministic":
        return DeterministicEmbeddingProvider(dimension=dim, model_name=model_name or "deterministic-hash-v1")

    fallback = DeterministicEmbeddingProvider(dimension=dim)
    if prov == "gemini":
        if not settings.effective_gemini_api_key:
            return fallback
        return FallbackEmbeddingProvider(
            GeminiEmbeddingProvider(model_name=model_name, dimension=dim),
            fallback,
        )
    if prov == "ollama":
        return FallbackEmbeddingProvider(
            OllamaEmbeddingProvider(model_name=model_name, dimension=dim),
            fallback,
        )
    if prov in ("openai", "gpt"):
        if not settings.effective_openai_api_key:
            return fallback
        return FallbackEmbeddingProvider(
            OpenAIEmbeddingProvider(model_name=model_name, dimension=dim),
            fallback,
        )
    return fallback
