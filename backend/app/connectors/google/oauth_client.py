import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
import secrets
import threading
from typing import Any, Optional
import urllib.parse

from cryptography.fernet import Fernet, InvalidToken
import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.common import utcnow
from app.models.oauth import OAuthConnection, OAuthStateNonce


GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"

LOGIN_SCOPES = [
    "openid",
    "email",
    "profile",
]

WORKSPACE_SCOPES = [
    "openid",
    "email",
    "profile",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.compose",
]


ALLOWED_GOOGLE_SCOPES = frozenset(WORKSPACE_SCOPES)
_USED_OAUTH_NONCES_LOCK = threading.Lock()
_USED_OAUTH_NONCES: dict[str, int] = {}

_SECRET_REDACT_PATTERNS = (
    re.compile(r"ya29\.[A-Za-z0-9._-]+"),
    re.compile(r"1//[A-Za-z0-9._-]+"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._-]+", re.IGNORECASE),
    re.compile(r'("(?:access_token|refresh_token|client_secret)"\s*:\s*")[^"]+(")', re.IGNORECASE),
)


def redact_secrets(text: str) -> str:
    """Redact OAuth access/refresh tokens and client secrets from logs or error strings."""
    out = str(text or "")
    for pat in _SECRET_REDACT_PATTERNS:
        if pat.groups >= 2:
            out = pat.sub(r"\1[REDACTED]\2", out)
        elif pat.groups == 1:
            out = pat.sub(r"\1[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED_TOKEN]", out)
    return out


def _get_fernet() -> Fernet:
    """Resolve Fernet cipher using OAUTH_ENCRYPTION_KEY (required in production)."""
    settings = get_settings()
    raw_key = settings.OAUTH_ENCRYPTION_KEY.strip()
    if settings.is_production and not raw_key:
        raise RuntimeError("OAUTH_ENCRYPTION_KEY must be configured in production.")
    if raw_key:
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception:
            # Allow arbitrary passphrase in OAUTH_ENCRYPTION_KEY by deriving 32-byte key
            digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
            return Fernet(base64.urlsafe_b64encode(digest))
    digest = hashlib.sha256(f"pact-oauth-vault:{settings.SECRET_KEY}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_token(plaintext: str) -> str:
    if not plaintext:
        return ""
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_token(ciphertext: Optional[str]) -> str:
    if not ciphertext:
        return ""
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise RuntimeError("Failed to decrypt OAuth token from vault") from exc


def sign_oauth_state(payload: dict[str, Any]) -> str:
    settings = get_settings()
    data = {
        **payload,
        "nonce": secrets.token_urlsafe(12),
        "iat": int(datetime.now(timezone.utc).timestamp()),
    }
    raw = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode("utf-8")).decode("utf-8")
    sig = hmac.new(settings.SECRET_KEY.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def verify_oauth_state(
    state: str,
    *,
    db: Optional[Session] = None,
    expected_flow: Optional[str] = None,
    max_age_seconds: int = 900,
) -> dict[str, Any]:
    settings = get_settings()
    if "." not in state:
        raise ValueError("Malformed OAuth state parameter")
    raw, sig = state.rsplit(".", 1)
    expected = hmac.new(settings.SECRET_KEY.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise ValueError("Invalid OAuth state signature")
    data = json.loads(base64.urlsafe_b64decode(raw.encode("utf-8")).decode("utf-8"))
    if expected_flow is not None and data.get("flow") != expected_flow:
        raise ValueError("Invalid OAuth state flow")
    nonce = str(data.get("nonce") or "").strip()
    if not nonce:
        raise ValueError("Missing OAuth state nonce")

    issued = int(data.get("iat", 0))
    now_ts = int(datetime.now(timezone.utc).timestamp())
    if issued > now_ts + 60 or now_ts - issued > max_age_seconds:
        raise ValueError("OAuth state expired")

    if db is not None:
        now_dt = utcnow()
        db.query(OAuthStateNonce).filter(OAuthStateNonce.expires_at <= now_dt).delete(synchronize_session=False)
        db.add(
            OAuthStateNonce(
                nonce=nonce,
                flow=str(data.get("flow") or "unknown")[:64],
                expires_at=now_dt + timedelta(seconds=max_age_seconds),
            )
        )
        try:
            db.flush()
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise ValueError("OAuth state has already been used (replay rejected)") from exc
    else:
        with _USED_OAUTH_NONCES_LOCK:
            expired_keys = [k for k, exp in _USED_OAUTH_NONCES.items() if exp <= now_ts]
            for k in expired_keys:
                _USED_OAUTH_NONCES.pop(k, None)
            if nonce in _USED_OAUTH_NONCES:
                raise ValueError("OAuth state has already been used (replay rejected)")
            _USED_OAUTH_NONCES[nonce] = now_ts + max_age_seconds

    return data


def build_google_auth_url(
    *,
    redirect_uri: str,
    scopes: list[str],
    state: str,
    offline: bool = False,
    login_hint: Optional[str] = None,
) -> str:
    settings = get_settings()
    if not settings.google_oauth_configured:
        raise RuntimeError("Google OAuth is not configured (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET missing).")
    params: dict[str, str] = {
        "client_id": settings.GOOGLE_CLIENT_ID.strip(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": state,
        "include_granted_scopes": "true",
    }
    if offline:
        params["access_type"] = "offline"
        params["prompt"] = "consent"
    else:
        params["prompt"] = "select_account"
    if login_hint:
        params["login_hint"] = login_hint
    return f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"


async def exchange_code_for_tokens(*, code: str, redirect_uri: str) -> dict[str, Any]:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.GOOGLE_CLIENT_ID.strip(),
                "client_secret": settings.GOOGLE_CLIENT_SECRET.strip(),
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        resp.raise_for_status()
        return resp.json()


async def fetch_google_userinfo(access_token: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        resp.raise_for_status()
        return resp.json()


async def revoke_google_token(token: str) -> bool:
    if not token:
        return True
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(GOOGLE_REVOKE_URL, params={"token": token})
            return resp.status_code in (200, 400)
    except Exception:
        return False


def upsert_oauth_connection(
    db: Session,
    *,
    user_id: str,
    provider_email: str,
    access_token: str,
    refresh_token: Optional[str],
    expires_in: Optional[int],
    scopes: list[str],
) -> OAuthConnection:
    conn = (
        db.query(OAuthConnection)
        .filter(OAuthConnection.user_id == user_id, OAuthConnection.provider == "google")
        .first()
    )
    expires_at = utcnow() + timedelta(seconds=int(expires_in or 3600))
    enc_access = encrypt_token(access_token)
    enc_refresh = encrypt_token(refresh_token) if refresh_token else None

    if conn is None:
        conn = OAuthConnection(
            user_id=user_id,
            provider="google",
            provider_email=provider_email.strip().lower(),
            encrypted_access_token=enc_access,
            encrypted_refresh_token=enc_refresh,
            token_expires_at=expires_at,
            granted_scopes=scopes,
            status="CONNECTED",
        )
        db.add(conn)
    else:
        conn.provider_email = provider_email.strip().lower()
        conn.encrypted_access_token = enc_access
        if enc_refresh:
            conn.encrypted_refresh_token = enc_refresh
        conn.token_expires_at = expires_at
        if scopes:
            conn.granted_scopes = list(dict.fromkeys([*(conn.granted_scopes or []), *scopes]))
        conn.status = "CONNECTED"
        conn.updated_at = utcnow()
    db.flush()
    return conn


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _needs_refresh(conn: OAuthConnection) -> bool:
    if not conn.token_expires_at:
        return False
    return _as_utc(conn.token_expires_at) <= utcnow() + timedelta(seconds=90)


def check_user_has_scopes(conn: Optional[OAuthConnection], required_scopes: list[str]) -> tuple[bool, list[str]]:
    if conn is None or conn.status != "CONNECTED":
        return False, required_scopes
    if not required_scopes:
        return True, []
    granted = set(conn.granted_scopes or [])
    # Any drive scope satisfies general drive checks if listed as alternative
    missing: list[str] = []
    for req in required_scopes:
        if req == "drive_any":
            if not (granted & {
                "https://www.googleapis.com/auth/drive",
                "https://www.googleapis.com/auth/drive.readonly",
                "https://www.googleapis.com/auth/drive.file",
            }):
                missing.append("https://www.googleapis.com/auth/drive.readonly")
        elif req == "gmail_read":
            if not (granted & {
                "https://www.googleapis.com/auth/gmail.readonly",
                "https://www.googleapis.com/auth/gmail.modify",
                "https://mail.google.com/",
            }):
                missing.append("https://www.googleapis.com/auth/gmail.readonly")
        elif req == "gmail_send":
            if not (granted & {
                "https://www.googleapis.com/auth/gmail.send",
                "https://www.googleapis.com/auth/gmail.compose",
                "https://www.googleapis.com/auth/gmail.modify",
                "https://mail.google.com/",
            }):
                missing.append("https://www.googleapis.com/auth/gmail.send")
        elif req not in granted and "https://www.googleapis.com/auth/drive" not in granted:
            missing.append(req)
    return len(missing) == 0, missing


async def get_valid_google_access_token_async(
    db: Session,
    *,
    user_id: str,
    required_scopes: Optional[list[str]] = None,
) -> tuple[str, OAuthConnection]:
    """Decrypt and refresh Google OAuth access token strictly after PactGateway authorization."""
    conn = (
        db.query(OAuthConnection)
        .filter(OAuthConnection.user_id == user_id, OAuthConnection.provider == "google")
        .first()
    )
    if conn is None or conn.status != "CONNECTED":
        raise RuntimeError("No active Google Workspace OAuth connection found for user.")

    ok, missing = check_user_has_scopes(conn, required_scopes or [])
    if not ok:
        raise RuntimeError(f"Connected Google account lacks required scopes: {', '.join(missing)}")

    if not _needs_refresh(conn):
        return decrypt_token(conn.encrypted_access_token), conn

    refresh_tok = decrypt_token(conn.encrypted_refresh_token)
    if not refresh_tok:
        conn.status = "EXPIRED"
        db.commit()
        raise RuntimeError("Google access token expired and no refresh_token is stored; reconnect Google Workspace.")

    settings = get_settings()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": settings.GOOGLE_CLIENT_ID.strip(),
                "client_secret": settings.GOOGLE_CLIENT_SECRET.strip(),
                "refresh_token": refresh_tok,
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code != 200:
            conn.status = "EXPIRED"
            db.commit()
            raise RuntimeError(f"Failed to refresh Google OAuth token (HTTP {resp.status_code}).")
        data = resp.json()

    new_access = data["access_token"]
    conn.encrypted_access_token = encrypt_token(new_access)
    if data.get("refresh_token"):
        conn.encrypted_refresh_token = encrypt_token(data["refresh_token"])
    if data.get("scope"):
        rotated_scopes = [s.strip() for s in str(data["scope"]).split() if s.strip() in ALLOWED_GOOGLE_SCOPES]
        if rotated_scopes:
            conn.granted_scopes = list(dict.fromkeys(rotated_scopes))
    conn.token_expires_at = utcnow() + timedelta(seconds=int(data.get("expires_in", 3600)))
    conn.status = "CONNECTED"
    conn.updated_at = utcnow()
    db.commit()
    return new_access, conn


def get_valid_google_access_token_sync(
    db: Session,
    *,
    user_id: str,
    required_scopes: Optional[list[str]] = None,
) -> tuple[str, OAuthConnection]:
    """Synchronous counterpart for token retrieval/refresh in sync tool execution paths."""
    conn = (
        db.query(OAuthConnection)
        .filter(OAuthConnection.user_id == user_id, OAuthConnection.provider == "google")
        .first()
    )
    if conn is None or conn.status != "CONNECTED":
        raise RuntimeError("No active Google Workspace OAuth connection found for user.")

    ok, missing = check_user_has_scopes(conn, required_scopes or [])
    if not ok:
        raise RuntimeError(f"Connected Google account lacks required scopes: {', '.join(missing)}")

    if not _needs_refresh(conn):
        return decrypt_token(conn.encrypted_access_token), conn

    refresh_tok = decrypt_token(conn.encrypted_refresh_token)
    if not refresh_tok:
        conn.status = "EXPIRED"
        db.commit()
        raise RuntimeError("Google access token expired and no refresh_token is stored.")

    settings = get_settings()
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": settings.GOOGLE_CLIENT_ID.strip(),
                "client_secret": settings.GOOGLE_CLIENT_SECRET.strip(),
                "refresh_token": refresh_tok,
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code != 200:
            conn.status = "EXPIRED"
            db.commit()
            raise RuntimeError(f"Failed to refresh Google OAuth token (HTTP {resp.status_code}).")
        data = resp.json()

    new_access = data["access_token"]
    conn.encrypted_access_token = encrypt_token(new_access)
    if data.get("refresh_token"):
        conn.encrypted_refresh_token = encrypt_token(data["refresh_token"])
    if data.get("scope"):
        rotated_scopes = [s.strip() for s in str(data["scope"]).split() if s.strip() in ALLOWED_GOOGLE_SCOPES]
        if rotated_scopes:
            conn.granted_scopes = list(dict.fromkeys(rotated_scopes))
    conn.token_expires_at = utcnow() + timedelta(seconds=int(data.get("expires_in", 3600)))
    conn.status = "CONNECTED"
    conn.updated_at = utcnow()
    db.commit()
    return new_access, conn
