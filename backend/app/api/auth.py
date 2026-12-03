from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.agent.llm_provider import check_llm_status
from app.api.serializers import serialize_user
from app.core.config import get_settings
from app.core.database import get_db
from app.core.rate_limit import rate_limit
from app.core.security import create_access_token, get_current_user, hash_password, verify_password
from app.models.user import User
from app.schemas.auth import AuthResponse, LoginRequest, RegisterRequest, UserResponse

router = APIRouter(prefix="/auth", tags=["auth"])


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


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("auth_register", max_requests=20, window_seconds=60))],
)
async def register(
    payload: RegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    """Public registration ALWAYS creates a PACT Protected Workspace employee account."""
    email_norm = payload.email.strip().lower()
    existing = db.query(User).filter(User.email == email_norm).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    # Security invariant: never allow registering an unprotected/normal account or custom role
    user = User(
        email=email_norm,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name.strip(),
        role="employee",
        environment="protected",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(user)
    _set_session_cookie(response, token)
    llm_status = await check_llm_status()
    return AuthResponse(access_token=token, user=serialize_user(user), llm_status=llm_status)


@router.post(
    "/login",
    response_model=AuthResponse,
    dependencies=[Depends(rate_limit("auth_login", max_requests=30, window_seconds=60))],
)
async def login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    email_norm = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email_norm).first()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    token = create_access_token(user)
    _set_session_cookie(response, token)
    llm_status = await check_llm_status()
    return AuthResponse(access_token=token, user=serialize_user(user), llm_status=llm_status)


@router.post("/logout")
def logout(response: Response):
    settings = get_settings()
    response.delete_cookie(key=settings.COOKIE_NAME, path="/")
    return {"status": "logged_out"}


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return serialize_user(current_user)
