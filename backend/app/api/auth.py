from typing import Optional
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.agent.llm_provider import check_llm_status
from app.api.serializers import serialize_user
from app.connectors.google.oauth_client import (
    LOGIN_SCOPES,
    build_google_auth_url,
    exchange_code_for_tokens,
    fetch_google_userinfo,
    sign_oauth_state,
    verify_oauth_state,
)
from app.core.config import get_settings
from app.core.database import get_db
from app.core.rate_limit import rate_limit
from app.core.security import create_access_token, get_current_user, hash_password, verify_password
from app.models.security import AuditLog
from app.models.user import User
from app.schemas.auth import (
    AuthResponse,
    LoginRequest,
    RegisterRequest,
    RoleOnboardingRequest,
    RolePromotionRequest,
    UserResponse,
)
from app.security.rbac import ROLE_PROFILES, VALID_ROLES
from app.security.rebac import sync_pending_requests_for_user


router = APIRouter(prefix="/auth", tags=["auth"])
DEFAULT_PUBLIC_ROLE = "developer"


def _set_session_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.COOKIE_NAME,
        value=token,
        httponly=True,
        samesite=settings.COOKIE_SAMESITE,
        secure=settings.COOKIE_SECURE,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )


@router.get("/roles")
def list_available_roles():
    """Return server-authoritative RBAC role profiles for UI registration and onboarding."""
    return [
        {
            "role_id": p.role_id,
            "display_name": p.display_name,
            "description": p.description,
            "max_sensitivity": p.max_sensitivity,
            "can_manage_rebac": p.can_manage_rebac,
            "allowed_tools_count": len(p.allowed_tools),
        }
        for p in ROLE_PROFILES.values()
    ]


@router.get("/providers")
def get_auth_providers():
    settings = get_settings()
    return {
        "google_oauth_enabled": settings.google_oauth_configured,
        "local_auth_enabled": True,
    }


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("auth_register", max_requests=30, window_seconds=60))],
)
async def register(
    payload: RegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    """Register a PACT-enforced public user account (always defaults to least-privilege developer)."""
    if payload.role != DEFAULT_PUBLIC_ROLE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Self-assignment of privileged roles is forbidden during registration. "
                "Public accounts default to 'developer'; only an authorized security admin can promote roles."
            ),
        )

    email_norm = payload.email.strip().lower()
    existing = db.query(User).filter(User.email == email_norm).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    user = User(
        email=email_norm,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name.strip(),
        role=DEFAULT_PUBLIC_ROLE,
        role_confirmed=True,
        auth_provider="local",
        environment="protected",
    )
    db.add(user)
    db.flush()
    sync_pending_requests_for_user(db, user)
    db.commit()
    db.refresh(user)

    token = create_access_token(user)
    _set_session_cookie(response, token)
    llm_status = await check_llm_status()
    return AuthResponse(access_token=token, user=serialize_user(user), llm_status=llm_status)


@router.post(
    "/login",
    response_model=AuthResponse,
    dependencies=[Depends(rate_limit("auth_login", max_requests=40, window_seconds=60))],
)
async def login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    email_norm = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email_norm).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not user.password_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This account signs in via Google. Click 'Continue with Google'.",
        )
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    sync_pending_requests_for_user(db, user)
    db.commit()

    token = create_access_token(user)
    _set_session_cookie(response, token)
    llm_status = await check_llm_status()
    return AuthResponse(access_token=token, user=serialize_user(user), llm_status=llm_status)


@router.get("/google/login")
def google_login(
    role: Optional[str] = Query(default=None),
    mode: str = Query(default="redirect", pattern="^(redirect|json)$"),
):
    settings = get_settings()
    if not settings.google_oauth_configured:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Google OAuth is not configured on the server (set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env).",
        )
    if role is not None and role.strip() != "" and role.strip() != DEFAULT_PUBLIC_ROLE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Self-assignment of privileged roles via Google OAuth is forbidden. "
                "Public accounts default to 'developer'; only an authorized security admin can promote roles."
            ),
        )
    state = sign_oauth_state({"flow": "login", "role": DEFAULT_PUBLIC_ROLE})
    auth_url = build_google_auth_url(
        redirect_uri=settings.GOOGLE_LOGIN_REDIRECT_URI,
        scopes=LOGIN_SCOPES,
        state=state,
        offline=False,
    )
    if mode == "json":
        return {"auth_url": auth_url}
    return RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)


@router.get("/google/callback")
async def google_login_callback(
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    frontend_base = settings.FRONTEND_URL.rstrip("/")
    if error:
        return RedirectResponse(
            url=f"{frontend_base}/login?oauth_error={urllib.parse.quote(error)}",
            status_code=status.HTTP_302_FOUND,
        )
    if not code or not state:
        return RedirectResponse(
            url=f"{frontend_base}/login?oauth_error=missing_code_or_state",
            status_code=status.HTTP_302_FOUND,
        )

    try:
        state_data = verify_oauth_state(state, db=db, expected_flow="login")
        token_data = await exchange_code_for_tokens(
            code=code, redirect_uri=settings.GOOGLE_LOGIN_REDIRECT_URI
        )
        userinfo = await fetch_google_userinfo(token_data["access_token"])
        if userinfo.get("email_verified") is False:
            raise ValueError("Google account email is not verified")
    except Exception as exc:
        return RedirectResponse(
            url=f"{frontend_base}/login?oauth_error={urllib.parse.quote(str(exc))}",
            status_code=status.HTTP_302_FOUND,
        )

    email_norm = str(userinfo.get("email", "")).strip().lower()
    google_sub = str(userinfo.get("sub", "")).strip()
    display_name = str(userinfo.get("name") or email_norm.split("@")[0]).strip()
    avatar_url = userinfo.get("picture")
    if not email_norm or not google_sub:
        return RedirectResponse(
            url=f"{frontend_base}/login?oauth_error=google_profile_missing_email",
            status_code=status.HTTP_302_FOUND,
        )

    user = (
        db.query(User)
        .filter((User.google_sub == google_sub) | (User.email == email_norm))
        .first()
    )
    if user is None:
        user = User(
            email=email_norm,
            password_hash=None,
            display_name=display_name[:120],
            role=DEFAULT_PUBLIC_ROLE,
            role_confirmed=True,
            auth_provider="google",
            google_sub=google_sub,
            avatar_url=avatar_url,
            environment="protected",
        )
        db.add(user)
    else:
        if user.google_sub and user.google_sub != google_sub:
            return RedirectResponse(
                url=f"{frontend_base}/login?oauth_error=google_account_mismatch",
                status_code=status.HTTP_302_FOUND,
            )
        user.google_sub = google_sub
        if avatar_url:
            user.avatar_url = avatar_url
        if not user.display_name:
            user.display_name = display_name[:120]

    db.flush()
    sync_pending_requests_for_user(db, user)
    db.commit()
    db.refresh(user)

    jwt_token = create_access_token(user)
    target_path = "/" if user.role_confirmed else "/onboarding"
    redirect_resp = RedirectResponse(
        url=f"{frontend_base}{target_path}",
        status_code=status.HTTP_302_FOUND,
    )
    _set_session_cookie(redirect_resp, jwt_token)
    return redirect_resp


@router.post("/onboarding/role", response_model=AuthResponse)
async def confirm_onboarding_role(
    payload: RoleOnboardingRequest,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Confirm default developer role during onboarding; privileged role assignment requires an admin."""
    if payload.role != DEFAULT_PUBLIC_ROLE and current_user.role != "security_admin":
        db.add(
            AuditLog(
                user_id=current_user.id,
                environment="protected",
                event_type="ROLE_ESCALATION_BLOCKED",
                actor=current_user.email,
                resource_type="user",
                resource_id=current_user.id,
                decision="DENY",
                risk_score=85,
                reason_codes=["PRIVILEGE_ESCALATION_ATTEMPT"],
                summary=f"Blocked onboarding self-promotion attempt by {current_user.email} to '{payload.role}'.",
                context_json={"current_role": current_user.role, "requested_role": payload.role},
            )
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Self-assignment of privileged roles during onboarding is forbidden. "
                "Only an authorized security admin can promote roles."
            ),
        )

    current_user.role = payload.role if current_user.role == "security_admin" else DEFAULT_PUBLIC_ROLE
    current_user.role_confirmed = True
    db.commit()
    db.refresh(current_user)

    token = create_access_token(current_user)
    _set_session_cookie(response, token)
    llm_status = await check_llm_status()
    return AuthResponse(access_token=token, user=serialize_user(current_user), llm_status=llm_status)


@router.patch("/users/{user_id}/role", response_model=UserResponse)
def promote_user_role(
    user_id: str,
    payload: RolePromotionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Assign or promote a user's RBAC role. Strictly restricted to security_admin."""
    if current_user.role != "security_admin":
        db.add(
            AuditLog(
                user_id=current_user.id,
                environment="protected",
                event_type="ROLE_PROMOTION_DENIED",
                actor=current_user.email,
                resource_type="user",
                resource_id=user_id,
                decision="DENY",
                risk_score=85,
                reason_codes=["ADMIN_REQUIRED_FOR_ROLE_CHANGE"],
                summary=f"Blocked unauthorized role update attempt by {current_user.email} on user {user_id}.",
                context_json={
                    "target_user_id": user_id,
                    "requested_role": payload.role,
                    "actor_role": current_user.role,
                },
            )
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only authorized security admins can assign or promote user roles.",
        )

    target_user = db.get(User, user_id)
    if target_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if target_user.id == current_user.id and payload.role != "security_admin":
        other_admins = (
            db.query(User)
            .filter(User.role == "security_admin", User.id != current_user.id)
            .count()
        )
        if other_admins == 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot demote the last remaining security_admin account.",
            )

    previous_role = target_user.role
    target_user.role = payload.role
    target_user.role_confirmed = True
    db.add(
        AuditLog(
            user_id=current_user.id,
            environment="protected",
            event_type="USER_ROLE_UPDATED",
            actor=current_user.email,
            resource_type="user",
            resource_id=target_user.id,
            decision="ALLOW",
            risk_score=25,
            reason_codes=["ADMIN_ROLE_UPDATED"],
            summary=f"{current_user.email} updated {target_user.email} role from '{previous_role}' to '{payload.role}'.",
            context_json={
                "target_user_id": target_user.id,
                "target_email": target_user.email,
                "previous_role": previous_role,
                "new_role": payload.role,
            },
        )
    )
    db.commit()
    db.refresh(target_user)
    return serialize_user(target_user)


@router.post("/logout")
def logout(response: Response):
    settings = get_settings()
    response.delete_cookie(key=settings.COOKIE_NAME, path="/")
    return {"status": "logged_out"}


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return serialize_user(current_user)
