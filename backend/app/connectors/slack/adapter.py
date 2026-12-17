from typing import Any, Optional

import httpx

from app.security.contracts import require_gateway_execution

SLACK_API_BASE = "https://slack.com/api"


async def _slack_request_async(
    method: str,
    endpoint: str,
    *,
    access_token: str,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    require_gateway_execution(f"slack_api:{endpoint}")
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.request(
            method,
            f"{SLACK_API_BASE}/{endpoint}",
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
            json=json_body,
        )
        data = resp.json()
        if resp.status_code >= 400 or not data.get("ok", False):
            raise RuntimeError(f"Slack API {endpoint} failed: {data.get('error', resp.status_code)}")
        return data


def _slack_request_sync(
    method: str,
    endpoint: str,
    *,
    access_token: str,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    require_gateway_execution(f"slack_api:{endpoint}")
    with httpx.Client(timeout=20.0) as client:
        resp = client.request(
            method,
            f"{SLACK_API_BASE}/{endpoint}",
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
            json=json_body,
        )
        data = resp.json()
        if resp.status_code >= 400 or not data.get("ok", False):
            raise RuntimeError(f"Slack API {endpoint} failed: {data.get('error', resp.status_code)}")
        return data


async def list_channels_async(access_token: str, *, limit: int = 50) -> dict[str, Any]:
    data = await _slack_request_async(
        "GET",
        "conversations.list",
        access_token=access_token,
        params={"limit": limit, "types": "public_channel,private_channel"},
    )
    return {
        "channels": [
            {
                "channel_id": c["id"],
                "name": c.get("name", c["id"]),
                "is_private": bool(c.get("is_private")),
                "is_ext_shared": bool(c.get("is_ext_shared")),
            }
            for c in data.get("channels", [])
        ]
    }


def list_channels_sync(access_token: str, *, limit: int = 50) -> dict[str, Any]:
    data = _slack_request_sync(
        "GET",
        "conversations.list",
        access_token=access_token,
        params={"limit": limit, "types": "public_channel,private_channel"},
    )
    return {
        "channels": [
            {
                "channel_id": c["id"],
                "name": c.get("name", c["id"]),
                "is_private": bool(c.get("is_private")),
                "is_ext_shared": bool(c.get("is_ext_shared")),
            }
            for c in data.get("channels", [])
        ]
    }


async def read_thread_async(access_token: str, *, channel_id: str, thread_ts: str) -> dict[str, Any]:
    data = await _slack_request_async(
        "GET",
        "conversations.replies",
        access_token=access_token,
        params={"channel": channel_id, "ts": thread_ts},
    )
    return {"channel_id": channel_id, "thread_ts": thread_ts, "messages": data.get("messages", [])}


def read_thread_sync(access_token: str, *, channel_id: str, thread_ts: str) -> dict[str, Any]:
    data = _slack_request_sync(
        "GET",
        "conversations.replies",
        access_token=access_token,
        params={"channel": channel_id, "ts": thread_ts},
    )
    return {"channel_id": channel_id, "thread_ts": thread_ts, "messages": data.get("messages", [])}


async def search_messages_async(access_token: str, *, query: str, count: int = 20) -> dict[str, Any]:
    data = await _slack_request_async(
        "GET",
        "search.messages",
        access_token=access_token,
        params={"query": query, "count": count},
    )
    return {"query": query, "matches": data.get("messages", {}).get("matches", [])}


def search_messages_sync(access_token: str, *, query: str, count: int = 20) -> dict[str, Any]:
    data = _slack_request_sync(
        "GET",
        "search.messages",
        access_token=access_token,
        params={"query": query, "count": count},
    )
    return {"query": query, "matches": data.get("messages", {}).get("matches", [])}


async def post_message_async(
    access_token: str, *, channel_id: str, text: str, thread_ts: Optional[str] = None
) -> dict[str, Any]:
    body: dict[str, Any] = {"channel": channel_id, "text": text}
    if thread_ts:
        body["thread_ts"] = thread_ts
    data = await _slack_request_async("POST", "chat.postMessage", access_token=access_token, json_body=body)
    return {"channel_id": channel_id, "ts": data.get("ts"), "ok": True}


def post_message_sync(
    access_token: str, *, channel_id: str, text: str, thread_ts: Optional[str] = None
) -> dict[str, Any]:
    body: dict[str, Any] = {"channel": channel_id, "text": text}
    if thread_ts:
        body["thread_ts"] = thread_ts
    data = _slack_request_sync("POST", "chat.postMessage", access_token=access_token, json_body=body)
    return {"channel_id": channel_id, "ts": data.get("ts"), "ok": True}
