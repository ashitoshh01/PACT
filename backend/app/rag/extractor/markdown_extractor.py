from __future__ import annotations

from pathlib import Path
import re

from app.rag.extractor.base import BaseExtractor
from app.rag.extractor.helpers import detect_file_encodings
from app.rag.models import RagDocument


class MarkdownExtractor(BaseExtractor):
    """Dify MarkdownExtractor preserving code fences and splitting cleanly by headers."""

    def __init__(
        self,
        file_path: str,
        remove_hyperlinks: bool = False,
        remove_images: bool = False,
        encoding: str | None = None,
        autodetect_encoding: bool = True,
    ):
        self._file_path = file_path
        self._remove_hyperlinks = remove_hyperlinks
        self._remove_images = remove_images
        self._encoding = encoding
        self._autodetect_encoding = autodetect_encoding

    def extract(self) -> list[RagDocument]:
        tups = self._parse_tups(self._file_path)
        documents: list[RagDocument] = []
        for header, value in tups:
            val = value.strip()
            if not val and not header:
                continue
            content = val if header is None else f"{header}\n\n{val}".strip()
            documents.append(
                RagDocument(
                    page_content=content,
                    metadata={"source": self._file_path, "header": header or ""},
                )
            )
        return documents

    def _markdown_to_tups(self, markdown_text: str) -> list[tuple[str | None, str]]:
        tups: list[tuple[str | None, str]] = []
        lines = markdown_text.split("\n")
        current_header: str | None = None
        current_text = ""
        fence_marker: str | None = None
        fence_len = 0

        for line in lines:
            fence_match = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
            if fence_marker is not None:
                if (
                    fence_match
                    and fence_match.group(1)[0] == fence_marker
                    and len(fence_match.group(1)) >= fence_len
                    and re.fullmatch(r"[ \t]*", fence_match.group(2))
                ):
                    fence_marker = None
                    fence_len = 0
                current_text += line + "\n"
                continue
            if fence_match:
                marker = fence_match.group(1)
                info = fence_match.group(2)
                if marker[0] == "~" or "`" not in info:
                    fence_marker = marker[0]
                    fence_len = len(marker)
                current_text += line + "\n"
                continue
            header_match = re.match(r"^#{1,6}\s", line)
            if header_match:
                if current_header is not None or current_text.strip():
                    tups.append((current_header, current_text))
                current_header = line.strip()
                current_text = ""
            else:
                current_text += line + "\n"
        if current_header is not None or current_text.strip():
            tups.append((current_header, current_text))
        return tups

    def _parse_tups(self, filepath: str) -> list[tuple[str | None, str]]:
        content = ""
        try:
            content = Path(filepath).read_text(encoding=self._encoding or "utf-8")
        except UnicodeDecodeError as exc:
            if not self._autodetect_encoding:
                raise RuntimeError(f"Error loading {filepath}") from exc
            for enc in detect_file_encodings(filepath):
                try:
                    content = Path(filepath).read_text(encoding=enc.encoding)
                    break
                except UnicodeDecodeError:
                    continue
        if self._remove_images:
            content = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", content)
        if self._remove_hyperlinks:
            content = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", content)
        return self._markdown_to_tups(content)
