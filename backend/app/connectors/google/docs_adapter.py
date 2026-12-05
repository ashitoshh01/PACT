from typing import Any

from app.connectors.google._http import google_api_request_async, google_api_request_sync


DOCS_BASE_URL = "https://docs.googleapis.com/v1/documents"


def extract_google_doc_text(doc_json: dict[str, Any]) -> str:
    """Extract clean human-readable text from Google Docs API structural elements."""
    chunks: list[str] = []
    body = doc_json.get("body", {})
    for element in body.get("content", []):
        para = element.get("paragraph")
        if para:
            line = "".join(
                run.get("textRun", {}).get("content", "")
                for run in para.get("elements", [])
            )
            if line:
                chunks.append(line)
        table = element.get("table")
        if table:
            for row in table.get("tableRows", []):
                cells: list[str] = []
                for cell in row.get("tableCells", []):
                    cell_txt = []
                    for ce in cell.get("content", []):
                        c_para = ce.get("paragraph")
                        if c_para:
                            cell_txt.append(
                                "".join(r.get("textRun", {}).get("content", "") for r in c_para.get("elements", []))
                            )
                    cells.append(" ".join(cell_txt).strip())
                chunks.append(" | ".join(cells) + "\n")
    return "".join(chunks).strip()


def _parse_doc_response(data: dict[str, Any]) -> dict[str, Any]:
    doc_id = data.get("documentId", "")
    return {
        "document_id": doc_id,
        "title": data.get("title", "Untitled Doc"),
        "content": extract_google_doc_text(data),
        "web_view_link": f"https://docs.google.com/document/d/{doc_id}/edit" if doc_id else None,
    }


async def read_doc_async(access_token: str, *, document_id: str) -> dict[str, Any]:
    data = await google_api_request_async(
        "GET",
        f"{DOCS_BASE_URL}/{document_id}",
        access_token=access_token,
    )
    return _parse_doc_response(data)


def read_doc_sync(access_token: str, *, document_id: str) -> dict[str, Any]:
    data = google_api_request_sync(
        "GET",
        f"{DOCS_BASE_URL}/{document_id}",
        access_token=access_token,
    )
    return _parse_doc_response(data)


async def create_doc_async(access_token: str, *, title: str, content: str = "") -> dict[str, Any]:
    created = await google_api_request_async(
        "POST",
        DOCS_BASE_URL,
        access_token=access_token,
        json_body={"title": title},
    )
    doc_id = created["documentId"]
    if content.strip():
        await append_doc_async(access_token, document_id=doc_id, text=content)
    return {
        "document_id": doc_id,
        "title": created.get("title", title),
        "web_view_link": f"https://docs.google.com/document/d/{doc_id}/edit",
    }


def create_doc_sync(access_token: str, *, title: str, content: str = "") -> dict[str, Any]:
    created = google_api_request_sync(
        "POST",
        DOCS_BASE_URL,
        access_token=access_token,
        json_body={"title": title},
    )
    doc_id = created["documentId"]
    if content.strip():
        append_doc_sync(access_token, document_id=doc_id, text=content)
    return {
        "document_id": doc_id,
        "title": created.get("title", title),
        "web_view_link": f"https://docs.google.com/document/d/{doc_id}/edit",
    }


async def append_doc_async(access_token: str, *, document_id: str, text: str) -> dict[str, Any]:
    doc = await google_api_request_async("GET", f"{DOCS_BASE_URL}/{document_id}", access_token=access_token)
    content_list = doc.get("body", {}).get("content", [])
    end_index = 1
    if content_list:
        end_index = max(1, int(content_list[-1].get("endIndex", 2)) - 1)
    insert_text = text if text.endswith("\n") else f"{text}\n"
    await google_api_request_async(
        "POST",
        f"{DOCS_BASE_URL}/{document_id}:batchUpdate",
        access_token=access_token,
        json_body={"requests": [{"insertText": {"location": {"index": end_index}, "text": insert_text}}]},
    )
    return {
        "document_id": document_id,
        "title": doc.get("title", document_id),
        "appended_chars": len(insert_text),
        "web_view_link": f"https://docs.google.com/document/d/{document_id}/edit",
    }


def append_doc_sync(access_token: str, *, document_id: str, text: str) -> dict[str, Any]:
    doc = google_api_request_sync("GET", f"{DOCS_BASE_URL}/{document_id}", access_token=access_token)
    content_list = doc.get("body", {}).get("content", [])
    end_index = 1
    if content_list:
        end_index = max(1, int(content_list[-1].get("endIndex", 2)) - 1)
    insert_text = text if text.endswith("\n") else f"{text}\n"
    google_api_request_sync(
        "POST",
        f"{DOCS_BASE_URL}/{document_id}:batchUpdate",
        access_token=access_token,
        json_body={"requests": [{"insertText": {"location": {"index": end_index}, "text": insert_text}}]},
    )
    return {
        "document_id": document_id,
        "title": doc.get("title", document_id),
        "appended_chars": len(insert_text),
        "web_view_link": f"https://docs.google.com/document/d/{document_id}/edit",
    }
