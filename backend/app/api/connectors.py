from typing import Optional
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.connectors.google import drive_adapter
from app.connectors.google.oauth_client import (
    ALLOWED_GOOGLE_SCOPES,
    WORKSPACE_SCOPES,
    build_google_auth_url,
    decrypt_token,
    exchange_code_for_tokens,
    fetch_google_userinfo,
    get_valid_google_access_token_async,
    redact_secrets,
    revoke_google_token,
    sign_oauth_state,
    upsert_oauth_connection,
    verify_oauth_state,
)
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import decode_access_token, extract_token_from_request, get_current_user
from app.models.oauth import OAuthConnection
from app.models.security import AuditLog
from app.models.user import User
from app.security.contracts import gateway_execution_context
from app.security.rebac import register_resource


router = APIRouter(prefix="/connectors", tags=["connectors"])


@router.get("/status")
def get_connector_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    conn = (
        db.query(OAuthConnection)
        .filter(OAuthConnection.user_id == current_user.id, OAuthConnection.provider == "google")
        .first()
    )
    return {
        "google_oauth_configured": settings.google_oauth_configured,
        "google": {
            "connected": bool(conn and conn.status == "CONNECTED"),
            "status": conn.status if conn else "DISCONNECTED",
            "provider_email": conn.provider_email if conn else None,
            "granted_scopes": list(conn.granted_scopes or []) if conn else [],
            "token_expires_at": conn.token_expires_at.isoformat() if conn and conn.token_expires_at else None,
            "has_refresh_token": bool(conn and conn.encrypted_refresh_token),
            "updated_at": conn.updated_at.isoformat() if conn else None,
        },
    }


@router.get("/google/connect")
def connect_google_workspace(
    mode: str = Query(default="redirect", pattern="^(redirect|json)$"),
    current_user: User = Depends(get_current_user),
):
    settings = get_settings()
    if not settings.google_oauth_configured:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env to connect Google Workspace.",
        )
    state = sign_oauth_state({"flow": "connect_workspace", "user_id": current_user.id})
    auth_url = build_google_auth_url(
        redirect_uri=settings.GOOGLE_CONNECT_REDIRECT_URI,
        scopes=WORKSPACE_SCOPES,
        state=state,
        offline=True,
        login_hint=current_user.email,
    )
    if mode == "json":
        return {"auth_url": auth_url}
    return RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)


@router.get("/google/callback")
async def connect_google_callback(
    request: Request,
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    frontend_base = settings.FRONTEND_URL.rstrip("/")
    if error:
        return RedirectResponse(
            url=f"{frontend_base}/connectors?error={urllib.parse.quote(error)}",
            status_code=status.HTTP_302_FOUND,
        )
    if not code or not state:
        return RedirectResponse(
            url=f"{frontend_base}/connectors?error=missing_code_or_state",
            status_code=status.HTTP_302_FOUND,
        )

    try:
        state_data = verify_oauth_state(state, db=db, expected_flow="connect_workspace")
        user_id = state_data.get("user_id")
        if not user_id:
            raise ValueError("Missing user_id in OAuth state")
        session_tok = extract_token_from_request(request)
        if session_tok:
            tok_payload = decode_access_token(session_tok)
            if tok_payload.get("sub") != user_id:
                raise ValueError("Authenticated session does not match OAuth callback user")
        user = db.get(User, user_id)
        if user is None:
            raise ValueError("User no longer exists")
        token_data = await exchange_code_for_tokens(
            code=code, redirect_uri=settings.GOOGLE_CONNECT_REDIRECT_URI
        )
        access_tok = token_data["access_token"]
        refresh_tok = token_data.get("refresh_token")
        expires_in = token_data.get("expires_in", 3600)
        scope_str = str(token_data.get("scope") or "")
        scopes = [s.strip() for s in scope_str.split() if s.strip() in ALLOWED_GOOGLE_SCOPES]
        if not scopes:
            raise ValueError("Google OAuth did not grant any authorized workspace scopes")
        userinfo = await fetch_google_userinfo(access_tok)
        if userinfo.get("email_verified") is False:
            raise ValueError("Google account email is not verified")
        provider_email = str(userinfo.get("email") or user.email).strip().lower()
    except Exception as exc:
        safe_err = redact_secrets(str(exc))
        return RedirectResponse(
            url=f"{frontend_base}/connectors?error={urllib.parse.quote(safe_err)}",
            status_code=status.HTTP_302_FOUND,
        )

    conn = upsert_oauth_connection(
        db,
        user_id=user.id,
        provider_email=provider_email,
        access_token=access_tok,
        refresh_token=refresh_tok,
        expires_in=expires_in,
        scopes=scopes,
    )
    register_resource(
        db,
        owner_user_id=user.id,
        external_id=provider_email,
        resource_type="mailbox",
        title=f"Gmail ({provider_email})",
        sensitivity="internal",
    )
    db.add(
        AuditLog(
            user_id=user.id,
            environment="protected",
            event_type="GOOGLE_WORKSPACE_CONNECTED",
            actor=user.email,
            resource_type="oauth_connection",
            resource_id=conn.id,
            decision="ALLOW",
            risk_score=10,
            reason_codes=["GOOGLE_OAUTH_CONNECTED"],
            summary=f"Connected Google Workspace ({provider_email}) with {len(conn.granted_scopes)} scopes.",
            context_json={"provider_email": provider_email, "scopes": conn.granted_scopes},
        )
    )
    db.commit()
    return RedirectResponse(
        url=f"{frontend_base}/connectors?connected=1",
        status_code=status.HTTP_302_FOUND,
    )


@router.post("/google/sync")
async def sync_google_drive_resources(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Fetch real Google Drive Docs/Sheets/Folders and register them in resource_registry."""
    try:
        access_token, _ = await get_valid_google_access_token_async(
            db, user_id=current_user.id, required_scopes=["drive_any"]
        )
        with gateway_execution_context():
            listing = await drive_adapter.list_files_async(access_token, page_size=50)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    synced = []
    for f in listing.get("files", []):
        rtype = f.get("resource_type")
        if rtype not in ("google_doc", "google_sheet", "drive_folder"):
            continue
        reg = register_resource(
            db,
            owner_user_id=current_user.id,
            external_id=str(f["file_id"]),
            resource_type=rtype,
            title=str(f.get("title") or f["file_id"]),
            sensitivity="internal",
            web_view_link=f.get("web_view_link"),
            metadata_json={"mime_type": f.get("mime_type"), "modified_time": f.get("modified_time")},
        )
        synced.append({"id": reg.id, "external_id": reg.external_id, "title": reg.title, "resource_type": reg.resource_type})
    db.commit()
    return {"synced_count": len(synced), "resources": synced}


@router.post("/google/disconnect")
async def disconnect_google_workspace(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conn = (
        db.query(OAuthConnection)
        .filter(OAuthConnection.user_id == current_user.id, OAuthConnection.provider == "google")
        .first()
    )
    if conn is None:
        return {"status": "already_disconnected"}

    try:
        token_to_revoke = decrypt_token(conn.encrypted_refresh_token) or decrypt_token(conn.encrypted_access_token)
        await revoke_google_token(token_to_revoke)
    except Exception:
        pass

    conn.status = "REVOKED"
    conn.encrypted_access_token = ""
    conn.encrypted_refresh_token = None
    db.add(
        AuditLog(
            user_id=current_user.id,
            environment="protected",
            event_type="GOOGLE_WORKSPACE_DISCONNECTED",
            actor=current_user.email,
            resource_type="oauth_connection",
            resource_id=conn.id,
            decision="ALLOW",
            risk_score=10,
            reason_codes=["GOOGLE_OAUTH_REVOKED"],
            summary=f"Disconnected and revoked Google Workspace OAuth for {conn.provider_email}.",
            context_json={"provider_email": conn.provider_email},
        )
    )
    db.commit()
    return {"status": "disconnected"}
