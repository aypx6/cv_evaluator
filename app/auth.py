"""Optional RBAC and HMAC-signed session authentication using Python stdlib only."""
from __future__ import annotations
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from fastapi import HTTPException, Request

logger = logging.getLogger("cv_evaluator.auth")
VALID_USER_ROLES = ("admin", "recruiter", "hiring_manager")
SESSION_COOKIE_NAME = "cv_eval_session"

_FALLBACK_SECRET = secrets.token_urlsafe(32)
_WEAK_SECRET_VALUES = {"", "change-this-secret-in-production", "replace-with-a-long-random-secret"}


def auth_enabled() -> bool:
    return os.environ.get("CV_EVALUATOR_AUTH_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")


def cookie_secure(request: Request | None = None) -> bool:
    raw = os.environ.get("CV_EVALUATOR_COOKIE_SECURE", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return bool(request and request.url.scheme == "https")


def has_weak_auth_secret() -> bool:
    configured = os.environ.get("CV_EVALUATOR_AUTH_SECRET", "").strip()
    return configured in _WEAK_SECRET_VALUES or len(configured) < 16


def _auth_secret() -> bytes:
    configured = os.environ.get("CV_EVALUATOR_AUTH_SECRET", "").strip()
    if auth_enabled() and configured in _WEAK_SECRET_VALUES:
        logger.warning("CV_EVALUATOR_AUTH_SECRET is unset or uses a placeholder value; configure a strong random secret for multi-worker/production deployments.")
    return (configured or _FALLBACK_SECRET).encode("utf-8")


def _session_ttl_seconds() -> int:
    try:
        hours = float(os.environ.get("CV_EVALUATOR_SESSION_TTL_HOURS", "12"))
    except ValueError:
        hours = 12.0
    return max(300, int(hours * 3600))


def hash_password(password: str) -> str:
    if not password or len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return "pbkdf2_sha256$" + base64.urlsafe_b64encode(salt).decode("ascii") + "$" + base64.urlsafe_b64encode(digest).decode("ascii")


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, b64_salt, b64_digest = stored_hash.split("$", 2)
        if scheme != "pbkdf2_sha256":
            return False
        salt = base64.urlsafe_b64decode(b64_salt.encode("ascii"))
        expected = base64.urlsafe_b64decode(b64_digest.encode("ascii"))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def create_session_token(username: str, role: str) -> str:
    payload = {
        "u": username,
        "r": role,
        "exp": int(time.time()) + _session_ttl_seconds(),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_auth_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(token: str) -> dict | None:
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.rsplit(".", 1)
        expected_sig = hmac.new(_auth_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        role = payload.get("r")
        username = payload.get("u")
        if not username or role not in VALID_USER_ROLES:
            return None
        return {"username": username, "role": role}
    except Exception:
        return None


def extract_request_user(request: Request) -> dict | None:
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        user = verify_session_token(token)
        if user:
            return user
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME, "")
    return verify_session_token(cookie_token)


def require_role(allowed_roles: tuple[str, ...]):
    def _dep(request: Request) -> dict:
        if not auth_enabled():
            return {"username": "local_reviewer", "role": "admin", "auth_enabled": False}
        user = extract_request_user(request)
        if not user:
            raise HTTPException(401, "Authentication required.")
        if user["role"] not in allowed_roles:
            raise HTTPException(403, f"Insufficient permissions. Required role: {', '.join(allowed_roles)}")
        return {**user, "auth_enabled": True}
    return _dep
