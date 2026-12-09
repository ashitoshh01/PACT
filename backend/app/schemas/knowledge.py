from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app.rag.models import ProcessRuleConfig, RetrievalSettings, SummaryIndexSetting
from app.rag.retrieval.metadata_filter import MetadataFilteringCondition


class KBCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    indexing_technique: Literal["high_quality", "economy"] = "high_quality"
    chunk_structure: Literal["text_model", "qa_model", "hierarchical_model"] = "text_model"
    embedding_provider: Optional[str] = Field(default=None, max_length=64)
    embedding_model: Optional[str] = Field(default=None, max_length=120)
    embedding_dimension: Optional[int] = Field(default=None, ge=64, le=4096)
    retrieval_model: RetrievalSettings = Field(default_factory=RetrievalSettings)
    summary_index_setting: SummaryIndexSetting = Field(default_factory=SummaryIndexSetting)
    default_sensitivity: Literal["public", "internal", "confidential", "restricted"] = "internal"


class KBUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    indexing_technique: Optional[Literal["high_quality", "economy"]] = None
    chunk_structure: Optional[Literal["text_model", "qa_model", "hierarchical_model"]] = None
    retrieval_model: Optional[RetrievalSettings] = None
    summary_index_setting: Optional[SummaryIndexSetting] = None
    default_sensitivity: Optional[Literal["public", "internal", "confidential", "restricted"]] = None
    is_active: Optional[bool] = None


class KBResponse(BaseModel):
    id: str
    name: str
    description: str
    owner_user_id: str
    resource_registry_id: Optional[str] = None
    indexing_technique: str
    chunk_structure: str
    embedding_provider: str
    embedding_model: str
    embedding_dimension: int
    retrieval_model: dict[str, Any]
    summary_index_setting: dict[str, Any]
    default_sensitivity: str
    is_active: bool
    document_count: int = 0
    total_tokens: int = 0
    user_relation: str = "owner"
    created_at: str
    updated_at: str


class KBDocumentResponse(BaseModel):
    id: str
    kb_id: str
    resource_registry_id: Optional[str] = None
    position: int
    data_source_type: str
    source_external_id: Optional[str] = None
    name: str
    doc_form: str
    doc_language: str
    doc_metadata: dict[str, Any]
    indexing_status: str
    status_stage_timestamps: dict[str, Any]
    word_count: int
    tokens: int
    error_message: Optional[str] = None
    enabled: bool
    archived: bool
    sensitivity: str = "internal"
    is_injection_suspect: bool = False
    external_untrusted_source: bool = False
    web_view_link: Optional[str] = None
    segment_count: int = 0
    created_by: str
    created_at: str
    updated_at: str


class KBChildChunkResponse(BaseModel):
    id: str
    kb_id: str
    document_id: str
    segment_id: str
    position: int
    content: str
    word_count: int
    index_node_id: str
    type: str
    created_at: str


class KBSegmentResponse(BaseModel):
    id: str
    kb_id: str
    document_id: str
    position: int
    content: str
    answer: Optional[str] = None
    word_count: int
    tokens: int
    keywords: list[str]
    index_node_id: str
    hit_count: int
    enabled: bool
    status: str
    security_flags: dict[str, Any]
    summary: Optional[str] = None
    child_chunks: list[KBChildChunkResponse] = Field(default_factory=list)
    created_at: str
    updated_at: str


class KBSegmentCreateRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=25000)
    answer: Optional[str] = Field(default=None, max_length=15000)
    keywords: Optional[list[str]] = None
    enabled: bool = True


class KBSegmentUpdateRequest(BaseModel):
    content: Optional[str] = Field(default=None, min_length=1, max_length=25000)
    answer: Optional[str] = Field(default=None, max_length=15000)
    keywords: Optional[list[str]] = None
    enabled: Optional[bool] = None


class KBChildChunkCreateRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=8000)


class GoogleImportItem(BaseModel):
    source_type: Literal["google_doc", "google_sheet", "gmail_thread"]
    external_id: str = Field(..., min_length=1, max_length=255)
    title: Optional[str] = Field(default=None, max_length=255)
    sensitivity: Optional[Literal["public", "internal", "confidential", "restricted"]] = None
    external_untrusted_source: Optional[bool] = None
    web_view_link: Optional[str] = Field(default=None, max_length=512)


class SyncGoogleKBRequest(BaseModel):
    items: list[GoogleImportItem] = Field(..., min_length=1, max_length=25)
    doc_form: Optional[Literal["text_model", "qa_model", "hierarchical_model"]] = None
    doc_language: str = Field(default="English", max_length=32)
    mode: Literal["automatic", "custom"] = "automatic"
    process_rule: ProcessRuleConfig = Field(default_factory=ProcessRuleConfig)
    run_sync: bool = True


class MetadataFieldCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    type: Literal["string", "number", "time"] = "string"


class KBMetadataFieldResponse(BaseModel):
    id: str
    kb_id: str
    name: str
    type: str
    created_by: str
    created_at: str


class DocMetadataBindRequest(BaseModel):
    metadata: dict[str, Any] = Field(default_factory=dict)


class HitTestingRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=4000)
    retrieval_model: Optional[RetrievalSettings] = None
    top_k: Optional[int] = Field(default=None, ge=1, le=50)
    score_threshold: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    metadata_filtering_mode: Optional[Literal["disabled", "manual", "automatic"]] = None
    metadata_filtering_conditions: Optional[MetadataFilteringCondition] = None
    reorder_enabled: Optional[bool] = None


class HitTestingHitResponse(BaseModel):
    position: int
    kb_id: str
    kb_name: str
    document_id: str
    document_name: str
    segment_id: str
    score: float
    vector_score: Optional[float] = None
    keyword_score: Optional[float] = None
    fts_score: Optional[float] = None
    sensitivity: str
    tainted: bool
    taint_tags: list[str]
    content: str
    answer: Optional[str] = None
    summary: Optional[str] = None
    child_chunks: list[dict[str, Any]]
    provenance_id: Optional[str] = None
    web_view_link: Optional[str] = None


class HitTestingResponse(BaseModel):
    query: str
    kb_id: str
    hits: list[HitTestingHitResponse]
    filtered_out_security_count: int
    any_tainted: bool
    max_sensitivity: str
    metadata_filter_applied: bool
    metadata_conditions: Optional[dict[str, Any]] = None
    latency_ms: float


class KBQueryLogResponse(BaseModel):
    id: str
    kb_id: str
    task_id: Optional[str] = None
    user_id: str
    query_text: str
    retrieval_method: str
    result_count: int
    filtered_out_security_count: int
    latency_ms: float
    created_at: str
