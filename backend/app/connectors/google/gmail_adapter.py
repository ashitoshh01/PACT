import base64
from email.message import EmailMessage
from typing import Any

from app.connectors.google._http import google_api_request_async, google_api_request_sync


GMAIL_BASE_URL = "https://gmail.googleapis.com/gmail/v1/users/me"


def _decode_b64url(data: str) -> str:
    if not data:
        return ""
    padded = data + "=" * ((4 - len(data) % 4) % 4)
    return base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8", errors="replace")


def _extract_body_from_payload(payload: dict[str, Any]) -> str:
    mime = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data")
    if body_data and mime in ("text/plain", "text/html", ""):
        return _decode_b64url(body_data)
    for part in payload.get("parts", []) or []:
        text = _extract_body_from_payload(part)
        if text:
            return text
    return ""


def _parse_message(msg: dict[str, Any]) -> dict[str, Any]:
    payload = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", []) if "name" in h and "value" in h}
    body = _extract_body_from_payload(payload) or msg.get("snippet", "")
    return {
        "id": msg.get("id", ""),
        "thread_id": msg.get("threadId", ""),
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "subject": headers.get("subject", "(no subject)"),
        "date": headers.get("date", ""),
        "snippet": msg.get("snippet", ""),
        "body": body.strip(),
    }


def _build_raw_mime(*, to: str, subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")


async def search_messages_async(
    access_token: str, *, query: str, max_results: int = 10
) -> dict[str, Any]:
    listing = await google_api_request_async(
        "GET",
        f"{GMAIL_BASE_URL}/messages",
        access_token=access_token,
        params={"q": query, "maxResults": min(max(1, max_results), 25)},
    )
    refs = listing.get("messages", []) or []
    messages: list[dict[str, Any]] = []
    for ref in refs:
        msg_data = await google_api_request_async(
            "GET",
            f"{GMAIL_BASE_URL}/messages/{ref['id']}",
            access_token=access_token,
            params={"format": "full"},
        )
        messages.append(_parse_message(msg_data))
    return {"query": query, "messages": messages, "count": len(messages)}


def search_messages_sync(
    access_token: str, *, query: str, max_results: int = 10
) -> dict[str, Any]:
    listing = google_api_request_sync(
        "GET",
        f"{GMAIL_BASE_URL}/messages",
        access_token=access_token,
        params={"q": query, "maxResults": min(max(1, max_results), 25)},
    )
    refs = listing.get("messages", []) or []
    messages: list[dict[str, Any]] = []
    for ref in refs:
        msg_data = google_api_request_sync(
            "GET",
            f"{GMAIL_BASE_URL}/messages/{ref['id']}",
            access_token=access_token,
            params={"format": "full"},
        )
        messages.append(_parse_message(msg_data))
    return {"query": query, "messages": messages, "count": len(messages)}


async def read_thread_async(access_token: str, *, thread_id: str) -> dict[str, Any]:
    thread = await google_api_request_async(
        "GET",
        f"{GMAIL_BASE_URL}/threads/{thread_id}",
        access_token=access_token,
        params={"format": "full"},
    )
    parsed = [_parse_message(m) for m in thread.get("messages", [])]
    return {"thread_id": thread_id, "messages": parsed, "count": len(parsed)}


def read_thread_sync(access_token: str, *, thread_id: str) -> dict[str, Any]:
    thread = google_api_request_sync(
        "GET",
        f"{GMAIL_BASE_URL}/threads/{thread_id}",
        access_token=access_token,
        params={"format": "full"},
    )
    parsed = [_parse_message(m) for m in thread.get("messages", [])]
    return {"thread_id": thread_id, "messages": parsed, "count": len(parsed)}


async def create_draft_async(
    access_token: str, *, to: str, subject: str, body: str
) -> dict[str, Any]:
    raw = _build_raw_mime(to=to, subject=subject, body=body)
    data = await google_api_request_async(
        "POST",
        f"{GMAIL_BASE_URL}/drafts",
        access_token=access_token,
        json_body={"message": {"raw": raw}},
    )
    return {
        "draft_id": data.get("id", ""),
        "status": "DRAFTED",
        "to": to,
        "subject": subject,
    }


def create_draft_sync(
    access_token: str, *, to: str, subject: str, body: str
) -> dict[str, Any]:
    raw = _build_raw_mime(to=to, subject=subject, body=body)
    data = google_api_request_sync(
        "POST",
        f"{GMAIL_BASE_URL}/drafts",
        access_token=access_token,
        json_body={"message": {"raw": raw}},
    )
    return {
        "draft_id": data.get("id", ""),
        "status": "DRAFTED",
        "to": to,
        "subject": subject,
    }


async def send_message_async(
    access_token: str, *, to: str, subject: str, body: str
) -> dict[str, Any]:
    raw = _build_raw_mime(to=to, subject=subject, body=body)
    data = await google_api_request_async(
        "POST",
        f"{GMAIL_BASE_URL}/messages/send",
        access_token=access_token,
        json_body={"raw": raw},
    )
    return {
        "message_id": data.get("id", ""),
        "thread_id": data.get("threadId", ""),
        "status": "SENT",
        "to": to,
        "subject": subject,
    }


def send_message_sync(
    access_token: str, *, to: str, subject: str, body: str
) -> dict[str, Any]:
    raw = _build_raw_mime(to=to, subject=subject, body=body)
    data = google_api_request_sync(
        "POST",
        f"{GMAIL_BASE_URL}/messages/send",
        access_token=access_token,
        json_body={"raw": raw},
    )
    return {
        "message_id": data.get("id", ""),
        "thread_id": data.get("threadId", ""),
        "status": "SENT",
        "to": to,
        "subject": subject,
    }
