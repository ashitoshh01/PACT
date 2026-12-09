from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
import hashlib
import threading
from typing import Iterator, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.common import utcnow
from app.models.knowledge import KBDocumentSegment, KBKeywordTable
from app.rag.keyword.jieba_handler import JiebaKeywordTableHandler
from app.rag.models import RagDocument

_IN_PROCESS_KB_LOCKS_GUARD = threading.Lock()
_IN_PROCESS_KB_LOCKS: dict[str, threading.Lock] = {}


def _get_process_lock(kb_id: str) -> threading.Lock:
    with _IN_PROCESS_KB_LOCKS_GUARD:
        lock = _IN_PROCESS_KB_LOCKS.get(kb_id)
        if lock is None:
            lock = threading.Lock()
            _IN_PROCESS_KB_LOCKS[kb_id] = lock
        return lock


@contextmanager
def kb_keyword_lock(db: Session, kb_id: str) -> Iterator[None]:
    """PostgreSQL advisory lock + process lock replacing Redis keyword locks."""
    proc_lock = _get_process_lock(kb_id)
    proc_lock.acquire()
    dialect = db.get_bind().dialect.name
    advisory_key = int.from_bytes(hashlib.sha256(f"kb_kw:{kb_id}".encode("utf-8")).digest()[:8], "big", signed=True)
    acquired_pg = False
    try:
        if dialect == "postgresql":
            res = db.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": advisory_key}).scalar()
            acquired_pg = bool(res)
        yield
    finally:
        if acquired_pg:
            try:
                db.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": advisory_key})
            except Exception:
                pass
        proc_lock.release()


class JiebaKeywordIndex:
    """Dify Economy keyword inverted-index persisted in kb_keyword_tables."""

    def __init__(self, *, session: Session, kb_id: str):
        self.session = session
        self.kb_id = kb_id
        self.handler = JiebaKeywordTableHandler()

    def _get_or_create_row(self) -> KBKeywordTable:
        row = self.session.query(KBKeywordTable).filter(KBKeywordTable.kb_id == self.kb_id).first()
        if row is None:
            row = KBKeywordTable(kb_id=self.kb_id, keyword_table_json={})
            self.session.add(row)
            self.session.flush()
        return row

    def add_segments(self, segments: list[KBDocumentSegment], max_keywords_per_chunk: int = 10) -> None:
        if not segments:
            return
        with kb_keyword_lock(self.session, self.kb_id):
            row = self._get_or_create_row()
            table: dict[str, list[str]] = {
                k: list(v) for k, v in (row.keyword_table_json or {}).items()
            }
            for seg in segments:
                kws = sorted(self.handler.extract_keywords(seg.content, max_keywords_per_chunk))
                seg.keywords_json = kws
                for kw in kws:
                    bucket = table.setdefault(kw, [])
                    if seg.index_node_id not in bucket:
                        bucket.append(seg.index_node_id)
            row.keyword_table_json = table
            row.updated_at = utcnow()
            self.session.flush()

    def delete_node_ids(self, node_ids: Sequence[str]) -> None:
        if not node_ids:
            return
        target = set(node_ids)
        with kb_keyword_lock(self.session, self.kb_id):
            row = self.session.query(KBKeywordTable).filter(KBKeywordTable.kb_id == self.kb_id).first()
            if row is None:
                return
            updated: dict[str, list[str]] = {}
            for kw, ids in (row.keyword_table_json or {}).items():
                kept = [nid for nid in ids if nid not in target]
                if kept:
                    updated[kw] = kept
            row.keyword_table_json = updated
            row.updated_at = utcnow()
            self.session.flush()

    def search(
        self,
        query: str,
        *,
        top_k: int = 6,
        allowed_document_ids: Optional[Sequence[str]] = None,
    ) -> list[RagDocument]:
        if allowed_document_ids is not None and len(allowed_document_ids) == 0:
            return []
        row = self.session.query(KBKeywordTable).filter(KBKeywordTable.kb_id == self.kb_id).first()
        if row is None or not row.keyword_table_json:
            return []

        q_keywords = self.handler.extract_keywords(query, max_keywords_per_chunk=20)
        if not q_keywords:
            return []

        table = row.keyword_table_json or {}
        hit_counts: dict[str, int] = defaultdict(int)
        for kw in q_keywords:
            for node_id in table.get(kw, []):
                hit_counts[node_id] += 1

        if not hit_counts:
            return []

        q_stmt = self.session.query(KBDocumentSegment).filter(
            KBDocumentSegment.kb_id == self.kb_id,
            KBDocumentSegment.enabled.is_(True),
            KBDocumentSegment.status == "completed",
            KBDocumentSegment.index_node_id.in_(list(hit_counts.keys())),
        )
        if allowed_document_ids is not None:
            q_stmt = q_stmt.filter(KBDocumentSegment.document_id.in_(list(allowed_document_ids)))

        segments = q_stmt.all()
        max_hits = max(1, len(q_keywords))
        scored: list[tuple[float, RagDocument]] = []
        for seg in segments:
            score = min(1.0, float(hit_counts.get(seg.index_node_id, 0)) / max_hits)
            scored.append(
                (
                    score,
                    RagDocument(
                        page_content=seg.content,
                        metadata={
                            "doc_id": seg.index_node_id,
                            "document_id": seg.document_id,
                            "segment_id": seg.id,
                            "kb_id": self.kb_id,
                            "doc_type": "text",
                            "score": score,
                        },
                    ),
                )
            )
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:top_k]]
