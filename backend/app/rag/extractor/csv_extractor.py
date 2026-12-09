from __future__ import annotations

from typing import Any

import pandas as pd

from app.rag.extractor.base import BaseExtractor
from app.rag.extractor.helpers import detect_file_encodings
from app.rag.models import RagDocument


class CsvExtractor(BaseExtractor):
    """Dify CSVExtractor formatting each row as 'col: val;col2: val2'."""

    def __init__(
        self,
        file_path: str,
        encoding: str | None = None,
        autodetect_encoding: bool = True,
        source_column: str | None = None,
    ):
        self._file_path = file_path
        self._encoding = encoding
        self._autodetect_encoding = autodetect_encoding
        self.source_column = source_column

    def _read_from_file(self, csvfile) -> list[RagDocument]:
        docs: list[RagDocument] = []
        df = pd.read_csv(csvfile, on_bad_lines="skip", dtype=str, keep_default_na=False)
        for idx, row in df.iterrows():
            content = ";".join(f"{str(col).strip()}: {str(row[col]).strip()}" for col in df.columns)
            src = str(row[self.source_column]) if self.source_column and self.source_column in df.columns else ""
            docs.append(
                RagDocument(
                    page_content=content,
                    metadata={"source": src or self._file_path, "row": int(idx)},
                )
            )
        return docs

    def extract(self) -> list[RagDocument]:
        try:
            with open(self._file_path, newline="", encoding=self._encoding or "utf-8") as fp:
                return self._read_from_file(fp)
        except UnicodeDecodeError as exc:
            if not self._autodetect_encoding:
                raise RuntimeError(f"Error loading {self._file_path}") from exc
            for enc in detect_file_encodings(self._file_path):
                try:
                    with open(self._file_path, newline="", encoding=enc.encoding) as fp:
                        return self._read_from_file(fp)
                except UnicodeDecodeError:
                    continue
        return []
