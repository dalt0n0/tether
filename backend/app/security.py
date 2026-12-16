"""Password hashing, login sessions and the encrypted credential vault."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request, WebSocket

from . import db
from .settings import settings

# With HTTPS the cookie carries the __Host- prefix: browsers then refuse a cookie of that name set with a
# Domain attribute or over plain http, so a page on a sibling subdomain can't plant its own session here
# ("cookie tossing") and make someone work, unknowingly, inside another person's account.
COOKIE = "__Host-tether_session" if settings.cookie_secure else "hz_session"


# ---- passwords (stdlib scrypt) -------------------------------------------------
def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, salt_b64, dk_b64 = stored.split("$")
        dk = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt_b64), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except Exception:
        return False


def ensure_admin() -> None:
    if db.one("SELECT id FROM users LIMIT 1"):
        return
    if not settings.admin_password:
        raise SystemExit("No users yet: set ADMIN_PASSWORD for the first start.")
    db.ex("INSERT INTO users(username,pw_hash,role,created_at,created_by) VALUES(?,?,?,?,?)",
          (settings.admin_username, hash_password(settings.admin_password), "admin", db.now(), "setup"))


def temp_password() -> str:
    """One-time password for new accounts and resets (must be changed at first sign-in)."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(4))


# ---- sessions --------------------------------------------------------------------
# Only a SHA-256 of each session token is stored, so a copy of the database can't be used to sign in.
def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(user_id: int, method: str = "password") -> str:
    token = secrets.token_urlsafe(32)
    db.ex("INSERT INTO sessions(token,user_id,expires_at,method) VALUES(?,?,?,?)",
          (_th(token), user_id, time.time() + settings.session_hours * 3600, method))
    db.ex("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
    return token


def _user_for_token(token: str | None) -> dict | None:
    if not token or len(token) > 100:
        return None
    u = db.one("SELECT u.id, u.username, u.role, u.display_name, u.must_change_password, s.method, "
               "u.totp_secret_enc IS NOT NULL AS mfa FROM sessions s JOIN users u ON u.id=s.user_id "
               "WHERE s.token=? AND s.expires_at > ? AND u.disabled=0", (_th(token), time.time()))
    if u and u["method"] == "entra":
        # Signed in through Entra: Entra enforces MFA (Conditional Access) and there is no Tether password.
        u["must_change_password"], u["mfa"] = 0, 1
    return u


# ---- roles ---------------------------------------------------------------------------
# viewer: sees everything, runs nothing. operator: chat, approvals, console, connect commands,
# workflows. admin: also users, settings, MCP servers, workflow editing.
ROLES = ("viewer", "operator", "admin")


def has_role(user: dict, role: str) -> bool:
    return ROLES.index(user.get("role") or "viewer") >= ROLES.index(role)


# Until an account has changed its one-time password (and set up two-factor when REQUIRE_MFA is on),
# it can only reach these.
_SETUP_EXEMPT = ("/api/me", "/api/mfa/", "/api/logout", "/api/password")


def _gate(user: dict, path: str) -> None:
    if path.startswith(_SETUP_EXEMPT):
        return
    if user["must_change_password"]:
        raise HTTPException(403, "password_change_required")
    if settings.require_mfa and not user["mfa"]:
        raise HTTPException(403, "mfa_setup_required")


def require_user(request: Request) -> dict:
    user = _user_for_token(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "Not signed in")
    _gate(user, request.url.path)
    return user


def require_role(role: str):
    def dep(request: Request) -> dict:
        user = require_user(request)
        if not has_role(user, role):
            raise HTTPException(403, f"This needs the {role} role")
        return user
    return dep


def ws_user(ws: WebSocket) -> dict | None:
    return ws_user_for_token(ws.cookies.get(COOKIE))


def ws_user_for_token(token: str | None) -> dict | None:
    """The account behind a WebSocket's session, checked again for every action on a long-lived socket:
    disabling, deleting or demoting someone, or resetting their password, takes effect at once."""
    user = _user_for_token(token)
    if not user or user["must_change_password"] or (settings.require_mfa and not user["mfa"]):
        return None
    return user


def delete_session(token: str | None) -> None:
    if token:
        db.ex("DELETE FROM sessions WHERE token=?", (_th(token),))


def delete_user_sessions(user_id: int, keep: str | None = None) -> None:
    db.ex("DELETE FROM sessions WHERE user_id=? AND token<>?", (user_id, _th(keep) if keep else ""))

# ---- TOTP (RFC 6238) two-factor ------------------------------------------------------
_totp_last_step: dict[int, int] = {}  # user id -> last accepted time step (blocks code replay)


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _totp(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, step.to_bytes(8, "big"), hashlib.sha1).digest()
    o = digest[-1] & 0x0F
    return f"{(int.from_bytes(digest[o:o + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06d}"


def verify_totp(secret: str, code: str, user_id: int | None = None) -> bool:
    code = (code or "").strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return False
    now = int(time.time() // 30)
    for step in (now - 1, now, now + 1):
        if hmac.compare_digest(_totp(secret, step), code):
            if user_id is not None:
                if _totp_last_step.get(user_id, -1) >= step:
                    return False  # already used
                _totp_last_step[user_id] = step
            return True
    return False


def totp_uri(secret: str, username: str) -> str:
    from urllib.parse import quote
    return f"otpauth://totp/Tether:{quote(username)}?secret={secret}&issuer=Tether&digits=6&period=30"


# ---- vault -------------------------------------------------------------------------
def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(("vault:" + settings.secret_key).encode()).digest())
    return Fernet(key)


def encrypt(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken:
        raise RuntimeError("Could not decrypt a stored secret: SECRET_KEY changed since it was saved.")
