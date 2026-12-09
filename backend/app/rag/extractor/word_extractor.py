from __future__ import annotations

from docx import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.rag.extractor.base import BaseExtractor
from app.rag.models import RagDocument


class WordExtractor(BaseExtractor):
    """Extract structured paragraphs and Markdown tables from .docx files."""

    def __init__(self, file_path: str):
        self._file_path = file_path

    @staticmethod
    def _table_to_markdown(table: Table) -> str:
        rows = table.rows
        if not rows:
            return ""
        total_cols = max((len(r.cells) for r in rows), default=0)
        if total_cols == 0:
            return ""

        def _row_cells(row) -> list[str]:
            cells = [" ".join((c.text or "").split()) for c in row.cells]
            while len(cells) < total_cols:
                cells.append("")
            return cells[:total_cols]

        headers = _row_cells(rows[0])
        lines = [
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join(["---"] * total_cols) + " |",
        ]
        for r in rows[1:]:
            lines.append("| " + " | ".join(_row_cells(r)) + " |")
        return "\n".join(lines)

    def extract(self) -> list[RagDocument]:
        doc = DocxDocument(self._file_path)
        blocks: list[str] = []
        for child in doc.element.body.iterchildren():
            if isinstance(child, CT_P):
                para = Paragraph(child, doc)
                txt = (para.text or "").strip()
                if txt:
                    blocks.append(txt)
            elif isinstance(child, CT_Tbl):
                tbl = Table(child, doc)
                md = self._table_to_markdown(tbl)
                if md:
                    blocks.append(md)
        content = "\n\n".join(blocks).strip()
        if not content:
            return []
        return [RagDocument(page_content=content, metadata={"source": self._file_path})]
