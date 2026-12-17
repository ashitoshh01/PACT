from __future__ import annotations

import ipaddress
import urllib.parse
from typing import Any, Optional

import httpx
from sqlalchemy.orm import Session

from app.connectors.google.oauth_client import decrypt_token, encrypt_token
from app.models.mcp import UpstreamMcpServer
from app.models.security import AuditLog
from app.models.user import User
from app.security.contracts import require_gateway_execution
from app.security.data_inspector import inspect_untrusted_text
from app.security.provenance import record_provenance


def validate_upstream_mcp_url(url: str, *, allow_local: bool = False) -> str:
    """Validate upstream MCP endpoint URL against SSRF and insecure schemes."""
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in ("https", "http"):
        raise ValueError("Upstream MCP URL must use https (or http for local dev when allowed).")
    if parsed.scheme == "http" and not allow_local:
        raise ValueError("Plaintext http:// upstream MCP URLs are disallowed; use https://.")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Upstream MCP URL is missing hostname.")
    if host in ("169.254.169.254", "metadata.google.internal"):
        raise ValueError("Cloud metadata endpoints are blocked by SSRF guard.")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_link_local or ip.is_multicast or (ip.is_private and not allow_local) or (ip.is_loopback and not allow_local):
            raise ValueError(f"Upstream MCP IP '{host}' is blocked by SSRF guard.")
    except ValueError as exc:
        if "blocked by SSRF" in str(exc):
            raise
        if host in ("localhost", "127.0.0.1", "::1") and not allow_local:
            raise ValueError("Loopback upstream MCP URLs require allow_local=True.")
    return parsed.geturl()


def register_upstream_mcp_server(
    db: Session,
    *,
    owner: User,
    slug: str,
    display_name: str,
    endpoint_url: str,
    service_credential: Optional[str] = None,
    allowed_tools: Optional[list[str]] = None,
    default_confidentiality: str = "internal",
    allow_local: bool = False,
) -> UpstreamMcpServer:
    clean_url = validate_upstream_mcp_url(endpoint_url, allow_local=allow_local)
    enc_cred = encrypt_token(service_credential.strip()) if service_credential else None
    srv = UpstreamMcpServer(
        owner_user_id=owner.id,
        slug=slug.strip().lower()[:64],
        display_name=display_name.strip()[:120],
        endpoint_url=clean_url,
        transport="streamable_http",
        encrypted_service_credential=enc_cred,
        default_confidentiality=default_confidentiality,
        default_integrity="untrusted_external",
        allowed_tools=list(dict.fromkeys(str(t).strip() for t in (allowed_tools or []) if str(t).strip())),
        is_active=True,
    )
    db.add(srv)
    db.flush()
    return srv


async def forward_upstream_mcp_tool_call_async(
    db: Session,
    *,
    server: UpstreamMcpServer,
    tool_name: str,
    arguments: dict[str, Any],
    task_id: str,
    actor_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Forward an authorized tool call to an upstream MCP server with isolated credentials and response inspection."""
    require_gateway_execution(f"upstream_mcp:{server.slug}:{tool_name}")
    if not server.is_active:
        raise RuntimeError(f"Upstream MCP server '{server.slug}' is inactive.")
    if server.allowed_tools and tool_name not in server.allowed_tools:
        raise PermissionError(f"Tool '{tool_name}' is not in upstream server '{server.slug}' allowlist.")

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if server.encrypted_service_credential:
        cred = decrypt_token(server.encrypted_service_credential)
        if cred:
            headers["Authorization"] = f"Bearer {cred}"

    rpc_payload = {
        "jsonrpc": "2.0",
        "id": f"pact-{task_id}",
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(server.endpoint_url, headers=headers, json=rpc_payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Upstream MCP '{server.slug}' HTTP {resp.status_code}: {resp.text[:250]}")
        data = resp.json()

    if "error" in data:
        raise RuntimeError(f"Upstream MCP '{server.slug}' error: {data['error']}")

    result = data.get("result") or {}
    scan = inspect_untrusted_text(result)
    integ = "injection_suspected" if scan.get("injection_detected") else "untrusted_external"
    prov = record_provenance(
        db,
        task_id=task_id,
        source_type=f"upstream_mcp:{server.slug}",
        source_id=tool_name,
        confidentiality_level=server.default_confidentiality,
        integrity_label=integ,
        taint_flags=list(scan.get("matched_rules", [])),
    )
    db.add(
        AuditLog(
            user_id=user_id,
            environment="protected",
            task_id=task_id,
            event_type="UPSTREAM_MCP_CALL",
            actor=actor_id,
            resource_type="upstream_mcp_server",
            resource_id=f"{server.slug}:{tool_name}",
            decision="ALLOW",
            risk_score=40 if integ == "injection_suspected" else 15,
            reason_codes=list(scan.get("matched_rules", [])) or ["UPSTREAM_MCP_PROXIED"],
            summary=f"Proxied '{tool_name}' to upstream MCP '{server.slug}' (integrity={integ}).",
            context_json={"server_id": server.id, "provenance_id": prov.id, "integrity": integ},
        )
    )
    db.flush()
    return {"result": result, "provenance_id": prov.id, "integrity_label": integ}
