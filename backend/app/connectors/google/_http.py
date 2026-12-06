from typing import Any, Optional

import httpx

from app.security.contracts import require_gateway_execution


async def google_api_request_async(
    method: str,
    url: str,
    *,
    access_token: str,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    require_gateway_execution(f"google_api_request_async:{method}")
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.request(
            method,
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            params=params,
            json=json_body,
        )
        if resp.status_code >= 400:
            detail = resp.text[:300]
            raise RuntimeError(f"Google API {method} {url} failed ({resp.status_code}): {detail}")
        if resp.status_code == 204 or not resp.text:
            return {}
        return resp.json()


def google_api_request_sync(
    method: str,
    url: str,
    *,
    access_token: str,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    require_gateway_execution(f"google_api_request_sync:{method}")
    with httpx.Client(timeout=timeout) as client:
        resp = client.request(
            method,
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            params=params,
            json=json_body,
        )
        if resp.status_code >= 400:
            detail = resp.text[:300]
            raise RuntimeError(f"Google API {method} {url} failed ({resp.status_code}): {detail}")
        if resp.status_code == 204 or not resp.text:
            return {}
        return resp.json()
