"""Dify RAG Knowledge Base tables and pgvector storage

Revision ID: 0004_dify_rag_knowledge_base
Revises: 0003_oauth_nonces_and_claims
Create Date: 2026-12-09

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0004_dify_rag_knowledge_base"
down_revision: Union[str, None] = "0003_oauth_nonces_and_claims"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    op.create_table(
        "knowledge_bases",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("owner_user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "resource_registry_id",
            sa.String(length=64),
            sa.ForeignKey("resource_registry.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("indexing_technique", sa.String(length=32), nullable=False, server_default="high_quality"),
        sa.Column("chunk_structure", sa.String(length=32), nullable=False, server_default="text_model"),
        sa.Column("embedding_provider", sa.String(length=64), nullable=False, server_default="gemini"),
        sa.Column("embedding_model", sa.String(length=120), nullable=False, server_default="gemini-embedding-001"),
        sa.Column("embedding_dimension", sa.Integer(), nullable=False, server_default="1536"),
        sa.Column("retrieval_model_json", sa.JSON(), nullable=False),
        sa.Column("summary_index_setting_json", sa.JSON(), nullable=False),
        sa.Column("default_sensitivity", sa.String(length=32), nullable=False, server_default="internal"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_knowledge_bases_owner", "knowledge_bases", ["owner_user_id"])
    op.create_index("ix_knowledge_bases_registry", "knowledge_bases", ["resource_registry_id"])

    op.create_table(
        "kb_process_rules",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("kb_id", sa.String(length=64), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False, server_default="automatic"),
        sa.Column("rules_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_kb_process_rules_kb", "kb_process_rules", ["kb_id"])

    op.create_table(
        "kb_upload_files",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("kb_id", sa.String(length=64), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("uploaded_by", sa.String(length=64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=120), nullable=False, server_default="application/octet-stream"),
        sa.Column("byte_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("scan_status", sa.String(length=32), nullable=False, server_default="clean"),
        sa.Column("scan_summary_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_kb_upload_files_kb_sha", "kb_upload_files", ["kb_id", "sha256"])

    op.create_table(
        "kb_documents",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("kb_id", sa.String(length=64), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "resource_registry_id",
            sa.String(length=64),
            sa.ForeignKey("resource_registry.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("position", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("data_source_type", sa.String(length=32), nullable=False, server_default="upload_file"),
        sa.Column("source_external_id", sa.String(length=255), nullable=True),
        sa.Column(
            "upload_file_id",
            sa.String(length=64),
            sa.ForeignKey("kb_upload_files.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "process_rule_id",
            sa.String(length=64),
            sa.ForeignKey("kb_process_rules.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("batch_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("doc_form", sa.String(length=32), nullable=False, server_default="text_model"),
        sa.Column("doc_language", sa.String(length=32), nullable=False, server_default="English"),
        sa.Column("doc_metadata_json", sa.JSON(), nullable=False),
        sa.Column("indexing_status", sa.String(length=32), nullable=False, server_default="waiting"),
        sa.Column("status_stage_timestamps_json", sa.JSON(), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("word_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("pending_cleanup_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_kb_documents_kb_status", "kb_documents", ["kb_id", "indexing_status"])
    op.create_index("ix_kb_documents_registry", "kb_documents", ["resource_registry_id"])

    op.create_table(
        "kb_document_segments",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("kb_id", sa.String(length=64), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "document_id", sa.String(length=64), sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("position", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("word_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("keywords_json", sa.JSON(), nullable=False),
        sa.Column("index_node_id", sa.String(length=128), nullable=False),
        sa.Column("index_node_hash", sa.String(length=64), nullable=False),
        sa.Column("hit_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="completed"),
        sa.Column("security_flags_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_kb_segments_doc_pos", "kb_document_segments", ["document_id", "position"])
    op.create_index("ix_kb_segments_node", "kb_document_segments", ["kb_id", "index_node_id"])

    op.create_table(
        "kb_child_chunks",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("kb_id", sa.String(length=64), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "document_id", sa.String(length=64), sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "segment_id",
            sa.String(length=64),
            sa.ForeignKey("kb_document_segments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("word_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("index_node_id", sa.String(length=128), nullable=False),
        sa.Column("index_node_hash", sa.String(length=64), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False, server_default="automatic"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_kb_child_chunks_seg", "kb_child_chunks", ["segment_id", "position"])
    op.create_index("ix_kb_child_chunks_node", "kb_child_chunks", ["kb_id", "index_node_id"])

    op.create_table(
        "kb_segment_summaries",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("kb_id", sa.String(length=64), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "document_id", sa.String(length=64), sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "segment_id",
            sa.String(length=64),
            sa.ForeignKey("kb_document_segments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("summary_content", sa.Text(), nullable=False),
        sa.Column("summary_index_node_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="completed"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_kb_segment_summaries_seg", "kb_segment_summaries", ["segment_id"])
    op.create_index("ix_kb_segment_summaries_node", "kb_segment_summaries", ["kb_id", "summary_index_node_id"])

    op.create_table(
        "kb_keyword_tables",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column(
            "kb_id",
            sa.String(length=64),
            sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("keyword_table_json", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "kb_embedding_cache",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("model_name", sa.String(length=120), nullable=False),
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("hash", sa.String(length=64), nullable=False),
        sa.Column("dimension", sa.Integer(), nullable=False),
        sa.Column("embedding_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("model_name", "provider_name", "hash", name="uq_kb_emb_cache_model_prov_hash"),
    )
    op.create_index("ix_kb_emb_cache_hash", "kb_embedding_cache", ["hash"])

    op.create_table(
        "kb_metadata_fields",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("kb_id", sa.String(length=64), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("type", sa.String(length=16), nullable=False, server_default="string"),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("kb_id", "name", name="uq_kb_metadata_field_name"),
    )
    op.create_index("ix_kb_metadata_fields_kb", "kb_metadata_fields", ["kb_id"])

    op.create_table(
        "kb_document_metadata_bindings",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("kb_id", sa.String(length=64), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "metadata_field_id",
            sa.String(length=64),
            sa.ForeignKey("kb_metadata_fields.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "document_id", sa.String(length=64), sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("metadata_field_id", "document_id", name="uq_kb_doc_meta_binding"),
    )
    op.create_index("ix_kb_doc_meta_bindings_doc", "kb_document_metadata_bindings", ["document_id"])

    op.create_table(
        "kb_retrieval_queries",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("kb_id", sa.String(length=64), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", sa.String(length=64), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("retrieval_method", sa.String(length=32), nullable=False, server_default="hybrid_search"),
        sa.Column("result_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("filtered_out_security_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_kb_retrieval_queries_kb_created", "kb_retrieval_queries", ["kb_id", "created_at"])

    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        op.execute(
            """
            CREATE TABLE kb_chunk_vectors (
                id UUID PRIMARY KEY,
                kb_id VARCHAR(64) NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
                document_id VARCHAR(64) NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
                segment_id VARCHAR(64) REFERENCES kb_document_segments(id) ON DELETE CASCADE,
                is_summary BOOLEAN NOT NULL DEFAULT FALSE,
                doc_type VARCHAR(32) NOT NULL DEFAULT 'text',
                meta JSONB NOT NULL DEFAULT '{}'::jsonb,
                text TEXT NOT NULL,
                search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(text, ''))) STORED,
                embedding vector(1536) NOT NULL
            )
            """
        )
        op.execute("CREATE INDEX ix_kb_vectors_scope ON kb_chunk_vectors (kb_id, document_id)")
        op.execute("CREATE INDEX ix_kb_vectors_meta_gin ON kb_chunk_vectors USING gin (meta)")
        op.execute("CREATE INDEX ix_kb_vectors_fts_gin ON kb_chunk_vectors USING gin (search_tsv)")
        op.execute(
            "CREATE INDEX ix_kb_vectors_hnsw ON kb_chunk_vectors "
            "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TABLE IF EXISTS kb_chunk_vectors")
    op.drop_index("ix_kb_retrieval_queries_kb_created", table_name="kb_retrieval_queries")
    op.drop_table("kb_retrieval_queries")
    op.drop_index("ix_kb_doc_meta_bindings_doc", table_name="kb_document_metadata_bindings")
    op.drop_table("kb_document_metadata_bindings")
    op.drop_index("ix_kb_metadata_fields_kb", table_name="kb_metadata_fields")
    op.drop_table("kb_metadata_fields")
    op.drop_index("ix_kb_emb_cache_hash", table_name="kb_embedding_cache")
    op.drop_table("kb_embedding_cache")
    op.drop_table("kb_keyword_tables")
    op.drop_index("ix_kb_segment_summaries_node", table_name="kb_segment_summaries")
    op.drop_index("ix_kb_segment_summaries_seg", table_name="kb_segment_summaries")
    op.drop_table("kb_segment_summaries")
    op.drop_index("ix_kb_child_chunks_node", table_name="kb_child_chunks")
    op.drop_index("ix_kb_child_chunks_seg", table_name="kb_child_chunks")
    op.drop_table("kb_child_chunks")
    op.drop_index("ix_kb_segments_node", table_name="kb_document_segments")
    op.drop_index("ix_kb_segments_doc_pos", table_name="kb_document_segments")
    op.drop_table("kb_document_segments")
    op.drop_index("ix_kb_documents_registry", table_name="kb_documents")
    op.drop_index("ix_kb_documents_kb_status", table_name="kb_documents")
    op.drop_table("kb_documents")
    op.drop_index("ix_kb_upload_files_kb_sha", table_name="kb_upload_files")
    op.drop_table("kb_upload_files")
    op.drop_index("ix_kb_process_rules_kb", table_name="kb_process_rules")
    op.drop_table("kb_process_rules")
    op.drop_index("ix_knowledge_bases_registry", table_name="knowledge_bases")
    op.drop_index("ix_knowledge_bases_owner", table_name="knowledge_bases")
    op.drop_table("knowledge_bases")
