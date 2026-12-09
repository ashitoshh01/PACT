from __future__ import annotations

import re
from typing import Any

from app.rag.splitter.text_splitter import RecursiveCharacterTextSplitter


class EnhanceRecursiveCharacterTextSplitter(RecursiveCharacterTextSplitter):
    """Dify EnhanceRecursiveCharacterTextSplitter measuring deterministic character bounds."""

    @classmethod
    def from_encoder(cls, **kwargs: Any) -> "EnhanceRecursiveCharacterTextSplitter":
        return cls(length_function=len, **kwargs)


class FixedRecursiveCharacterTextSplitter(EnhanceRecursiveCharacterTextSplitter):
    """Dify FixedRecursiveCharacterTextSplitter preserving custom primary separator + recursive fallback."""

    def __init__(
        self,
        fixed_separator: str = "\n\n",
        separators: list[str] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(length_function=len, **kwargs)
        raw_sep = fixed_separator if fixed_separator is not None else "\n\n"
        try:
            self._fixed_separator = raw_sep.encode("raw_unicode_escape").decode("unicode_escape")
        except Exception:
            self._fixed_separator = raw_sep
        self._separators = separators or ["\n\n", "\n", "。", ". ", " ", ""]

    def split_text(self, text: str) -> list[str]:
        if not text:
            return []
        chunks = text.split(self._fixed_separator) if self._fixed_separator else [text]
        final_chunks: list[str] = []
        for chunk in chunks:
            if not chunk.strip():
                continue
            if self._length_function(chunk) > self._chunk_size:
                final_chunks.extend(self.recursive_split_text(chunk))
            else:
                final_chunks.append(chunk.strip())
        return final_chunks

    def recursive_split_text(self, text: str) -> list[str]:
        final_chunks: list[str] = []
        separator = self._separators[-1]
        new_separators: list[str] = []

        for idx, _s in enumerate(self._separators):
            if _s == "":
                separator = _s
                break
            if _s in text:
                separator = _s
                new_separators = self._separators[idx + 1 :]
                break

        if separator:
            splits = re.split(r" +", text) if separator == " " else text.split(separator)
            if self._keep_separator and separator != " ":
                splits = [s + separator for s in splits[:-1]] + splits[-1:]
        else:
            splits = list(text)

        splits = [s for s in splits if s and (s != "\n" or separator == "\n")]
        _good_splits: list[str] = []
        _separator = "" if (self._keep_separator and separator != " ") else separator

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
                    # Recurse with remaining separators
                    old_seps = self._separators
                    self._separators = new_separators
                    try:
                        final_chunks.extend(self.recursive_split_text(s))
                    finally:
                        self._separators = old_seps

        if _good_splits:
            final_chunks.extend(self._merge_splits(_good_splits, _separator))
        return final_chunks
