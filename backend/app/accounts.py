"""Private user accounts, signed sessions and Google OAuth.

Each account owns a private workspace id stamped on its feeds, watches and articles, so two
accounts never see each other's data. Sessions are signed tokens (``acct.<user>.<workspace>.<exp>.<sig>``)
sent as ``X-API-Key`` / ``Authorization`` or in the HttpOnly ``sd_session`` cookie.

Google OAuth uses the standard authorization-code flow. Set ``GOOGLE_CLIENT_ID`` and
``GOOGLE_CLIENT_SECRET`` (and optionally ``GOOGLE_REDIRECT_URI`` and ``APP_URL``) to enable it.
Email and password accounts work without any external provider.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import time
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .models import User

logger = logging.getLogger("signaldesk.accounts")

SESSION_COOKIE = "sd_session"
_PREFIX = "acct"
_STATE_PREFIX = "gstate"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PASSWORD_ITERATIONS = 200_000


def _secret() -> str:
    """Signing key for account tokens; deployments should set AUTH_SECRET or SESSION_SECRET."""
    return (config.AUTH_SECRET or config.SESSION_SECRET or config.API_TOKEN
            or "signaldesk-local-account-secret")


def _sign(payload: str) -> str:
    """Sign a payload with a key derived from the account secret."""
    return hmac.new(f"{_secret()}:account".encode(), payload.encode(), hashlib.sha256).hexdigest()


def new_workspace_id() -> str:
    """A fresh private workspace id for a new account."""
    return "acct_" + secrets.token_urlsafe(9)


def hash_password(password: str) -> str:
    """Hash a password with PBKDF2-SHA256 and a random salt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str | None) -> bool:
    """True when `password` matches the stored PBKDF2 hash."""
    if not stored:
        return False
    try:
        _, iterations, salt_hex, digest_hex = stored.split("$", 3)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def issue(user: User, now: float | None = None) -> str:
    """Create a signed session token for an account."""
    expires = int(now if now is not None else time.time()) + config.ACCOUNT_TTL_DAYS * 86400
    payload = f"{_PREFIX}.{user.id}.{user.workspace_id}.{expires}"
    return f"{payload}.{_sign(payload)}"


def _verify_kind(token: str, prefix: str, parts_count: int) -> list[str] | None:
    """Split and verify a signed token of the given kind; None when malformed, expired or forged."""
    parts = token.split(".")
    if len(parts) != parts_count or parts[0] != prefix:
        return None
    if not hmac.compare_digest(parts[-1], _sign(".".join(parts[:-1]))):
        return None
    return parts


def verify(token: str) -> str | None:
    """The private workspace id of a valid account session token, or None."""
    parts = _verify_kind(token, _PREFIX, 5)
    if not parts:
        return None
    try:
        expires = int(parts[3])
    except ValueError:
        return None
    if expires < time.time():
        return None
    return parts[2] or None


def token_user(token: str) -> int | None:
    """The account id of a valid session token, or None."""
    parts = _verify_kind(token, _PREFIX, 5)
    if not parts or verify(token) is None:
        return None
    try:
        return int(parts[1])
    except ValueError:
        return None


def issue_state(now: float | None = None) -> str:
    """Signed, short-lived OAuth state value to stop login CSRF."""
    expires = int(now if now is not None else time.time()) + 600
    nonce = secrets.token_urlsafe(12)
    payload = f"{_STATE_PREFIX}.{nonce}.{expires}"
    return f"{payload}.{_sign(payload)}"


def verify_state(state: str) -> bool:
    """True when an OAuth state value is authentic and not expired."""
    parts = _verify_kind(state, _STATE_PREFIX, 4)
    if not parts:
        return False
    try:
        return int(parts[2]) >= time.time()
    except ValueError:
        return False


def google_enabled() -> bool:
    """True when Google OAuth credentials are configured."""
    return bool(config.GOOGLE_CLIENT_ID and config.GOOGLE_CLIENT_SECRET)


def google_redirect_uri(request) -> str:
    """The callback URL registered with Google."""
    if config.GOOGLE_REDIRECT_URI:
        return config.GOOGLE_REDIRECT_URI
    return str(request.base_url).rstrip("/") + "/api/auth/google/callback"


def google_auth_url(redirect_uri: str) -> str:
    """The Google consent screen URL for this app."""
    params = {
        "client_id": config.GOOGLE_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "access_type": "online",
        "prompt": "select_account",
        "state": issue_state(),
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def exchange_google_code(code: str, redirect_uri: str) -> dict | None:
    """Trade an authorization code for the signed-in Google profile; None on failure."""
    try:
        token_resp = httpx.post(GOOGLE_TOKEN_URL, data={
            "code": code,
            "client_id": config.GOOGLE_CLIENT_ID,
            "client_secret": config.GOOGLE_CLIENT_SECRET,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }, timeout=15)
        token_resp.raise_for_status()
        access_token = token_resp.json().get("access_token")
        if not access_token:
            return None
        info_resp = httpx.get(GOOGLE_USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"}, timeout=15)
        info_resp.raise_for_status()
        info = info_resp.json()
    except Exception as exc:  # noqa: BLE001 - OAuth failures are reported, never crash the app
        logger.warning("[auth] Google OAuth exchange failed: %s", exc)
        return None
    if not info.get("sub") or not info.get("email"):
        return None
    return {
        "sub": str(info["sub"]),
        "email": str(info["email"]).strip().lower(),
        "name": (str(info.get("name")).strip() if info.get("name") else None),
        "picture": str(info["picture"]) if info.get("picture") else None,
    }


def normalize_email(email: str) -> str:
    """Trim and lowercase an email address."""
    return email.strip().lower()


def create_account(db: Session, email: str, password: str, name: str | None = None) -> User:
    """Create an email/password account and its private workspace."""
    user = User(
        email=normalize_email(email),
        name=(name or "").strip() or None,
        password_hash=hash_password(password),
        workspace_id=new_workspace_id(),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def upsert_google(db: Session, profile: dict) -> User:
    """Find the account for a Google profile, creating one (or linking by verified email) when new."""
    user = db.scalar(select(User).where(User.google_sub == profile["sub"]))
    if user is None:
        user = db.scalar(select(User).where(User.email == profile["email"]))
    if user is None:
        user = User(
            email=profile["email"],
            name=profile.get("name"),
            picture=profile.get("picture"),
            google_sub=profile["sub"],
            workspace_id=new_workspace_id(),
        )
        db.add(user)
    else:
        user.google_sub = profile["sub"]
        if profile.get("name") and not user.name:
            user.name = profile["name"]
        if profile.get("picture"):
            user.picture = profile["picture"]
    db.commit()
    db.refresh(user)
    return user


def delete_account(db: Session, user: User) -> None:
    """Delete an account and everything in its private workspace."""
    from . import workspace as workspace_logic  # local import to avoid a module cycle

    workspace_logic.reset(db, user.workspace_id)
    db.delete(user)
    db.commit()


def resolve_user(token: str, db: Session | None = None) -> User | None:
    """Resolve a session token to its User row."""
    user_id = token_user(token)
    if not user_id:
        return None
    if db is not None:
        return db.get(User, user_id)
    from .database import SessionLocal

    with SessionLocal() as session:
        return session.get(User, user_id)


def public(user: User) -> dict:
    """The safe public fields of an account."""
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "picture": user.picture,
        "workspace_id": user.workspace_id,
    }
