from __future__ import annotations

import json
import math
import re
import uuid
from typing import Any, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.rag.models import RagDocument
from app.rag.vdb.base import BaseVector

_VALID_TABLE_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+")
_PG_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "how",
        "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "was",
        "what", "when", "where", "which", "who", "why", "will", "with",
    }
)


def _table_name_for_dimension(dimension: int) -> str:
    dim = int(dimension)
    if dim == 1536:
        return "kb_chunk_vectors"
    name = f"kb_vectors_{dim}"
    if not _VALID_TABLE_RE.match(name):
        raise ValueError(f"Invalid vector dimension table name: {name}")
    return name


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return float(dot / (na * nb))


def _or_tsquery_string(query: str) -> str:
    tokens = [t.lower() for t in _FTS_TOKEN_RE.findall(query or "") if len(t) >= 2]
    filtered = [t for t in tokens if t not in _PG_STOPWORDS] or tokens
    clean = [re.sub(r"[^a-z0-9_\u4e00-\u9fff]", "", t) for t in filtered]
    clean = [t for t in dict.fromkeys(clean) if t]
    return " | ".join(clean[:16])


class PactPGVector(BaseVector):
    """Hardened Dify pgvector adapter: parameterized ANY(:document_ids), HNSW <=2000/halfvec,
    stored GIN tsvector FTS returning stored vectors without score collision, and pre-LIMIT thresholding.
    Also provides a pure-SQLite table mirror when running pytest against SQLite."""

    def __init__(self, *, session: Session, kb_id: str, dimension: int = 1536):
        super().__init__(collection_name=kb_id)
        self.session = session
        self.kb_id = kb_id
        self.dimension = int(dimension or 1536)
        self.table_name = _table_name_for_dimension(self.dimension)
        self._dialect = session.get_bind().dialect.name

    def get_type(self) -> str:
        return "pgvector"

    def _ensure_table(self) -> None:
        settings = get_settings()
        m = max(4, min(64, int(settings.PGVECTOR_HNSW_M)))
        ef = max(16, min(512, int(settings.PGVECTOR_HNSW_EF_CONSTRUCTION)))
        if self._dialect == "postgresql":
            self.session.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            use_halfvec = self.dimension > 2000
            col_type = f"halfvec({self.dimension})" if use_halfvec else f"vector({self.dimension})"
            ops_cls = "halfvec_cosine_ops" if use_halfvec else "vector_cosine_ops"
            self.session.execute(
                text(
                    f"""
                    CREATE TABLE IF NOT EXISTS {self.table_name} (
                        id UUID PRIMARY KEY,
                        kb_id VARCHAR(64) NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
                        document_id VARCHAR(64) NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
                        segment_id VARCHAR(64) REFERENCES kb_document_segments(id) ON DELETE CASCADE,
                        is_summary BOOLEAN NOT NULL DEFAULT FALSE,
                        doc_type VARCHAR(32) NOT NULL DEFAULT 'text',
                        meta JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                        text TEXT NOT NULL,
                        search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(text, ''))) STORED,
                        embedding {col_type} NOT NULL
                    )
                    """
                )
            )
            self.session.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS ix_{self.table_name}_scope "
                    f"ON {self.table_name} (kb_id, document_id)"
                )
            )
            self.session.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS ix_{self.table_name}_meta_gin "
                    f"ON {self.table_name} USING gin (meta)"
                )
            )
            self.session.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS ix_{self.table_name}_fts_gin "
                    f"ON {self.table_name} USING gin (search_tsv)"
                )
            )
            if self.dimension <= 4000:
                self.session.execute(
                    text(
                        f"CREATE INDEX IF NOT EXISTS ix_{self.table_name}_hnsw "
                        f"ON {self.table_name} USING hnsw (embedding {ops_cls}) "
                        f"WITH (m = {m}, ef_construction = {ef})"
                    )
                )
            self.session.flush()
        else:
            sqlite_tbl = f"{self.table_name}_sqlite"
            self.session.execute(
                text(
                    f"""
                    CREATE TABLE IF NOT EXISTS {sqlite_tbl} (
                        id TEXT PRIMARY KEY,
                        kb_id TEXT NOT NULL,
                        document_id TEXT NOT NULL,
                        segment_id TEXT,
                        is_summary INTEGER NOT NULL DEFAULT 0,
                        doc_type TEXT NOT NULL DEFAULT 'text',
                        meta TEXT NOT NULL DEFAULT '{{}}',
                        text TEXT NOT NULL,
                        embedding_json TEXT NOT NULL
                    )
                    """
                )
            )
            self.session.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS ix_{sqlite_tbl}_scope "
                    f"ON {sqlite_tbl} (kb_id, document_id)"
                )
            )
            self.session.flush()

    @staticmethod
    def _coerce_uuid(raw_id: Any) -> str:
        try:
            return str(uuid.UUID(str(raw_id)))
        except (ValueError, TypeError):
            return str(uuid.uuid5(uuid.NAMESPACE_URL, str(raw_id)))

    def create(self, texts: list[RagDocument], embeddings: list[list[float]], **kwargs: Any) -> list[str]:
        self._ensure_table()
        return self.add_texts(texts, embeddings, **kwargs)

    def add_texts(
        self, documents: list[RagDocument], embeddings: list[list[float]], **kwargs: Any
    ) -> list[str]:
        if not documents:
            return []
        self._ensure_table()
        pks: list[str] = []

        if self._dialect == "postgresql":
            vec_cast = "halfvec" if self.dimension > 2000 else "vector"
            upsert_sql = text(
                f"""
                INSERT INTO {self.table_name} (
                    id, kb_id, document_id, segment_id, is_summary, doc_type, meta, text, embedding
                ) VALUES (
                    CAST(:id AS uuid),
                    :kb_id,
                    :document_id,
                    :segment_id,
                    :is_summary,
                    :doc_type,
                    CAST(:meta AS jsonb),
                    :text,
                    CAST(:embedding AS {vec_cast})
                )
                ON CONFLICT (id) DO UPDATE SET
                    kb_id = EXCLUDED.kb_id,
                    document_id = EXCLUDED.document_id,
                    segment_id = EXCLUDED.segment_id,
                    is_summary = EXCLUDED.is_summary,
                    doc_type = EXCLUDED.doc_type,
                    meta = EXCLUDED.meta,
                    text = EXCLUDED.text,
                    embedding = EXCLUDED.embedding
                """
            )
        else:
            sqlite_tbl = f"{self.table_name}_sqlite"
            upsert_sql = text(
                f"""
                INSERT INTO {sqlite_tbl} (
                    id, kb_id, document_id, segment_id, is_summary, doc_type, meta, text, embedding_json
                ) VALUES (
                    :id, :kb_id, :document_id, :segment_id, :is_summary, :doc_type, :meta, :text, :embedding
                )
                ON CONFLICT (id) DO UPDATE SET
                    kb_id = excluded.kb_id,
                    document_id = excluded.document_id,
                    segment_id = excluded.segment_id,
                    is_summary = excluded.is_summary,
                    doc_type = excluded.doc_type,
                    meta = excluded.meta,
                    text = excluded.text,
                    embedding_json = excluded.embedding_json
                """
            )

        for doc, vec in zip(documents, embeddings, strict=False):
            meta = dict(doc.metadata or {})
            node_id = str(meta.get("doc_id") or uuid.uuid4())
            pk = self._coerce_uuid(node_id)
            meta.setdefault("doc_id", node_id)
            kb_id = str(meta.get("kb_id") or self.kb_id)
            document_id = str(meta.get("document_id") or "")
            segment_id = meta.get("segment_id")
            is_summary = bool(meta.get("is_summary", False))
            doc_type = str(meta.get("doc_type") or "text")
            vec_literal = "[" + ",".join(f"{float(x):.8f}" for x in vec) + "]"

            self.session.execute(
                upsert_sql,
                {
                    "id": pk,
                    "kb_id": kb_id,
                    "document_id": document_id,
                    "segment_id": segment_id,
                    "is_summary": is_summary if self._dialect == "postgresql" else int(is_summary),
                    "doc_type": doc_type,
                    "meta": json.dumps(meta, ensure_ascii=False),
                    "text": doc.page_content,
                    "embedding": vec_literal if self._dialect == "postgresql" else json.dumps([float(x) for x in vec]),
                },
            )
            pks.append(pk)

        self.session.flush()
        return pks

    def delete_by_ids(self, ids: list[str]) -> None:
        if not ids:
            return
        self._ensure_table()
        coerced = [self._coerce_uuid(i) for i in ids]
        if self._dialect == "postgresql":
            self.session.execute(
                text(f"DELETE FROM {self.table_name} WHERE id = ANY(CAST(:ids AS uuid[]))"),
                {"ids": coerced},
            )
        else:
            sqlite_tbl = f"{self.table_name}_sqlite"
            stmt = text(f"DELETE FROM {sqlite_tbl} WHERE id IN :ids").bindparams(
                bindparam("ids", expanding=True)
            )
            self.session.execute(stmt, {"ids": coerced})
        self.session.flush()

    def delete_by_document_id(self, document_id: str) -> None:
        self._ensure_table()
        tbl = self.table_name if self._dialect == "postgresql" else f"{self.table_name}_sqlite"
        self.session.execute(
            text(f"DELETE FROM {tbl} WHERE kb_id = :kb_id AND document_id = :document_id"),
            {"kb_id": self.kb_id, "document_id": str(document_id)},
        )
        self.session.flush()

    def delete_by_kb_id(self, kb_id: str) -> None:
        self._ensure_table()
        tbl = self.table_name if self._dialect == "postgresql" else f"{self.table_name}_sqlite"
        self.session.execute(
            text(f"DELETE FROM {tbl} WHERE kb_id = :kb_id"),
            {"kb_id": str(kb_id)},
        )
        self.session.flush()

    @staticmethod
    def _parse_vector_text(raw: Any) -> list[float]:
        if raw is None:
            return []
        if isinstance(raw, list):
            return [float(x) for x in raw]
        s = str(raw).strip()
        if s.startswith("[") and s.endswith("]"):
            try:
                return [float(x) for x in json.loads(s)]
            except Exception:
                inner = s[1:-1].strip()
                return [float(x) for x in inner.split(",") if x.strip()] if inner else []
        return []

    def search_by_vector(
        self,
        query_vector: list[float],
        *,
        kb_id: str,
        top_k: int = 6,
        score_threshold: float = 0.0,
        document_ids_filter: Optional[Sequence[str]] = None,
    ) -> list[RagDocument]:
        if not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer")
        if document_ids_filter is not None and len(document_ids_filter) == 0:
            return []

        self._ensure_table()
        threshold = float(score_threshold or 0.0)
        allowed_docs = [str(d) for d in document_ids_filter] if document_ids_filter is not None else None

        if self._dialect == "postgresql":
            vec_cast = "halfvec" if self.dimension > 2000 else "vector"
            vec_literal = "[" + ",".join(f"{float(x):.8f}" for x in query_vector) + "]"
            doc_filter_sql = " AND document_id = ANY(:document_ids)" if allowed_docs is not None else ""
            # Enforce score >= score_threshold in SQL BEFORE LIMIT :top_k
            sql = text(
                f"""
                SELECT meta, text, (1.0 - (embedding <=> CAST(:qvec AS {vec_cast}))) AS score, embedding::text AS vec_text
                FROM {self.table_name}
                WHERE kb_id = :kb_id
                  {doc_filter_sql}
                  AND (1.0 - (embedding <=> CAST(:qvec AS {vec_cast}))) >= :score_threshold
                ORDER BY embedding <=> CAST(:qvec AS {vec_cast}) ASC
                LIMIT :top_k
                """
            )
            params: dict[str, Any] = {
                "kb_id": kb_id,
                "qvec": vec_literal,
                "score_threshold": threshold,
                "top_k": top_k,
            }
            if allowed_docs is not None:
                params["document_ids"] = allowed_docs
            rows = self.session.execute(sql, params).fetchall()
            docs: list[RagDocument] = []
            for meta_val, txt, score, vec_text in rows:
                meta = dict(meta_val) if isinstance(meta_val, dict) else json.loads(meta_val or "{}")
                meta["score"] = float(score)
                docs.append(
                    RagDocument(
                        page_content=txt,
                        vector=self._parse_vector_text(vec_text),
                        metadata=meta,
                    )
                )
            return docs

        # SQLite fallback for deterministic unit/integration tests
        sqlite_tbl = f"{self.table_name}_sqlite"
        if allowed_docs is not None:
            stmt = text(
                f"SELECT meta, text, embedding_json FROM {sqlite_tbl} "
                f"WHERE kb_id = :kb_id AND document_id IN :document_ids"
            ).bindparams(bindparam("document_ids", expanding=True))
            rows = self.session.execute(stmt, {"kb_id": kb_id, "document_ids": allowed_docs}).fetchall()
        else:
            stmt = text(f"SELECT meta, text, embedding_json FROM {sqlite_tbl} WHERE kb_id = :kb_id")
            rows = self.session.execute(stmt, {"kb_id": kb_id}).fetchall()

        scored: list[tuple[float, RagDocument]] = []
        for meta_raw, txt, emb_raw in rows:
            vec = json.loads(emb_raw)
            sim = _cosine_similarity(query_vector, vec)
            if sim >= threshold:
                meta = json.loads(meta_raw or "{}")
                meta["score"] = sim
                scored.append((sim, RagDocument(page_content=txt, vector=vec, metadata=meta)))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:top_k]]

    def search_by_full_text(
        self,
        query: str,
        *,
        kb_id: str,
        top_k: int = 6,
        document_ids_filter: Optional[Sequence[str]] = None,
    ) -> list[RagDocument]:
        if not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer")
        if document_ids_filter is not None and len(document_ids_filter) == 0:
            return []
        clean_query = (query or "").strip()
        if not clean_query:
            return []

        self._ensure_table()
        allowed_docs = [str(d) for d in document_ids_filter] if document_ids_filter is not None else None

        if self._dialect == "postgresql":
            doc_filter_sql = " AND document_id = ANY(:document_ids)" if allowed_docs is not None else ""
            or_query = _or_tsquery_string(clean_query)
            # Use websearch_to_tsquery first, falling back to OR-based to_tsquery so natural-language
            # questions still retrieve matching chunks; ALWAYS return stored embedding and NEVER set metadata["score"].
            sql = text(
                f"""
                WITH tsq AS (
                    SELECT
                        websearch_to_tsquery('english', :q) AS strict_q,
                        CASE WHEN :or_q <> '' THEN to_tsquery('english', :or_q) ELSE websearch_to_tsquery('english', :q) END AS wide_q
                )
                SELECT
                    v.meta,
                    v.text,
                    GREATEST(
                        ts_rank_cd(v.search_tsv, tsq.strict_q) * 2.0,
                        ts_rank_cd(v.search_tsv, tsq.wide_q)
                    ) AS fts_score,
                    v.embedding::text AS vec_text
                FROM {self.table_name} v, tsq
                WHERE v.kb_id = :kb_id
                  {doc_filter_sql}
                  AND (v.search_tsv @@ tsq.strict_q OR v.search_tsv @@ tsq.wide_q)
                ORDER BY fts_score DESC
                LIMIT :top_k
                """
            )
            params: dict[str, Any] = {
                "kb_id": kb_id,
                "q": clean_query,
                "or_q": or_query,
                "top_k": top_k,
            }
            if allowed_docs is not None:
                params["document_ids"] = allowed_docs
            rows = self.session.execute(sql, params).fetchall()
            docs: list[RagDocument] = []
            for meta_val, txt, fts_score, vec_text in rows:
                meta = dict(meta_val) if isinstance(meta_val, dict) else json.loads(meta_val or "{}")
                meta.pop("score", None)
                meta["fts_score"] = float(fts_score or 0.0)
                docs.append(
                    RagDocument(
                        page_content=txt,
                        vector=self._parse_vector_text(vec_text),
                        metadata=meta,
                    )
                )
            return docs

        # SQLite fallback matching exact FTS contract (returns stored vector, sets fts_score, leaves score unset)
        sqlite_tbl = f"{self.table_name}_sqlite"
        if allowed_docs is not None:
            stmt = text(
                f"SELECT meta, text, embedding_json FROM {sqlite_tbl} "
                f"WHERE kb_id = :kb_id AND document_id IN :document_ids"
            ).bindparams(bindparam("document_ids", expanding=True))
            rows = self.session.execute(stmt, {"kb_id": kb_id, "document_ids": allowed_docs}).fetchall()
        else:
            stmt = text(f"SELECT meta, text, embedding_json FROM {sqlite_tbl} WHERE kb_id = :kb_id")
            rows = self.session.execute(stmt, {"kb_id": kb_id}).fetchall()

        q_tokens = [
            t.lower()
            for t in _FTS_TOKEN_RE.findall(clean_query)
            if len(t) >= 2 and t.lower() not in _PG_STOPWORDS
        ] or [t.lower() for t in _FTS_TOKEN_RE.findall(clean_query)]
        q_set = set(q_tokens)
        hits: list[tuple[float, RagDocument]] = []
        for meta_raw, txt, emb_raw in rows:
            txt_lower = (txt or "").lower()
            doc_tokens = set(_FTS_TOKEN_RE.findall(txt_lower))
            overlap = sum(1 for tok in q_set if tok in doc_tokens or tok in txt_lower)
            if overlap == 0:
                continue
            fts_score = overlap / max(1, len(q_set))
            meta = json.loads(meta_raw or "{}")
            meta.pop("score", None)
            meta["fts_score"] = float(fts_score)
            vec = json.loads(emb_raw)
            hits.append((fts_score, RagDocument(page_content=txt, vector=vec, metadata=meta)))
        hits.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in hits[:top_k]]
