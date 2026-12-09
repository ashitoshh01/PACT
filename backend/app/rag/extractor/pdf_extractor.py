from __future__ import annotations

import pypdfium2

from app.rag.extractor.base import BaseExtractor
from app.rag.models import RagDocument


class PdfExtractor(BaseExtractor):
    """Extract per-page text from PDF files using pypdfium2."""

    def __init__(self, file_path: str):
        self._file_path = file_path

    def extract(self) -> list[RagDocument]:
        documents: list[RagDocument] = []
        pdf_reader = pypdfium2.PdfDocument(self._file_path, autoclose=True)
        try:
            for page_number, page in enumerate(pdf_reader, start=1):
                text_page = page.get_textpage()
                try:
                    content = text_page.get_text_bounded()
                finally:
                    text_page.close()
                if content and content.strip():
                    documents.append(
                        RagDocument(
                            page_content=content.strip(),
                            metadata={"source": self._file_path, "page": page_number},
                        )
                    )
        finally:
            pdf_reader.close()
        return documents
