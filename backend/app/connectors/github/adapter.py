from typing import Any, Optional

import httpx

from app.security.contracts import require_gateway_execution

GITHUB_API_BASE = "https://api.github.com"


async def _github_request_async(
    method: str,
    path: str,
    *,
    access_token: str,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
) -> Any:
    require_gateway_execution(f"github_api:{method}:{path}")
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.request(
            method,
            f"{GITHUB_API_BASE}{path}",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
            },
            params=params,
            json=json_body,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"GitHub API {method} {path} failed ({resp.status_code}): {resp.text[:250]}")
        return resp.json() if resp.text else {}


def _github_request_sync(
    method: str,
    path: str,
    *,
    access_token: str,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
) -> Any:
    require_gateway_execution(f"github_api:{method}:{path}")
    with httpx.Client(timeout=20.0) as client:
        resp = client.request(
            method,
            f"{GITHUB_API_BASE}{path}",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
            },
            params=params,
            json=json_body,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"GitHub API {method} {path} failed ({resp.status_code}): {resp.text[:250]}")
        return resp.json() if resp.text else {}


async def list_repos_async(access_token: str, *, per_page: int = 30) -> dict[str, Any]:
    data = await _github_request_async(
        "GET", "/user/repos", access_token=access_token, params={"per_page": per_page, "sort": "updated"}
    )
    return {
        "repos": [
            {
                "repo": r["full_name"],
                "private": bool(r.get("private")),
                "html_url": r.get("html_url"),
            }
            for r in (data if isinstance(data, list) else [])
        ]
    }


def list_repos_sync(access_token: str, *, per_page: int = 30) -> dict[str, Any]:
    data = _github_request_sync(
        "GET", "/user/repos", access_token=access_token, params={"per_page": per_page, "sort": "updated"}
    )
    return {
        "repos": [
            {
                "repo": r["full_name"],
                "private": bool(r.get("private")),
                "html_url": r.get("html_url"),
            }
            for r in (data if isinstance(data, list) else [])
        ]
    }


async def read_file_async(access_token: str, *, repo: str, path: str) -> dict[str, Any]:
    data = await _github_request_async("GET", f"/repos/{repo}/contents/{path.lstrip('/')}", access_token=access_token)
    return {"repo": repo, "path": path, "content": data.get("content", ""), "encoding": data.get("encoding")}


def read_file_sync(access_token: str, *, repo: str, path: str) -> dict[str, Any]:
    data = _github_request_sync("GET", f"/repos/{repo}/contents/{path.lstrip('/')}", access_token=access_token)
    return {"repo": repo, "path": path, "content": data.get("content", ""), "encoding": data.get("encoding")}


async def list_issues_async(access_token: str, *, repo: str, state: str = "open") -> dict[str, Any]:
    data = await _github_request_async(
        "GET", f"/repos/{repo}/issues", access_token=access_token, params={"state": state}
    )
    return {"repo": repo, "issues": data if isinstance(data, list) else []}


def list_issues_sync(access_token: str, *, repo: str, state: str = "open") -> dict[str, Any]:
    data = _github_request_sync(
        "GET", f"/repos/{repo}/issues", access_token=access_token, params={"state": state}
    )
    return {"repo": repo, "issues": data if isinstance(data, list) else []}


async def create_issue_async(access_token: str, *, repo: str, title: str, body: str = "") -> dict[str, Any]:
    data = await _github_request_async(
        "POST", f"/repos/{repo}/issues", access_token=access_token, json_body={"title": title, "body": body}
    )
    return {"repo": repo, "issue_number": data.get("number"), "html_url": data.get("html_url")}


def create_issue_sync(access_token: str, *, repo: str, title: str, body: str = "") -> dict[str, Any]:
    data = _github_request_sync(
        "POST", f"/repos/{repo}/issues", access_token=access_token, json_body={"title": title, "body": body}
    )
    return {"repo": repo, "issue_number": data.get("number"), "html_url": data.get("html_url")}


async def create_pr_comment_async(access_token: str, *, repo: str, issue_number: int, body: str) -> dict[str, Any]:
    data = await _github_request_async(
        "POST",
        f"/repos/{repo}/issues/{issue_number}/comments",
        access_token=access_token,
        json_body={"body": body},
    )
    return {"repo": repo, "comment_id": data.get("id"), "html_url": data.get("html_url")}


def create_pr_comment_sync(access_token: str, *, repo: str, issue_number: int, body: str) -> dict[str, Any]:
    data = _github_request_sync(
        "POST",
        f"/repos/{repo}/issues/{issue_number}/comments",
        access_token=access_token,
        json_body={"body": body},
    )
    return {"repo": repo, "comment_id": data.get("id"), "html_url": data.get("html_url")}
