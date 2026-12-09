from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.common import new_id, utcnow


class KnowledgeBase(Base):
    __tablename__ = "knowledge_bases"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kb"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    owner_user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    resource_registry_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("resource_registry.id", ondelete="SET NULL"), nullable=True
    )
    indexing_technique: Mapped[str] = mapped_column(String(32), nullable=False, default="high_quality")
    chunk_structure: Mapped[str] = mapped_column(String(32), nullable=False, default="text_model")
    embedding_provider: Mapped[str] = mapped_column(String(64), nullable=False, default="gemini")
    embedding_model: Mapped[str] = mapped_column(String(120), nullable=False, default="gemini-embedding-001")
    embedding_dimension: Mapped[int] = mapped_column(Integer, nullable=False, default=1536)
    retrieval_model_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    summary_index_setting_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    default_sensitivity: Mapped[str] = mapped_column(String(32), nullable=False, default="internal")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    documents: Mapped[list["KBDocument"]] = relationship(
        back_populates="knowledge_base", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_knowledge_bases_owner", "owner_user_id"),
        Index("ix_knowledge_bases_registry", "resource_registry_id"),
    )


class KBProcessRule(Base):
    __tablename__ = "kb_process_rules"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kpr"))
    kb_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="automatic")
    rules_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (Index("ix_kb_process_rules_kb", "kb_id"),)


class KBUploadFile(Base):
    __tablename__ = "kb_upload_files"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kbu"))
    kb_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    uploaded_by: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False, default="application/octet-stream")
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    scan_status: Mapped[str] = mapped_column(String(32), nullable=False, default="clean")
    scan_summary_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_kb_upload_files_kb_sha", "kb_id", "sha256"),
    )


class KBDocument(Base):
    __tablename__ = "kb_documents"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kbd"))
    kb_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    resource_registry_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("resource_registry.id", ondelete="SET NULL"), nullable=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    data_source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="upload_file")
    source_external_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    upload_file_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("kb_upload_files.id", ondelete="SET NULL"), nullable=True
    )
    process_rule_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("kb_process_rules.id", ondelete="SET NULL"), nullable=True
    )
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    doc_form: Mapped[str] = mapped_column(String(32), nullable=False, default="text_model")
    doc_language: Mapped[str] = mapped_column(String(32), nullable=False, default="English")
    doc_metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    indexing_status: Mapped[str] = mapped_column(String(32), nullable=False, default="waiting")
    status_stage_timestamps_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pending_cleanup_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    knowledge_base: Mapped["KnowledgeBase"] = relationship(back_populates="documents")
    segments: Mapped[list["KBDocumentSegment"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_kb_documents_kb_status", "kb_id", "indexing_status"),
        Index("ix_kb_documents_registry", "resource_registry_id"),
    )


class KBDocumentSegment(Base):
    __tablename__ = "kb_document_segments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kbs"))
    kb_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    keywords_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    index_node_id: Mapped[str] = mapped_column(String(128), nullable=False)
    index_node_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    security_flags_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    document: Mapped["KBDocument"] = relationship(back_populates="segments")
    child_chunks: Mapped[list["KBChildChunk"]] = relationship(
        back_populates="segment", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_kb_segments_doc_pos", "document_id", "position"),
        Index("ix_kb_segments_node", "kb_id", "index_node_id"),
    )


class KBChildChunk(Base):
    __tablename__ = "kb_child_chunks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kbc"))
    kb_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    segment_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("kb_document_segments.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    index_node_id: Mapped[str] = mapped_column(String(128), nullable=False)
    index_node_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False, default="automatic")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    segment: Mapped["KBDocumentSegment"] = relationship(back_populates="child_chunks")

    __table_args__ = (
        Index("ix_kb_child_chunks_seg", "segment_id", "position"),
        Index("ix_kb_child_chunks_node", "kb_id", "index_node_id"),
    )


class KBSegmentSummary(Base):
    __tablename__ = "kb_segment_summaries"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kbm"))
    kb_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    segment_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("kb_document_segments.id", ondelete="CASCADE"), nullable=False
    )
    summary_content: Mapped[str] = mapped_column(Text, nullable=False)
    summary_index_node_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        Index("ix_kb_segment_summaries_seg", "segment_id"),
        Index("ix_kb_segment_summaries_node", "kb_id", "summary_index_node_id"),
    )


class KBKeywordTable(Base):
    __tablename__ = "kb_keyword_tables"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kbk"))
    kb_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    keyword_table_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class KBEmbeddingCache(Base):
    __tablename__ = "kb_embedding_cache"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kbe"))
    model_name: Mapped[str] = mapped_column(String(120), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(64), nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding_json: Mapped[list] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("model_name", "provider_name", "hash", name="uq_kb_emb_cache_model_prov_hash"),
        Index("ix_kb_emb_cache_hash", "hash"),
    )


class KBMetadataField(Base):
    __tablename__ = "kb_metadata_fields"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kbf"))
    kb_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[str] = mapped_column(String(16), nullable=False, default="string")
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("kb_id", "name", name="uq_kb_metadata_field_name"),
        Index("ix_kb_metadata_fields_kb", "kb_id"),
    )


class KBDocumentMetadataBinding(Base):
    __tablename__ = "kb_document_metadata_bindings"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kbb"))
    kb_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    metadata_field_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("kb_metadata_fields.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("metadata_field_id", "document_id", name="uq_kb_doc_meta_binding"),
        Index("ix_kb_doc_meta_bindings_doc", "document_id"),
    )


class KBRetrievalQuery(Base):
    __tablename__ = "kb_retrieval_queries"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("kbq"))
    kb_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    retrieval_method: Mapped[str] = mapped_column(String(32), nullable=False, default="hybrid_search")
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    filtered_out_security_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_kb_retrieval_queries_kb_created", "kb_id", "created_at"),
    )
