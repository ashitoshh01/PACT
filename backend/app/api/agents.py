from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.mcp import McpAgentClient, UpstreamMcpServer
from app.models.user import User
from app.security.delegated_agent import create_delegated_agent_client, revoke_delegated_agent_client
from app.security.upstream_mcp import register_upstream_mcp_server

router = APIRouter(prefix="/agents", tags=["agents"])


class AgentClientCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=120)
    client_type: str = Field(default="custom", pattern="^(claude_desktop|cursor|custom)$")
    role_ceiling: str = Field(default="analyst", min_length=1, max_length=64)
    allowed_providers: list[str] = Field(default_factory=lambda: ["google"])
    allowed_tools: list[str] = Field(default_factory=list)
    default_max_sensitivity: str = Field(default="internal", min_length=1, max_length=32)


def _serialize_agent(c: McpAgentClient) -> dict:
    return {
        "id": c.id,
        "name": c.name,
        "client_type": c.client_type,
        "key_prefix": c.key_prefix,
        "bound_user_id": c.bound_user_id,
        "role_ceiling": c.role_ceiling,
        "allowed_providers": list(c.allowed_providers or []),
        "allowed_tools": list(c.allowed_tools or []),
        "default_max_sensitivity": c.default_max_sensitivity,
        "is_active": c.is_active,
        "revoked_at": c.revoked_at.isoformat() if c.revoked_at else None,
        "last_seen_at": c.last_seen_at.isoformat() if c.last_seen_at else None,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


@router.get("")
def list_agent_clients(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(McpAgentClient)
        .filter(McpAgentClient.bound_user_id == current_user.id)
        .order_by(McpAgentClient.created_at.desc())
        .all()
    )
    return {"agents": [_serialize_agent(r) for r in rows]}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_agent_client(
    payload: AgentClientCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        client, raw_key = create_delegated_agent_client(
            db,
            bound_user=current_user,
            name=payload.name,
            client_type=payload.client_type,
            role_ceiling=payload.role_ceiling,
            allowed_providers=payload.allowed_providers,
            allowed_tools=payload.allowed_tools,
            default_max_sensitivity=payload.default_max_sensitivity,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    db.commit()
    db.refresh(client)
    return {
        "agent": _serialize_agent(client),
        "api_key": raw_key,
    }


@router.post("/{agent_id}/revoke")
def revoke_agent_client(
    agent_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    client = db.get(McpAgentClient, agent_id)
    if client is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent client not found.")
    try:
        revoke_delegated_agent_client(db, client=client, actor=current_user)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    db.commit()
    return {"agent": _serialize_agent(client)}


class UpstreamServerCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(..., min_length=2, max_length=64, pattern="^[a-z0-9_-]+$")
    display_name: str = Field(..., min_length=1, max_length=120)
    endpoint_url: str = Field(..., min_length=8, max_length=512)
    service_credential: Optional[str] = Field(default=None, max_length=1024)
    allowed_tools: list[str] = Field(default_factory=list)
    default_confidentiality: str = Field(default="internal", max_length=32)


def _serialize_upstream(s: UpstreamMcpServer) -> dict:
    return {
        "id": s.id,
        "slug": s.slug,
        "display_name": s.display_name,
        "endpoint_url": s.endpoint_url,
        "transport": s.transport,
        "has_credential": bool(s.encrypted_service_credential),
        "default_confidentiality": s.default_confidentiality,
        "default_integrity": s.default_integrity,
        "allowed_tools": list(s.allowed_tools or []),
        "is_active": s.is_active,
        "created_at": s.created_at.isoformat() if s.created_at else None,
    }


@router.get("/upstream-servers")
def list_upstream_servers(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(UpstreamMcpServer)
        .filter(UpstreamMcpServer.owner_user_id == current_user.id)
        .order_by(UpstreamMcpServer.created_at.desc())
        .all()
    )
    return {"servers": [_serialize_upstream(r) for r in rows]}


@router.post("/upstream-servers", status_code=status.HTTP_201_CREATED)
def create_upstream_server(
    payload: UpstreamServerCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        srv = register_upstream_mcp_server(
            db,
            owner=current_user,
            slug=payload.slug,
            display_name=payload.display_name,
            endpoint_url=payload.endpoint_url,
            service_credential=payload.service_credential,
            allowed_tools=payload.allowed_tools,
            default_confidentiality=payload.default_confidentiality,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.commit()
    db.refresh(srv)
    return {"server": _serialize_upstream(srv)}


@router.post("/upstream-servers/{server_id}/revoke")
def revoke_upstream_server(
    server_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    srv = db.get(UpstreamMcpServer, server_id)
    if srv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upstream MCP server not found.")
    if srv.owner_user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot modify another user's server.")
    srv.is_active = False
    db.commit()
    return {"server": _serialize_upstream(srv)}
