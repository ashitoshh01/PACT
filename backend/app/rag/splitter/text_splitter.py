from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
import copy
import re
from typing import Any

from app.rag.models import RagDocument

INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH = 4000


class TextSplitter(ABC):
    """Dify TextSplitter adapted cleanly without Flask/LangChain coupling."""

    def __init__(
        self,
        chunk_size: int = 1024,
        chunk_overlap: int = 50,
        length_function: Callable[[str], int] = len,
        keep_separator: bool = False,
        add_start_index: bool = False,
    ) -> None:
        if chunk_overlap > chunk_size:
            raise ValueError(
                f"Got a larger chunk overlap ({chunk_overlap}) than chunk size ({chunk_size}), should be smaller."
            )
        self._chunk_size = max(1, min(int(chunk_size), INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH))
        self._chunk_overlap = max(0, int(chunk_overlap))
        self._length_function = length_function
        self._keep_separator = keep_separator
        self._add_start_index = add_start_index

    @abstractmethod
    def split_text(self, text: str) -> list[str]:
        """Split text into chunks."""

    def create_documents(
        self, texts: list[str], metadatas: list[dict[str, Any]] | None = None
    ) -> list[RagDocument]:
        _metadatas = metadatas or [{} for _ in texts]
        documents: list[RagDocument] = []
        for idx, text in enumerate(texts):
            offset = -1
            for chunk in self.split_text(text):
                meta = copy.deepcopy(_metadatas[idx])
                if self._add_start_index:
                    offset = text.find(chunk, max(0, offset + 1))
                    meta["start_index"] = offset
                documents.append(RagDocument(page_content=chunk, metadata=meta))
        return documents

    def split_documents(self, documents: Iterable[RagDocument]) -> list[RagDocument]:
        texts, metadatas = [], []
        for doc in documents:
            texts.append(doc.page_content)
            metadatas.append(dict(doc.metadata or {}))
        return self.create_documents(texts, metadatas=metadatas)

    @staticmethod
    def _join_docs(docs: list[str], separator: str) -> str | None:
        joined = separator.join(docs).strip()
        return joined if joined else None

    def _merge_splits(self, splits: Iterable[str], separator: str) -> list[str]:
        separator_len = self._length_function(separator)
        docs: list[str] = []
        current_doc: list[str] = []
        total = 0

        for d in splits:
            _len = self._length_function(d)
            if total + _len + (separator_len if current_doc else 0) > self._chunk_size:
                if current_doc:
                    doc = self._join_docs(current_doc, separator)
                    if doc is not None:
                        docs.append(doc)
                    while total > self._chunk_overlap or (
                        total + _len + (separator_len if current_doc else 0) > self._chunk_size and total > 0
                    ):
                        total -= self._length_function(current_doc[0]) + (
                            separator_len if len(current_doc) > 1 else 0
                        )
                        current_doc = current_doc[1:]
            current_doc.append(d)
            total += _len + (separator_len if len(current_doc) > 1 else 0)

        doc = self._join_docs(current_doc, separator)
        if doc is not None:
            docs.append(doc)
        return docs


class RecursiveCharacterTextSplitter(TextSplitter):
    def __init__(
        self,
        separators: list[str] | None = None,
        keep_separator: bool = True,
        **kwargs: Any,
    ) -> None:
        super().__init__(keep_separator=keep_separator, **kwargs)
        self._separators = separators or ["\n\n", "\n", " ", ""]

    def _split_text_with_regex(self, text: str, separator: str) -> list[str]:
        if not separator:
            return list(text)
        if self._keep_separator:
            parts = re.split(f"({re.escape(separator)})", text)
            splits = [parts[i] + parts[i + 1] for i in range(1, len(parts) - 1, 2)]
            if len(parts) % 2 == 0:
                splits += parts[-1:]
            splits = [parts[0]] + splits if parts[0] else splits
        else:
            splits = text.split(separator)
        return [s for s in splits if s]

    def _split_text(self, text: str, separators: list[str]) -> list[str]:
        final_chunks: list[str] = []
        separator = separators[-1]
        new_separators: list[str] = []
        for idx, _s in enumerate(separators):
            if _s == "" or re.search(re.escape(_s), text):
                separator = _s
                new_separators = separators[idx + 1 :]
                break

        splits = self._split_text_with_regex(text, separator)
        _good_splits: list[str] = []
        _separator = "" if self._keep_separator else separator
        for s in splits:
            if self._length_function(s) < self._chunk_size:
                _good_splits.append(s)
            else:
                if _good_splits:
                    final_chunks.extend(self._merge_splits(_good_splits, _separator))
                    _good_splits = []
                if not new_separators:
                    final_chunks.append(s)
                else:
                    final_chunks.extend(self._split_text(s, new_separators))
        if _good_splits:
            final_chunks.extend(self._merge_splits(_good_splits, _separator))
        return final_chunks

    def split_text(self, text: str) -> list[str]:
        return self._split_text(text, self._separators)
