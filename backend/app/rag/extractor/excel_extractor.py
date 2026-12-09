from __future__ import annotations

import os
from typing import Any

from openpyxl import load_workbook
import pandas as pd

from app.rag.extractor.base import BaseExtractor
from app.rag.models import RagDocument


class ExcelExtractor(BaseExtractor):
    """Dify ExcelExtractor adapted for .xlsx (openpyxl) and .xls (pandas)."""

    def __init__(self, file_path: str):
        self._file_path = file_path

    @staticmethod
    def _find_header_and_columns(sheet, scan_rows: int = 10) -> tuple[int, dict[int, str], int]:
        candidates: list[dict[str, Any]] = []
        for row_idx, row in enumerate(sheet.iter_rows(min_row=1, max_row=scan_rows, values_only=True), start=1):
            row_map: dict[int, str] = {}
            for col_idx, cell_value in enumerate(row):
                if cell_value is not None and str(cell_value).strip():
                    row_map[col_idx] = str(cell_value).strip().replace('"', '\\"')
            if row_map:
                candidates.append({"idx": row_idx, "count": len(row_map), "map": row_map})
        if not candidates:
            return 0, {}, 0
        best = next((c for c in candidates if c["count"] >= 2), None)
        if best is None:
            candidates.sort(key=lambda x: (-x["count"], x["idx"]))
            best = candidates[0]
        max_col_idx = max(best["map"].keys()) + 1
        return best["idx"], best["map"], max_col_idx

    def extract(self) -> list[RagDocument]:
        documents: list[RagDocument] = []
        ext = os.path.splitext(self._file_path)[-1].lower()
        if ext == ".xlsx":
            wb = load_workbook(self._file_path, data_only=True)
            try:
                for sheet_name in wb.sheetnames:
                    sheet = wb[sheet_name]
                    header_row_idx, column_map, max_col_idx = self._find_header_and_columns(sheet)
                    if not column_map:
                        continue
                    for row in sheet.iter_rows(
                        min_row=header_row_idx + 1, max_col=max_col_idx, values_only=False
                    ):
                        parts: list[str] = []
                        has_val = False
                        for col_idx, cell in enumerate(row):
                            if col_idx not in column_map:
                                continue
                            col_name = column_map[col_idx]
                            val = cell.value
                            if hasattr(cell, "hyperlink") and cell.hyperlink:
                                target = getattr(cell.hyperlink, "target", None)
                                if target:
                                    disp = val if val is not None and str(val).strip() else target
                                    val = f"[{disp}]({target})"
                            val_str = "" if val is None else str(val).strip()
                            if val_str:
                                has_val = True
                            val_escaped = val_str.replace('"', '\\"')
                            parts.append(f'"{col_name}":"{val_escaped}"')
                        if has_val and parts:
                            documents.append(
                                RagDocument(
                                    page_content=";".join(parts),
                                    metadata={"source": self._file_path, "sheet": sheet_name},
                                )
                            )
            finally:
                wb.close()
        elif ext == ".xls":
            excel_file = pd.ExcelFile(self._file_path)
            for sheet_name in excel_file.sheet_names:
                df = excel_file.parse(sheet_name=sheet_name)
                df.dropna(how="all", inplace=True)
                for _, series_row in df.iterrows():
                    parts = []
                    for k, v in series_row.items():
                        if pd.notna(v):
                            val_escaped = str(v).replace('"', '\\"')
                            parts.append(f'"{k}":"{val_escaped}"')
                    if parts:
                        documents.append(
                            RagDocument(
                                page_content=";".join(parts),
                                metadata={"source": self._file_path, "sheet": sheet_name},
                            )
                        )
        else:
            raise ValueError(f"Unsupported Excel extension: {ext}")
        return documents
