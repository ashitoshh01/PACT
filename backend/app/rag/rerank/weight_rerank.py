from __future__ import annotations

from collections import Counter
import math
from typing import Optional

from sqlalchemy.orm import Session

from app.rag.embedding import CacheEmbedding, resolve_embedding_provider
from app.rag.keyword import JiebaKeywordTableHandler
from app.rag.models import DocType, QueryType, RagDocument, WeightsConfig
from app.rag.rerank.base import BaseRerankRunner


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return max(0.0, min(1.0, float(dot / (na * nb))))


class WeightRerankRunner(BaseRerankRunner):
    """Dify WeightRerankRunner combining Jieba smoothed TF-IDF cosine + vector cosine without ts_rank collision."""

    def __init__(self, *, weights: WeightsConfig, db: Optional[Session] = None):
        self.weights = weights
        self.db = db
        self.keyword_handler = JiebaKeywordTableHandler()

    def run(
        self,
        query: str,
        documents: list[RagDocument],
        score_threshold: Optional[float] = None,
        top_n: Optional[int] = None,
        query_type: QueryType = QueryType.TEXT_QUERY,
    ) -> list[RagDocument]:
        if not documents:
            return []

        unique_docs: list[RagDocument] = []
        seen_identities: set[tuple[str | None, str]] = set()
        for doc in documents:
            meta = doc.metadata or {}
            doc_id = meta.get("doc_id")
            if doc_id:
                if query_type == QueryType.TEXT_QUERY and meta.get("doc_type") not in {None, DocType.TEXT, DocType.SUMMARY}:
                    continue
                src_kb = meta.get("_retrieval_source_kb_id") or meta.get("kb_id")
                identity = (str(src_kb) if src_kb is not None else None, str(doc_id))
                if identity in seen_identities:
                    continue
                seen_identities.add(identity)
                unique_docs.append(doc)
            elif doc not in unique_docs:
                unique_docs.append(doc)

        if not unique_docs:
            return []

        kw_scores = self._calculate_keyword_score(query, unique_docs)
        vec_scores = self._calculate_cosine(query, unique_docs)

        w_vec = float(self.weights.vector_setting.vector_weight)
        w_kw = float(self.weights.keyword_setting.keyword_weight)
        w_sum = w_vec + w_kw
        if w_sum > 0:
            w_vec /= w_sum
            w_kw /= w_sum

        reranked: list[RagDocument] = []
        for doc, s_kw, s_vec in zip(unique_docs, kw_scores, vec_scores, strict=False):
            final_score = w_vec * float(s_vec) + w_kw * float(s_kw)
            if score_threshold is not None and score_threshold > 0.0 and final_score < score_threshold:
                continue
            meta = dict(doc.metadata or {})
            meta["vector_score"] = float(s_vec)
            meta["keyword_score"] = float(s_kw)
            meta["score"] = float(final_score)
            reranked.append(
                RagDocument(
                    page_content=doc.page_content,
                    vector=doc.vector,
                    metadata=meta,
                    provider=doc.provider,
                    children=doc.children,
                    answer=doc.answer,
                )
            )

        reranked.sort(key=lambda d: float((d.metadata or {}).get("score", 0.0)), reverse=True)
        return reranked[:top_n] if top_n else reranked

    def _calculate_keyword_score(self, query: str, documents: list[RagDocument]) -> list[float]:
        query_keywords = self.keyword_handler.extract_keywords(query, max_keywords_per_chunk=20)
        docs_keywords: list[set[str]] = []
        for doc in documents:
            kws = self.keyword_handler.extract_keywords(doc.page_content, max_keywords_per_chunk=20)
            if doc.metadata is not None:
                doc.metadata["keywords"] = sorted(kws)
            docs_keywords.append(kws)

        total_docs = len(documents)
        all_kws = set().union(*docs_keywords) if docs_keywords else set()
        keyword_idf: dict[str, float] = {}
        for kw in all_kws:
            df = sum(1 for dk in docs_keywords if kw in dk)
            keyword_idf[kw] = math.log((1 + total_docs) / (1 + df)) + 1.0

        q_counts = Counter(query_keywords)
        q_tfidf = {kw: cnt * keyword_idf.get(kw, 1.0) for kw, cnt in q_counts.items()}

        def _sparse_cosine(v1: dict[str, float], v2: dict[str, float]) -> float:
            inter = set(v1.keys()) & set(v2.keys())
            if not inter:
                return 0.0
            num = sum(v1[k] * v2[k] for k in inter)
            d1 = math.sqrt(sum(x * x for x in v1.values()))
            d2 = math.sqrt(sum(x * x for x in v2.values()))
            if d1 <= 0.0 or d2 <= 0.0:
                return 0.0
            return max(0.0, min(1.0, float(num / (d1 * d2))))

        scores: list[float] = []
        for dk in docs_keywords:
            d_counts = Counter(dk)
            d_tfidf = {kw: cnt * keyword_idf.get(kw, 0.0) for kw, cnt in d_counts.items()}
            scores.append(_sparse_cosine(q_tfidf, d_tfidf))
        return scores

    def _calculate_cosine(self, query: str, documents: list[RagDocument]) -> list[float]:
        scores: list[float] = []
        query_vec: Optional[list[float]] = None
        vs = self.weights.vector_setting

        for doc in documents:
            meta = doc.metadata or {}
            # FTS hits intentionally omit 'score' (storing 'fts_score' instead) so true cosine is computed from doc.vector
            if "score" in meta and meta["score"] is not None:
                scores.append(max(0.0, min(1.0, float(meta["score"]))))
                continue
            if not doc.vector:
                scores.append(0.0)
                continue
            if query_vec is None:
                query_vec = CacheEmbedding.get_cached_query_embedding(
                    vs.embedding_provider_name, vs.embedding_model_name, query
                )
                if query_vec is None or len(query_vec) != len(doc.vector):
                    emb_prov = resolve_embedding_provider(
                        provider_name=vs.embedding_provider_name,
                        model_name=vs.embedding_model_name,
                        dimension=len(doc.vector),
                    )
                    query_vec = CacheEmbedding(emb_prov, db=self.db).embed_query(query)
            scores.append(_cosine(query_vec, doc.vector))
        return scores
