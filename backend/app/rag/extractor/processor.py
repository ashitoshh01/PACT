from __future__ import annotations

from pathlib import Path
from typing import Any

from app.rag.extractor.base import BaseExtractor
from app.rag.extractor.csv_extractor import CsvExtractor
from app.rag.extractor.excel_extractor import ExcelExtractor
from app.rag.extractor.google_extractor import GoogleWorkspaceExtractor
from app.rag.extractor.html_extractor import HtmlExtractor
from app.rag.extractor.markdown_extractor import MarkdownExtractor
from app.rag.extractor.pdf_extractor import PdfExtractor
from app.rag.extractor.text_extractor import TextExtractor
from app.rag.extractor.word_extractor import WordExtractor
from app.rag.models import RagDocument


class ExtractProcessor:
    """Routes local files and Google Workspace items to Dify/PACT extractors."""

    @classmethod
    def extract_from_file(cls, file_path: str) -> list[RagDocument]:
        ext = Path(file_path).suffix.lower()
        extractor: BaseExtractor
        if ext in {".xlsx", ".xls"}:
            extractor = ExcelExtractor(file_path)
        elif ext == ".pdf":
            extractor = PdfExtractor(file_path)
        elif ext in {".md", ".markdown", ".mdx"}:
            extractor = MarkdownExtractor(file_path, autodetect_encoding=True)
        elif ext in {".htm", ".html"}:
            extractor = HtmlExtractor(file_path)
        elif ext == ".docx":
            extractor = WordExtractor(file_path)
        elif ext == ".csv":
            extractor = CsvExtractor(file_path, autodetect_encoding=True)
        else:
            extractor = TextExtractor(file_path, autodetect_encoding=True)
        return extractor.extract()

    @classmethod
    def extract_from_google(
        cls,
        *,
        source_type: str,
        external_id: str,
        access_token: str = "",
        preloaded_payload: dict[str, Any] | None = None,
    ) -> list[RagDocument]:
        extractor = GoogleWorkspaceExtractor(
            source_type=source_type,
            external_id=external_id,
            access_token=access_token,
            preloaded_payload=preloaded_payload,
        )
        return extractor.extract()
