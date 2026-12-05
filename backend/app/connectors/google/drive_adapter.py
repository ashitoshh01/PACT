from typing import Any, Optional

from app.connectors.google._http import google_api_request_async, google_api_request_sync


DRIVE_FILES_URL = "https://www.googleapis.com/drive/v3/files"
MIME_TO_RESOURCE_TYPE = {
    "application/vnd.google-apps.document": "google_doc",
    "application/vnd.google-apps.spreadsheet": "google_sheet",
    "application/vnd.google-apps.folder": "drive_folder",
}


def _normalize_file(item: dict[str, Any]) -> dict[str, Any]:
    mime = item.get("mimeType", "")
    return {
        "file_id": item.get("id", ""),
        "title": item.get("name", "Untitled"),
        "mime_type": mime,
        "resource_type": MIME_TO_RESOURCE_TYPE.get(mime, "drive_file"),
        "web_view_link": item.get("webViewLink"),
        "modified_time": item.get("modifiedTime"),
    }


def _build_list_params(page_size: int = 25, mime_type: Optional[str] = None) -> dict[str, Any]:
    q_parts = ["trashed = false"]
    if mime_type:
        safe_mime = mime_type.replace("'", "")
        q_parts.append(f"mimeType = '{safe_mime}'")
    else:
        q_parts.append(
            "(mimeType = 'application/vnd.google-apps.document' or "
            "mimeType = 'application/vnd.google-apps.spreadsheet' or "
            "mimeType = 'application/vnd.google-apps.folder')"
        )
    return {
        "pageSize": min(max(1, page_size), 100),
        "q": " and ".join(q_parts),
        "fields": "files(id,name,mimeType,webViewLink,modifiedTime)",
        "orderBy": "modifiedTime desc",
    }


def _build_search_params(query: str, page_size: int = 20) -> dict[str, Any]:
    safe_q = query.replace("'", "\\'").strip()
    q_expr = f"trashed = false and name contains '{safe_q}'" if safe_q else "trashed = false"
    return {
        "pageSize": min(max(1, page_size), 100),
        "q": q_expr,
        "fields": "files(id,name,mimeType,webViewLink,modifiedTime)",
        "orderBy": "modifiedTime desc",
    }


async def list_files_async(
    access_token: str, *, page_size: int = 25, mime_type: Optional[str] = None
) -> dict[str, Any]:
    data = await google_api_request_async(
        "GET",
        DRIVE_FILES_URL,
        access_token=access_token,
        params=_build_list_params(page_size, mime_type),
    )
    files = [_normalize_file(f) for f in data.get("files", [])]
    return {"files": files, "count": len(files)}


def list_files_sync(
    access_token: str, *, page_size: int = 25, mime_type: Optional[str] = None
) -> dict[str, Any]:
    data = google_api_request_sync(
        "GET",
        DRIVE_FILES_URL,
        access_token=access_token,
        params=_build_list_params(page_size, mime_type),
    )
    files = [_normalize_file(f) for f in data.get("files", [])]
    return {"files": files, "count": len(files)}


async def search_files_async(access_token: str, *, query: str, page_size: int = 20) -> dict[str, Any]:
    data = await google_api_request_async(
        "GET",
        DRIVE_FILES_URL,
        access_token=access_token,
        params=_build_search_params(query, page_size),
    )
    files = [_normalize_file(f) for f in data.get("files", [])]
    return {"query": query, "files": files, "count": len(files)}


def search_files_sync(access_token: str, *, query: str, page_size: int = 20) -> dict[str, Any]:
    data = google_api_request_sync(
        "GET",
        DRIVE_FILES_URL,
        access_token=access_token,
        params=_build_search_params(query, page_size),
    )
    files = [_normalize_file(f) for f in data.get("files", [])]
    return {"query": query, "files": files, "count": len(files)}


async def get_file_metadata_async(access_token: str, *, file_id: str) -> dict[str, Any]:
    data = await google_api_request_async(
        "GET",
        f"{DRIVE_FILES_URL}/{file_id}",
        access_token=access_token,
        params={"fields": "id,name,mimeType,webViewLink,modifiedTime"},
    )
    return _normalize_file(data)


def get_file_metadata_sync(access_token: str, *, file_id: str) -> dict[str, Any]:
    data = google_api_request_sync(
        "GET",
        f"{DRIVE_FILES_URL}/{file_id}",
        access_token=access_token,
        params={"fields": "id,name,mimeType,webViewLink,modifiedTime"},
    )
    return _normalize_file(data)
