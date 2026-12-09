from __future__ import annotations

from bs4 import BeautifulSoup

from app.rag.extractor.base import BaseExtractor
from app.rag.models import RagDocument


class HtmlExtractor(BaseExtractor):
    """Dify HtmlExtractor using BeautifulSoup while stripping script/style tags."""

    def __init__(self, file_path: str):
        self._file_path = file_path

    def extract(self) -> list[RagDocument]:
        with open(self._file_path, "rb") as fp:
            soup = BeautifulSoup(fp, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        text = (soup.get_text() or "").strip()
        if not text:
            return []
        return [RagDocument(page_content=text, metadata={"source": self._file_path})]
