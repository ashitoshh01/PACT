from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from app.rag.models import ProcessRuleConfig, RagDocument
from app.rag.splitter import FixedRecursiveCharacterTextSplitter, RecursiveCharacterTextSplitter


class BaseIndexProcessor(ABC):
    """Dify BaseIndexProcessor adapted cleanly for PACT V3."""

    @staticmethod
    def _get_splitter(
        *,
        mode: str,
        max_tokens: int,
        chunk_overlap: int,
        separator: str,
    ) -> RecursiveCharacterTextSplitter:
        if mode == "custom":
            return FixedRecursiveCharacterTextSplitter(
                chunk_size=max_tokens,
                chunk_overlap=chunk_overlap,
                fixed_separator=separator or "\\n\\n",
            )
        return FixedRecursiveCharacterTextSplitter(
            chunk_size=max_tokens or 1024,
            chunk_overlap=chunk_overlap if chunk_overlap is not None else 50,
            fixed_separator="\\n\\n",
        )

    @abstractmethod
    def transform(
        self,
        documents: list[RagDocument],
        *,
        process_rule: ProcessRuleConfig,
        mode: str = "automatic",
        doc_language: str = "English",
        preview: bool = False,
    ) -> list[RagDocument]:
        """Clean and split extracted RagDocuments into indexable segment/child/QA documents."""
