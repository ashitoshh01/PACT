from __future__ import annotations

from pathlib import Path

from app.rag.extractor.base import BaseExtractor
from app.rag.extractor.helpers import detect_file_encodings
from app.rag.models import RagDocument


class TextExtractor(BaseExtractor):
    """Dify TextExtractor with encoding auto-detection."""

    def __init__(self, file_path: str, encoding: str | None = None, autodetect_encoding: bool = True):
        self._file_path = file_path
        self._encoding = encoding
        self._autodetect_encoding = autodetect_encoding

    def extract(self) -> list[RagDocument]:
        text = ""
        try:
            text = Path(self._file_path).read_text(encoding=self._encoding or "utf-8")
        except UnicodeDecodeError as exc:
            if not self._autodetect_encoding:
                raise RuntimeError(f"Error loading {self._file_path}") from exc
            for enc in detect_file_encodings(self._file_path):
                try:
                    text = Path(self._file_path).read_text(encoding=enc.encoding)
                    break
                except UnicodeDecodeError:
                    continue
        text = text.strip()
        if not text:
            return []
        return [RagDocument(page_content=text, metadata={"source": self._file_path})]
