from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class DocType(StrEnum):
    TEXT = "text"
    IMAGE = "image"
    SUMMARY = "summary"


class QueryType(StrEnum):
    TEXT_QUERY = "text_query"
    IMAGE_QUERY = "image_query"


class IndexStructureType(StrEnum):
    PARAGRAPH_INDEX = "text_model"
    QA_INDEX = "qa_model"
    PARENT_CHILD_INDEX = "hierarchical_model"


class IndexTechniqueType(StrEnum):
    HIGH_QUALITY = "high_quality"
    ECONOMY = "economy"


class ParentMode(StrEnum):
    FULL_DOC = "full-doc"
    PARAGRAPH = "paragraph"


class RetrievalMethod(StrEnum):
    SEMANTIC_SEARCH = "semantic_search"
    FULL_TEXT_SEARCH = "full_text_search"
    HYBRID_SEARCH = "hybrid_search"
    KEYWORD_SEARCH = "keyword_search"

    @staticmethod
    def is_support_semantic_search(method: str) -> bool:
        return method in (RetrievalMethod.SEMANTIC_SEARCH, RetrievalMethod.HYBRID_SEARCH)

    @staticmethod
    def is_support_fulltext_search(method: str) -> bool:
        return method in (RetrievalMethod.FULL_TEXT_SEARCH, RetrievalMethod.HYBRID_SEARCH)


class RerankMode(StrEnum):
    RERANKING_MODEL = "reranking_model"
    WEIGHTED_SCORE = "weighted_score"


class ChildDocument(BaseModel):
    page_content: str
    vector: Optional[list[float]] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class RagDocument(BaseModel):
    page_content: str
    vector: Optional[list[float]] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    provider: str = "dify"
    children: Optional[list[ChildDocument]] = None
    answer: Optional[str] = None


class PreProcessingRule(BaseModel):
    id: str
    enabled: bool = True


class Segmentation(BaseModel):
    separator: str = "\\n\\n"
    max_tokens: int = Field(default=1024, ge=50, le=4000)
    chunk_overlap: int = Field(default=50, ge=0, le=1000)


class SubchunkSegmentation(BaseModel):
    separator: str = "\\n"
    max_tokens: int = Field(default=512, ge=50, le=2000)
    chunk_overlap: int = Field(default=50, ge=0, le=500)


class ProcessRuleConfig(BaseModel):
    pre_processing_rules: list[PreProcessingRule] = Field(
        default_factory=lambda: [
            PreProcessingRule(id="remove_extra_spaces", enabled=True),
            PreProcessingRule(id="remove_urls_emails", enabled=False),
        ]
    )
    segmentation: Segmentation = Field(default_factory=Segmentation)
    parent_mode: ParentMode = ParentMode.PARAGRAPH
    subchunk_segmentation: Optional[SubchunkSegmentation] = Field(
        default_factory=SubchunkSegmentation
    )


class VectorSetting(BaseModel):
    vector_weight: float = Field(default=0.7, ge=0.0, le=1.0)
    embedding_provider_name: str = "gemini"
    embedding_model_name: str = "gemini-embedding-001"


class KeywordSetting(BaseModel):
    keyword_weight: float = Field(default=0.3, ge=0.0, le=1.0)


class WeightsConfig(BaseModel):
    weight_type: str = "customized"
    vector_setting: VectorSetting = Field(default_factory=VectorSetting)
    keyword_setting: KeywordSetting = Field(default_factory=KeywordSetting)


class RerankingModelConfig(BaseModel):
    reranking_provider_name: str = ""
    reranking_model_name: str = ""


class RetrievalSettings(BaseModel):
    search_method: RetrievalMethod = RetrievalMethod.HYBRID_SEARCH
    reranking_enable: bool = True
    reranking_mode: RerankMode = RerankMode.WEIGHTED_SCORE
    reranking_model: RerankingModelConfig = Field(default_factory=RerankingModelConfig)
    weights: WeightsConfig = Field(default_factory=WeightsConfig)
    top_k: int = Field(default=6, ge=1, le=50)
    score_threshold_enabled: bool = False
    score_threshold: float = Field(default=0.0, ge=0.0, le=1.0)
    reorder_enabled: bool = True
    metadata_filtering_mode: Literal["disabled", "manual", "automatic"] = "disabled"


class SummaryIndexSetting(BaseModel):
    enable: bool = False
    model_name: Optional[str] = None
    summary_prompt: Optional[str] = None
