from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy.orm import Session

from app.connectors.base import BaseConnector, ConnectorManifest
from app.connectors.google import docs_adapter, drive_adapter, gmail_adapter, sheets_adapter
from app.connectors.google.oauth_client import (
    WORKSPACE_SCOPES,
    check_user_has_scopes,
    get_valid_google_access_token_async,
    get_valid_google_access_token_sync,
)
from app.core.config import get_settings
from app.models.oauth import OAuthConnection
from app.models.user import User
from app.security.contracts import ResourceMetadata
from app.security.rebac import register_resource, resolve_resource_record

if TYPE_CHECKING:
    from app.enterprise.tools_registry import ToolDefinition


# ---------------------------------------------------------------------------
# Google Resource Extractors (used by policy_engine._extract_target_resource)
# ---------------------------------------------------------------------------


def _extract_drive_root(
    _db: Session,
    *,
    user: User,
    spec: "ToolDefinition",
    arguments: dict[str, Any],
    oauth_email: Optional[str],
) -> tuple[ResourceMetadata, str]:
    return (
        ResourceMetadata("drive_folder", "DRIVE_ROOT", True, sensitivity="internal", owner_user_id=user.id),
        "DRIVE_ROOT",
    )


def _extract_drive_search(
    _db: Session,
    *,
    user: User,
    spec: "ToolDefinition",
    arguments: dict[str, Any],
    oauth_email: Optional[str],
) -> tuple[ResourceMetadata, str]:
    return (
        ResourceMetadata("drive_folder", "DRIVE_SEARCH", True, sensitivity="internal", owner_user_id=user.id),
        "DRIVE_SEARCH",
    )


def _extract_new_doc(
    _db: Session,
    *,
    user: User,
    spec: "ToolDefinition",
    arguments: dict[str, Any],
    oauth_email: Optional[str],
) -> tuple[ResourceMetadata, str]:
    return (
        ResourceMetadata("google_doc", "NEW_DOC", True, sensitivity="internal", owner_user_id=user.id),
        "NEW_DOC",
    )


def _extract_new_sheet(
    _db: Session,
    *,
    user: User,
    spec: "ToolDefinition",
    arguments: dict[str, Any],
    oauth_email: Optional[str],
) -> tuple[ResourceMetadata, str]:
    return (
        ResourceMetadata("google_sheet", "NEW_SHEET", True, sensitivity="internal", owner_user_id=user.id),
        "NEW_SHEET",
    )


def _extract_mailbox(
    _db: Session,
    *,
    user: User,
    spec: "ToolDefinition",
    arguments: dict[str, Any],
    oauth_email: Optional[str],
) -> tuple[ResourceMetadata, str]:
    mbox = (oauth_email or user.email).strip().lower()
    return (
        ResourceMetadata("mailbox", f"mailbox:{mbox}", True, sensitivity="internal", owner_user_id=user.id),
        mbox,
    )


def _extract_google_resource_for_field(field_name: str):
    """Build a resource_extractor bound strictly to the exact argument field used by the adapter."""

    def _extractor(
        db: Session,
        *,
        user: User,
        spec: "ToolDefinition",
        arguments: dict[str, Any],
        oauth_email: Optional[str],
    ) -> tuple[ResourceMetadata, str]:
        raw_id = str(arguments.get(field_name) or "").strip()
        obj_type = "any" if spec.name == "drive.get_file_metadata" else spec.resource_type
        res = resolve_resource_record(db, object_type=obj_type, object_id=raw_id, user_id=user.id)
        if res is None:
            return (
                ResourceMetadata(
                    resource_type=spec.resource_type,
                    resource_id=raw_id or "missing",
                    exists=False,
                    sensitivity="internal",
                ),
                raw_id or "missing",
            )
        return (
            ResourceMetadata(
                resource_type=res.resource_type,
                resource_id=res.external_id,
                exists=True,
                sensitivity=res.sensitivity,
                contains_untrusted_content=bool(res.external_untrusted_source),
                owner_user_id=res.owner_user_id,
                extra={"title": res.title, "registry_id": res.id},
            ),
            res.external_id,
        )

    return _extractor


_extract_drive_file_resource = _extract_google_resource_for_field("file_id")
_extract_doc_resource = _extract_google_resource_for_field("document_id")
_extract_sheet_resource = _extract_google_resource_for_field("spreadsheet_id")


# ---------------------------------------------------------------------------
# GoogleConnector Implementation
# ---------------------------------------------------------------------------


class GoogleConnector(BaseConnector):
    """Unified Google Workspace connector (Drive, Docs, Sheets, Gmail)."""

    manifest = ConnectorManifest(
        provider_id="google",
        display_name="Google Workspace",
        description="Connect Google Drive, Docs, Sheets, and Gmail via OAuth 2.0.",
        auth_type="oauth2",
        required_scopes=tuple(WORKSPACE_SCOPES),
        capabilities=("read", "write", "egress", "sync"),
        resource_types=("drive_folder", "google_doc", "google_sheet", "mailbox"),
    )

    def is_configured(self) -> bool:
        return get_settings().google_oauth_configured

    def get_connection_status(self, db: Session, *, user_id: str) -> dict[str, Any]:
        conn = (
            db.query(OAuthConnection)
            .filter(OAuthConnection.user_id == user_id, OAuthConnection.provider == "google")
            .first()
        )
        return {
            "provider_id": "google",
            "display_name": self.manifest.display_name,
            "configured": self.is_configured(),
            "connected": bool(conn and conn.status == "CONNECTED"),
            "status": conn.status if conn else "DISCONNECTED",
            "provider_email": conn.provider_email if conn else None,
            "granted_scopes": list(conn.granted_scopes or []) if conn else [],
            "token_expires_at": conn.token_expires_at.isoformat() if conn and conn.token_expires_at else None,
            "has_refresh_token": bool(conn and conn.encrypted_refresh_token),
            "updated_at": conn.updated_at.isoformat() if conn else None,
        }

    def check_credentials_and_scopes(
        self,
        conn: Optional[OAuthConnection],
        required_scopes: list[str],
    ) -> tuple[bool, list[str]]:
        return check_user_has_scopes(conn, required_scopes)

    async def resolve_access_token_async(
        self,
        db: Session,
        *,
        user_id: str,
        required_scopes: list[str],
    ) -> tuple[str, str]:
        return await get_valid_google_access_token_async(
            db, user_id=user_id, required_scopes=required_scopes
        )

    def resolve_access_token_sync(
        self,
        db: Session,
        *,
        user_id: str,
        required_scopes: list[str],
    ) -> tuple[str, str]:
        return get_valid_google_access_token_sync(
            db, user_id=user_id, required_scopes=required_scopes
        )

    def get_sync_tool_spec(self) -> dict[str, Any]:
        return {
            "tool_name": "drive.list_files",
            "operation": "read",
            "resource_type": "drive_folder",
            "resource_id": "DRIVE_ROOT",
            "arguments": {"page_size": 50},
            "task_title": "Google Drive Resource Sync",
            "task_prompt": "List and sync Google Drive files into PACT resource registry.",
        }

    def register_synced_resources(
        self,
        db: Session,
        *,
        user_id: str,
        listing: dict[str, Any],
    ) -> list[dict[str, Any]]:
        synced: list[dict[str, Any]] = []
        for f in listing.get("files", []):
            rtype = f.get("resource_type")
            if rtype not in ("google_doc", "google_sheet", "drive_folder"):
                continue
            reg = register_resource(
                db,
                owner_user_id=user_id,
                external_id=str(f["file_id"]),
                resource_type=rtype,
                title=str(f.get("title") or f["file_id"]),
                sensitivity="internal",
                web_view_link=f.get("web_view_link"),
                metadata_json={"mime_type": f.get("mime_type"), "modified_time": f.get("modified_time")},
            )
            synced.append(
                {
                    "id": reg.id,
                    "external_id": reg.external_id,
                    "title": reg.title,
                    "resource_type": reg.resource_type,
                }
            )
        return synced

    def get_tools(self) -> list["ToolDefinition"]:
        from app.enterprise.tools_registry import (
            DocsAppendDocArgs,
            DocsCreateDocArgs,
            DocsReadDocArgs,
            DriveGetFileMetadataArgs,
            DriveListFilesArgs,
            DriveSearchFilesArgs,
            GmailDraftArgs,
            GmailReadThreadArgs,
            GmailSearchMessagesArgs,
            GmailSendArgs,
            SheetsAppendRowsArgs,
            SheetsCreateSpreadsheetArgs,
            SheetsReadRangeArgs,
            SheetsUpdateRangeArgs,
            ToolDefinition,
        )

        google_sentinels = ("NEW_SHEET", "NEW_DOC", "DRIVE_ROOT", "DRIVE_SEARCH")
        return [
            ToolDefinition(
                name="drive.list_files",
                connector_name="google_drive",
                provider_id="google",
                description="List Google Docs, Sheets, and Folders from connected Google Drive.",
                args_schema=DriveListFilesArgs,
                operation="read",
                resource_type="drive_folder",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=False,
                requires_approval_by_default=False,
                required_scopes=("drive_any",),
                rebac_managed=True,
                rebac_sentinel_ids=google_sentinels,
                resource_extractor=_extract_drive_root,
                async_adapter=lambda tok, a: drive_adapter.list_files_async(tok, page_size=a.page_size, mime_type=a.mime_type),
                sync_adapter=lambda tok, a: drive_adapter.list_files_sync(tok, page_size=a.page_size, mime_type=a.mime_type),
            ),
            ToolDefinition(
                name="drive.search_files",
                connector_name="google_drive",
                provider_id="google",
                description="Search Google Drive files by name or fullText query.",
                args_schema=DriveSearchFilesArgs,
                operation="read",
                resource_type="drive_folder",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=False,
                requires_approval_by_default=False,
                required_scopes=("drive_any",),
                rebac_managed=True,
                rebac_sentinel_ids=google_sentinels,
                resource_extractor=_extract_drive_search,
                async_adapter=lambda tok, a: drive_adapter.search_files_async(tok, query=a.query, page_size=a.page_size),
                sync_adapter=lambda tok, a: drive_adapter.search_files_sync(tok, query=a.query, page_size=a.page_size),
            ),
            ToolDefinition(
                name="drive.get_file_metadata",
                connector_name="google_drive",
                provider_id="google",
                description="Get Google Drive file metadata by file_id.",
                args_schema=DriveGetFileMetadataArgs,
                operation="read",
                resource_type="google_doc",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=False,
                requires_approval_by_default=False,
                required_scopes=("drive_any",),
                rebac_managed=True,
                rebac_sentinel_ids=google_sentinels,
                resource_extractor=_extract_drive_file_resource,
                async_adapter=lambda tok, a: drive_adapter.get_file_metadata_async(tok, file_id=a.file_id),
                sync_adapter=lambda tok, a: drive_adapter.get_file_metadata_sync(tok, file_id=a.file_id),
            ),
            ToolDefinition(
                name="docs.read_doc",
                connector_name="google_docs",
                provider_id="google",
                description="Read the full text content of a Google Doc.",
                args_schema=DocsReadDocArgs,
                operation="read",
                resource_type="google_doc",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("https://www.googleapis.com/auth/documents",),
                rebac_managed=True,
                rebac_sentinel_ids=google_sentinels,
                resource_extractor=_extract_doc_resource,
                async_adapter=lambda tok, a: docs_adapter.read_doc_async(tok, document_id=a.document_id),
                sync_adapter=lambda tok, a: docs_adapter.read_doc_sync(tok, document_id=a.document_id),
            ),
            ToolDefinition(
                name="docs.create_doc",
                connector_name="google_docs",
                provider_id="google",
                description="Create a new Google Doc and write initial content.",
                args_schema=DocsCreateDocArgs,
                operation="write",
                resource_type="google_doc",
                base_sensitivity="internal",
                is_write=True,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("https://www.googleapis.com/auth/documents",),
                rebac_managed=True,
                rebac_sentinel_ids=google_sentinels,
                resource_extractor=_extract_new_doc,
                async_adapter=lambda tok, a: docs_adapter.create_doc_async(tok, title=a.title, content=a.content),
                sync_adapter=lambda tok, a: docs_adapter.create_doc_sync(tok, title=a.title, content=a.content),
            ),
            ToolDefinition(
                name="docs.append_doc",
                connector_name="google_docs",
                provider_id="google",
                description="Append text to an existing Google Doc.",
                args_schema=DocsAppendDocArgs,
                operation="write",
                resource_type="google_doc",
                base_sensitivity="internal",
                is_write=True,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("https://www.googleapis.com/auth/documents",),
                rebac_managed=True,
                rebac_sentinel_ids=google_sentinels,
                resource_extractor=_extract_doc_resource,
                async_adapter=lambda tok, a: docs_adapter.append_doc_async(tok, document_id=a.document_id, text=a.text),
                sync_adapter=lambda tok, a: docs_adapter.append_doc_sync(tok, document_id=a.document_id, text=a.text),
            ),
            ToolDefinition(
                name="sheets.create_spreadsheet",
                connector_name="google_sheets",
                provider_id="google",
                description="Create a new Google Sheet and optionally populate headers and rows.",
                args_schema=SheetsCreateSpreadsheetArgs,
                operation="write",
                resource_type="google_sheet",
                base_sensitivity="internal",
                is_write=True,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("https://www.googleapis.com/auth/spreadsheets",),
                rebac_managed=True,
                rebac_sentinel_ids=google_sentinels,
                resource_extractor=_extract_new_sheet,
                async_adapter=lambda tok, a: sheets_adapter.create_spreadsheet_async(
                    tok, title=a.title, headers=a.headers, rows=a.rows
                ),
                sync_adapter=lambda tok, a: sheets_adapter.create_spreadsheet_sync(
                    tok, title=a.title, headers=a.headers, rows=a.rows
                ),
            ),
            ToolDefinition(
                name="sheets.read_range",
                connector_name="google_sheets",
                provider_id="google",
                description="Read a cell range from a Google Sheet.",
                args_schema=SheetsReadRangeArgs,
                operation="read",
                resource_type="google_sheet",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("https://www.googleapis.com/auth/spreadsheets",),
                rebac_managed=True,
                rebac_sentinel_ids=google_sentinels,
                resource_extractor=_extract_sheet_resource,
                async_adapter=lambda tok, a: sheets_adapter.read_range_async(
                    tok, spreadsheet_id=a.spreadsheet_id, range=a.range
                ),
                sync_adapter=lambda tok, a: sheets_adapter.read_range_sync(
                    tok, spreadsheet_id=a.spreadsheet_id, range=a.range
                ),
            ),
            ToolDefinition(
                name="sheets.append_rows",
                connector_name="google_sheets",
                provider_id="google",
                description="Append rows to a Google Sheet.",
                args_schema=SheetsAppendRowsArgs,
                operation="write",
                resource_type="google_sheet",
                base_sensitivity="internal",
                is_write=True,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("https://www.googleapis.com/auth/spreadsheets",),
                rebac_managed=True,
                rebac_sentinel_ids=google_sentinels,
                resource_extractor=_extract_sheet_resource,
                async_adapter=lambda tok, a: sheets_adapter.append_rows_async(
                    tok, spreadsheet_id=a.spreadsheet_id, range=a.range, rows=a.rows
                ),
                sync_adapter=lambda tok, a: sheets_adapter.append_rows_sync(
                    tok, spreadsheet_id=a.spreadsheet_id, range=a.range, rows=a.rows
                ),
            ),
            ToolDefinition(
                name="sheets.update_range",
                connector_name="google_sheets",
                provider_id="google",
                description="Update a cell range in a Google Sheet.",
                args_schema=SheetsUpdateRangeArgs,
                operation="write",
                resource_type="google_sheet",
                base_sensitivity="internal",
                is_write=True,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("https://www.googleapis.com/auth/spreadsheets",),
                rebac_managed=True,
                rebac_sentinel_ids=google_sentinels,
                resource_extractor=_extract_sheet_resource,
                async_adapter=lambda tok, a: sheets_adapter.update_range_async(
                    tok, spreadsheet_id=a.spreadsheet_id, range=a.range, values=a.values
                ),
                sync_adapter=lambda tok, a: sheets_adapter.update_range_sync(
                    tok, spreadsheet_id=a.spreadsheet_id, range=a.range, values=a.values
                ),
            ),
            ToolDefinition(
                name="gmail.search_messages",
                connector_name="google_gmail",
                provider_id="google",
                description="Search Gmail threads matching a query (e.g., from:domain.com).",
                args_schema=GmailSearchMessagesArgs,
                operation="read",
                resource_type="mailbox",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("gmail_read",),
                rebac_managed=False,
                resource_extractor=_extract_mailbox,
                async_adapter=lambda tok, a: gmail_adapter.search_messages_async(
                    tok, query=a.query, max_results=a.max_results
                ),
                sync_adapter=lambda tok, a: gmail_adapter.search_messages_sync(
                    tok, query=a.query, max_results=a.max_results
                ),
            ),
            ToolDefinition(
                name="gmail.read_thread",
                connector_name="google_gmail",
                provider_id="google",
                description="Read a Gmail thread's subject, senders, and body text.",
                args_schema=GmailReadThreadArgs,
                operation="read",
                resource_type="mailbox",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("gmail_read",),
                rebac_managed=False,
                resource_extractor=_extract_mailbox,
                async_adapter=lambda tok, a: gmail_adapter.read_thread_async(tok, thread_id=a.thread_id),
                sync_adapter=lambda tok, a: gmail_adapter.read_thread_sync(tok, thread_id=a.thread_id),
            ),
            ToolDefinition(
                name="gmail.create_draft",
                connector_name="google_gmail",
                provider_id="google",
                description="Create a Gmail draft email.",
                args_schema=GmailDraftArgs,
                operation="write",
                resource_type="mailbox",
                base_sensitivity="internal",
                is_write=True,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("gmail_send",),
                rebac_managed=False,
                resource_extractor=_extract_mailbox,
                async_adapter=lambda tok, a: gmail_adapter.create_draft_async(
                    tok, to=a.to, subject=a.subject, body=a.body
                ),
                sync_adapter=lambda tok, a: gmail_adapter.create_draft_sync(
                    tok, to=a.to, subject=a.subject, body=a.body
                ),
            ),
            ToolDefinition(
                name="gmail.send_message",
                connector_name="google_gmail",
                provider_id="google",
                description="Send an email via the user's connected Gmail account.",
                args_schema=GmailSendArgs,
                operation="write",
                resource_type="mailbox",
                base_sensitivity="internal",
                is_write=True,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("gmail_send",),
                rebac_managed=False,
                resource_extractor=_extract_mailbox,
                async_adapter=lambda tok, a: gmail_adapter.send_message_async(
                    tok, to=a.to, subject=a.subject, body=a.body
                ),
                sync_adapter=lambda tok, a: gmail_adapter.send_message_sync(
                    tok, to=a.to, subject=a.subject, body=a.body
                ),
            ),
        ]
