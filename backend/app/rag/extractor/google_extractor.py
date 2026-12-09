from __future__ import annotations

from typing import Any

from app.connectors.google import docs_adapter, gmail_adapter, sheets_adapter
from app.rag.extractor.base import BaseExtractor
from app.rag.models import RagDocument


class GoogleWorkspaceExtractor(BaseExtractor):
    """Bridges PACT Google Docs, Sheets, and Gmail API adapters into RagDocuments."""

    def __init__(
        self,
        *,
        source_type: str,
        external_id: str,
        access_token: str = "",
        preloaded_payload: dict[str, Any] | None = None,
    ):
        self.source_type = source_type
        self.external_id = external_id
        self.access_token = access_token
        self.preloaded_payload = preloaded_payload

    def extract(self) -> list[RagDocument]:
        if self.source_type == "google_doc":
            data = self.preloaded_payload or docs_adapter.read_doc_sync(
                self.access_token, document_id=self.external_id
            )
            text = str(data.get("content") or "").strip()
            if not text:
                return []
            return [
                RagDocument(
                    page_content=text,
                    metadata={
                        "source": self.external_id,
                        "title": data.get("title", self.external_id),
                        "web_view_link": data.get("web_view_link"),
                        "source_type": "google_doc",
                    },
                )
            ]

        if self.source_type == "google_sheet":
            data = self.preloaded_payload or sheets_adapter.read_range_sync(
                self.access_token, spreadsheet_id=self.external_id, range="A1:Z200"
            )
            values = data.get("values") or []
            if not values:
                return []
            headers = [str(h) for h in values[0]]
            docs: list[RagDocument] = []
            if len(values) > 1:
                for row_idx, row in enumerate(values[1:], start=1):
                    row_str = ";".join(
                        f'"{headers[i] if i < len(headers) else f"col_{i}"}":"{str(cell)}"'
                        for i, cell in enumerate(row)
                    )
                    if row_str.strip():
                        docs.append(
                            RagDocument(
                                page_content=row_str,
                                metadata={
                                    "source": self.external_id,
                                    "title": data.get("title", self.external_id),
                                    "row": row_idx,
                                    "web_view_link": data.get("web_view_link"),
                                    "source_type": "google_sheet",
                                },
                            )
                        )
            else:
                docs.append(
                    RagDocument(
                        page_content=";".join(headers),
                        metadata={
                            "source": self.external_id,
                            "title": data.get("title", self.external_id),
                            "web_view_link": data.get("web_view_link"),
                            "source_type": "google_sheet",
                        },
                    )
                )
            return docs

        if self.source_type == "gmail_thread":
            data = self.preloaded_payload or gmail_adapter.read_thread_sync(
                self.access_token, thread_id=self.external_id
            )
            messages = data.get("messages") or []
            docs = []
            for msg in messages:
                body = (
                    f"From: {msg.get('from', '')}\n"
                    f"To: {msg.get('to', '')}\n"
                    f"Subject: {msg.get('subject', '')}\n"
                    f"Date: {msg.get('date', '')}\n\n"
                    f"{msg.get('body') or msg.get('snippet') or ''}"
                ).strip()
                if body:
                    docs.append(
                        RagDocument(
                            page_content=body,
                            metadata={
                                "source": self.external_id,
                                "message_id": msg.get("id", ""),
                                "from": msg.get("from", ""),
                                "subject": msg.get("subject", ""),
                                "source_type": "gmail_thread",
                            },
                        )
                    )
            return docs

        raise ValueError(f"Unsupported Google Workspace source_type: {self.source_type}")
