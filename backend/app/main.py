from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, attachments, backup, db, mcp_oauth, providers, routing, sso, summaries, updates, web, workflows
from .agent import DEFAULTS, MODES, cfg, conv_host_ids, record_usage, runners, stored_messages, watchers
from .mcp_manager import mcp
from .remote import MIN_IDLE, RESUME_DAYS, AgentSession, check_idle, enrollment, limits, remote, upsert_host
from .security import (COOKIE, ROLES, create_session, decrypt, delete_session, delete_user_sessions, encrypt,
                       ensure_admin, has_role, hash_password, new_totp_secret, require_role, require_user,
                       temp_password, totp_uri, verify_password, verify_totp, ws_user, ws_user_for_token)
from .settings import settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.validate()
    db.conn()
    ensure_admin()
    providers.migrate_env_key()
    workflows.seed()
    await mcp.start_all()
    reaper = asyncio.create_task(remote.reap())
    watcher = asyncio.create_task(updates.watch(lambda: bool(cfg("update_check"))))
    backups = asyncio.create_task(backup.watch(cfg))
    yield
    reaper.cancel()
    watcher.cancel()
    backups.cancel()
    await mcp.stop_all()
    await remote.close_all()


log = logging.getLogger("tether")
app = FastAPI(title="Tether", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
User = Depends(require_user)          # any signed-in account (viewers included)
Operator = Depends(require_role("operator"))  # may run things
Admin = Depends(require_role("admin"))        # may change configuration and accounts

# Paths reachable from the internet (the port-forwarded side). Everything else is admin-only.
PUBLIC_PREFIXES = ("/c/", "/ws/agent", mcp_oauth.CALLBACK_PATH, mcp_oauth.CLIENT_METADATA_PATH, "/api/health")
_ADMIN_NETS = settings.admin_networks()
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def _client_ip(scope) -> str:
    c = scope.get("client")
    return c[0] if c else ""


def _admin_allowed(ip: str) -> bool:
    if not _ADMIN_NETS:
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in n for n in _ADMIN_NETS)


class GuardMiddleware:
    """Admin UI/API only from allowed networks; security headers on every HTTP response."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if not path.startswith(PUBLIC_PREFIXES) and not _admin_allowed(_client_ip(scope)):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 4403})
                return
            return await PlainTextResponse("Not found", 404)(scope, receive, send)
        if scope["type"] == "websocket":
            return await self.app(scope, receive, send)
        limit = _body_limit(path)
        if _body_too_large(scope, limit):
            return await JSONResponse({"detail": "Request too large"}, 413)(scope, receive, send)
        if not path.startswith(PUBLIC_PREFIXES) and _cross_site(scope):
            return await JSONResponse({"detail": "Cross-site request refused"}, 403)(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                h = message.setdefault("headers", [])
                present = {bytes(k).lower() for k, _ in h}
                for k, v in (("x-content-type-options", "nosniff"), ("x-frame-options", "DENY"),
                             ("referrer-policy", "no-referrer"), ("content-security-policy", CSP),
                             ("permissions-policy", "camera=(), microphone=(), geolocation=()"),
                             ("x-robots-tag", "noindex, nofollow"),
                             ("cache-control", "no-store")):
                    if k.encode() not in present:  # a route's own header (e.g. Cache-Control) wins
                        h.append((k.encode(), v.encode()))
            await send(message)

        seen = 0

        async def receive_capped():
            # Content-Length is checked above; a chunked body has none, so count what actually arrives.
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise BodyTooLarge()
            return message

        try:
            return await self.app(scope, receive_capped, send_with_headers)
        except BodyTooLarge:
            return await JSONResponse({"detail": "Request too large"}, 413)(scope, receive, send)


app.add_middleware(GuardMiddleware)


_UNSAFE = ("POST", "PUT", "PATCH", "DELETE")
MAX_PROMPT = 100_000  # characters in one chat message
MAX_BODY = 2 * 1024 * 1024  # API bodies are small JSON; chat text goes over the WebSocket


class BodyTooLarge(HTTPException):
    """An HTTPException so FastAPI passes it through body parsing unchanged (anything else becomes a 400)."""

    def __init__(self) -> None:
        super().__init__(413, "Request too large")


def _body_limit(path: str) -> int:
    return attachments.MAX_UPLOAD + 4096 if path == "/api/attachments" else MAX_BODY


def _body_too_large(scope, limit: int = MAX_BODY) -> bool:
    for k, v in scope.get("headers", []):
        if k.lower() == b"content-length":
            try:
                return int(v) > limit
            except ValueError:
                return True
    return False


def _cross_site(scope) -> bool:
    """A state-changing request that a browser says came from another origin.

    The session cookie is SameSite=Strict, but "same site" covers sibling subdomains: a page on any other
    host under the same registrable domain could still post here with the cookie. Browsers always send
    Origin on cross-origin POSTs (and Sec-Fetch-Site), so refuse those. Requests without either header
    (curl, tests, old clients) have no ambient cookie to abuse and are left to the normal checks.
    """
    if scope.get("method") not in _UNSAFE:
        return False
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
    site = headers.get("sec-fetch-site", "")
    if site in ("cross-site", "same-site"):
        return True
    origin = headers.get("origin", "")
    if origin and origin != "null":
        return origin.split("://", 1)[-1] != headers.get("host", "")
    return origin == "null"


def _origin_ok(ws: WebSocket) -> bool:
    """Block cross-site WebSocket hijacking on the UI sockets."""
    origin = ws.headers.get("origin", "")
    host = ws.headers.get("host", "")
    return bool(origin) and origin.split("://", 1)[-1] == host


# ------------------------------------------------------------------------ auth ----
class LoginIn(BaseModel):
    username: str
    password: str
    totp: str | None = None


_failed: dict[str, list[float]] = {}  # "ip:<addr>" / "user:<name>" -> failure times
_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")
_WINDOW = 900
_IP_LIMIT, _USER_LIMIT = 10, 20  # failures per 15 minutes from one address / against one account


def _recent(key: str) -> list[float]:
    return [t for t in _failed.get(key, []) if t > time.time() - _WINDOW]


def _fail(*keys: str) -> None:
    now = time.time()
    for k in keys:
        _failed[k] = _recent(k) + [now]
    if len(_failed) > 20000:  # internet-facing: keep the table bounded
        for k in [k for k, v in _failed.items() if not v or v[-1] < now - _WINDOW]:
            _failed.pop(k, None)


def _audit_login(username: str, ip: str, outcome: str, ok: bool) -> None:
    db.ex("INSERT INTO audit(ts,username,host,tool,command,decision,ok,duration_ms) VALUES(?,?,?,?,?,?,?,?)",
          (db.now(), username[:128], ip, "sign-in", f"password sign-in from {ip}", outcome, int(ok), 0))


@app.post("/api/login")
def login(body: LoginIn, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    name = body.username.strip()[:128]
    ipk, uk = f"ip:{ip}", f"user:{name.lower()}"
    if len(_recent(ipk)) >= _IP_LIMIT or len(_recent(uk)) >= _USER_LIMIT:
        _audit_login(name, ip, "throttled", False)
        raise HTTPException(429, "Too many failed sign-ins. Try again in 15 minutes.")
    u = db.one("SELECT * FROM users WHERE lower(username)=lower(?)", (name,))
    # Hash even for unknown names so response time doesn't reveal which accounts exist.
    ok = verify_password(body.password[:1024], u["pw_hash"] if u else _DUMMY_HASH)
    if not u or not ok:
        _fail(ipk, uk)
        _audit_login(name, ip, "wrong password", False)
        raise HTTPException(401, "Wrong username or password")
    if u["disabled"]:
        _audit_login(name, ip, "account disabled", False)
        raise HTTPException(403, "This account is disabled. Ask an admin.")
    if sso.password_login() == "admins" and u["role"] != "admin":
        _audit_login(name, ip, "password sign-in not allowed", False)
        raise HTTPException(403, "Sign in with Microsoft.")
    secret = decrypt(u.get("totp_secret_enc"))
    if secret:
        if not body.totp:
            raise HTTPException(401, "mfa_required")
        if not verify_totp(secret, body.totp, u["id"]):
            _fail(ipk, uk)
            _audit_login(name, ip, "wrong 2FA code", False)
            raise HTTPException(401, "Wrong authentication code")
    _failed.pop(ipk, None)
    _failed.pop(uk, None)
    _audit_login(u["username"], ip, "signed in", True)
    db.ex("UPDATE users SET last_login=? WHERE id=?", (db.now(), u["id"]))
    response.set_cookie(COOKIE, create_session(u["id"]), httponly=True, samesite="strict",
                        secure=settings.cookie_secure, max_age=settings.session_hours * 3600)
    return {"username": u["username"], "mfa_setup_required": settings.require_mfa and not secret}


# ---- Microsoft Entra ID single sign-on
@app.get("/api/auth/config")
def auth_config():
    return {"entra": sso.enabled(), "password_login": sso.password_login()}


def _sso_page(target: str) -> HTMLResponse:
    # The session cookie is SameSite=Strict, so browsers withhold it on the redirect chain that started at
    # login.microsoftonline.com. A same-origin refresh makes the next request a first-party one.
    from html import escape
    return HTMLResponse(f'<!doctype html><meta http-equiv="refresh" content="0;url={escape(target)}">'
                        f'<title>Signing in</title><p>Signing in… <a href="{escape(target)}">continue</a></p>')


def _sso_message(e: Exception) -> str:
    """What the sign-in page may show: an SsoError's message is written for users; anything else (a network
    error) could carry internal details, so it gets a fixed text and goes to the server log."""
    if isinstance(e, sso.SsoError) and str(e):
        return str(e)
    log.warning("Microsoft sign-in failed: %s: %s", type(e).__name__, e)
    return "Microsoft sign-in is unreachable right now. Try again, or ask an admin to check the server log."


def _audit_sso(username: str, request: Request, outcome: str, ok: bool) -> None:
    ip = request.client.host if request.client else "?"
    db.ex("INSERT INTO audit(ts,username,host,tool,command,decision,ok,duration_ms) VALUES(?,?,?,?,?,?,?,?)",
          (db.now(), username, ip, "sign-in", f"Microsoft sign-in from {ip}", outcome, int(ok), 0))


@app.get("/api/auth/entra/start")
async def entra_start(request: Request):
    if not sso.enabled():
        raise HTTPException(404)
    try:
        url, binding = await sso.start(mcp_oauth.public_url())
    except (sso.SsoError, httpx.HTTPError) as e:
        return _sso_page("/?sso_error=" + quote(_sso_message(e)))
    resp = RedirectResponse(url, status_code=302)
    # Lax (not Strict) so it comes back on the top-level redirect from Entra; only valid for this path.
    resp.set_cookie(sso.FLOW_COOKIE, binding, max_age=600, httponly=True, samesite="lax",
                    secure=settings.cookie_secure, path="/api/auth/entra")
    return resp


@app.get(sso.CALLBACK_PATH)
async def entra_callback(request: Request, code: str = "", state: str = "", error: str = "",
                         error_description: str = ""):
    if not sso.enabled():
        raise HTTPException(404)
    try:
        if error:
            raise sso.SsoError("Entra: " + (error_description.splitlines()[0][:200] if error_description else error))
        u = await sso.finish(mcp_oauth.public_url(), code, state, request.cookies.get(sso.FLOW_COOKIE))
    except (sso.SsoError, httpx.HTTPError) as e:
        _audit_sso("?", request, f"refused: {str(e)[:150]}", False)
        resp = _sso_page("/?sso_error=" + quote(_sso_message(e)))
    else:
        db.ex("UPDATE users SET last_login=? WHERE id=?", (db.now(), u["id"]))
        _audit_sso(u["username"], request, "signed in", True)
        resp = _sso_page("/")
        resp.set_cookie(COOKIE, create_session(u["id"], "entra"), httponly=True, samesite="strict",
                        secure=settings.cookie_secure, max_age=settings.session_hours * 3600)
    resp.delete_cookie(sso.FLOW_COOKIE, path="/api/auth/entra")
    return resp


# ---- two-factor setup
_mfa_pending: dict[int, str] = {}


@app.post("/api/mfa/setup")
def mfa_setup(user=User):
    import io
    import qrcode
    import qrcode.image.svg
    secret = new_totp_secret()
    _mfa_pending[user["id"]] = secret
    uri = totp_uri(secret, user["username"])
    buf = io.BytesIO()
    qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=8).save(buf)
    return {"secret": secret, "uri": uri, "qr_svg": buf.getvalue().decode()}


class MfaIn(BaseModel):
    code: str
    password: str | None = None


@app.post("/api/mfa/enable")
def mfa_enable(body: MfaIn, user=User):
    secret = _mfa_pending.get(user["id"])
    if not secret or not verify_totp(secret, body.code):
        raise HTTPException(400, "That code doesn't match. Check the time on your phone and try again.")
    db.ex("UPDATE users SET totp_secret_enc=? WHERE id=?", (encrypt(secret), user["id"]))
    _mfa_pending.pop(user["id"], None)
    return {"ok": True}


@app.post("/api/mfa/disable")
def mfa_disable(body: MfaIn, user=User):
    u = db.one("SELECT * FROM users WHERE id=?", (user["id"],))
    secret = decrypt(u.get("totp_secret_enc"))
    if not secret or not verify_password(body.password or "", u["pw_hash"]) or not verify_totp(secret, body.code):
        raise HTTPException(400, "Password or code is wrong")
    if settings.require_mfa:
        raise HTTPException(400, "Two-factor sign-in is required on this server (REQUIRE_MFA)")
    db.ex("UPDATE users SET totp_secret_enc=NULL WHERE id=?", (user["id"],))
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    delete_session(request.cookies.get(COOKIE))
    # Same attributes as when it was set: browsers ignore a __Host- cookie deletion without Secure.
    response.delete_cookie(COOKIE, httponly=True, samesite="strict", secure=settings.cookie_secure)
    return {"ok": True}


@app.get("/api/me")
def me(request: Request, user=User):
    # Remember how browsers reach us (behind the reverse proxy this is the public https URL); used for OAuth
    # redirect URIs and the connect command when PUBLIC_URL isn't set. It comes from the Host header, which a
    # client can choose, so only an admin's browser may set it: otherwise anyone signed in could point every
    # connect command (irm ... | iex) at a server of their own.
    detected = str(request.base_url).rstrip("/")
    if not settings.public_url and has_role(user, "admin") and detected != db.get_setting("detected_public_url"):
        db.set_setting("detected_public_url", detected)
    u = db.one("SELECT totp_secret_enc FROM users WHERE id=?", (user["id"],))
    return {"username": user["username"], "display_name": user["display_name"] or user["username"],
            "sso": user["method"] == "entra",
            "role": user["role"], "must_change_password": bool(user["must_change_password"]),
            "workflows_enabled": settings.workflows_enabled,
            "provider_mode": providers.policy()["mode"], "provider_allowed": providers.policy()["allowed"],
            "has_provider": bool(providers.usable_connections(user["id"])),
            "enable_web_search": bool(cfg("enable_web_search")),
            "mfa_enabled": bool(u and u["totp_secret_enc"]), "require_mfa": settings.require_mfa,
            "public_url": mcp_oauth.public_url(), "public_url_from_env": bool(settings.public_url),
            "version": __version__}


class PasswordIn(BaseModel):
    current: str
    new: str


@app.post("/api/password")
def change_password(body: PasswordIn, request: Request, user=User):
    u = db.one("SELECT * FROM users WHERE id=?", (user["id"],))
    if not verify_password(body.current, u["pw_hash"]):
        raise HTTPException(400, "Current password is wrong")
    if len(body.new) > 1024:
        raise HTTPException(400, "Use at most 1024 characters")
    if len(body.new) < 12:
        raise HTTPException(400, "Use at least 12 characters")
    if body.new == body.current:
        raise HTTPException(400, "Choose a password different from the current one")
    db.ex("UPDATE users SET pw_hash=?, must_change_password=0 WHERE id=?", (hash_password(body.new), user["id"]))
    delete_user_sessions(user["id"], keep=request.cookies.get(COOKIE))  # sign out everywhere else
    return {"ok": True}


# ----------------------------------------------------------------------- users ----
_USERNAME_OK = __import__("re").compile(r"^[A-Za-z0-9._@-]{2,64}$")


def _user_out(u: dict) -> dict:
    return {"id": u["id"], "username": u["username"], "display_name": u["display_name"] or "", "role": u["role"],
            "entra_linked": bool(u["entra_oid"]),
            "disabled": bool(u["disabled"]), "mfa": bool(u["totp_secret_enc"]),
            "must_change_password": bool(u["must_change_password"]), "last_login": u["last_login"],
            "created_at": u["created_at"], "created_by": u["created_by"]}


def _audit_user_admin(actor: dict, action: str) -> None:
    db.ex("INSERT INTO audit(ts,username,tool,command,decision,ok,duration_ms) VALUES(?,?,?,?,?,?,?)",
          (db.now(), actor["username"], "users", action, "admin", 1, 0))


def _active_admins(excluding: int | None = None) -> int:
    return db.one("SELECT count(*) AS n FROM users WHERE role='admin' AND disabled=0 AND id<>?",
                  (excluding or -1,))["n"]


async def _end_activity(uid: int, reason: str) -> None:
    """Someone lost the right to run things: stop their agent turns and close their server sessions, which
    would otherwise carry on (a turn in Auto mode keeps running commands)."""
    for row in db.q("SELECT id FROM conversations WHERE owner_id=?", (uid,)):
        r = runners.runners.get(row["id"])
        if r and r.running:
            await r.stop()
    for hid, s in list(remote.sessions.items()):
        if s.host.get("owner_id") == uid:
            await remote.disconnect(hid, reason)
    for w in remote.waiting(uid):
        remote.forget(w["host_id"])


class UserIn(BaseModel):
    username: str
    display_name: str = ""
    role: str = "operator"


class UserPatch(BaseModel):
    display_name: str | None = None
    role: str | None = None
    disabled: bool | None = None


@app.get("/api/users")
def list_users(user=Admin):
    return [_user_out(u) for u in db.q("SELECT * FROM users ORDER BY lower(username)")]


@app.post("/api/users")
def create_user(body: UserIn, user=Admin):
    name = body.username.strip()
    if not _USERNAME_OK.match(name):
        raise HTTPException(400, "Usernames are 2-64 characters: letters, digits, . _ @ -")
    if body.role not in ROLES:
        raise HTTPException(400, "Role must be viewer, operator or admin")
    if db.one("SELECT id FROM users WHERE lower(username)=lower(?)", (name,)):
        raise HTTPException(400, "That username is taken")
    pw = temp_password()
    uid = db.ex("INSERT INTO users(username,pw_hash,role,display_name,must_change_password,created_at,created_by) "
                "VALUES(?,?,?,?,1,?,?)", (name, hash_password(pw), body.role, body.display_name.strip()[:80] or None,
                                         db.now(), user["username"]))
    _audit_user_admin(user, f"created {name} ({body.role})")
    return {**_user_out(db.one("SELECT * FROM users WHERE id=?", (uid,))), "temporary_password": pw}


@app.put("/api/users/{uid}")
async def update_user(uid: int, body: UserPatch, user=Admin):
    u = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        raise HTTPException(404)
    changes = []
    if body.role is not None and body.role != u["role"]:
        if body.role not in ROLES:
            raise HTTPException(400, "Role must be viewer, operator or admin")
        if u["role"] == "admin" and _active_admins(excluding=uid) == 0:
            raise HTTPException(400, "There must be at least one active admin")
        db.ex("UPDATE users SET role=? WHERE id=?", (body.role, uid))
        if body.role == "viewer":
            await _end_activity(uid, f"role changed to viewer by {user['username']}")
        changes.append(f"role {u['role']} -> {body.role}")
    if body.disabled is not None and body.disabled != bool(u["disabled"]):
        if uid == user["id"]:
            raise HTTPException(400, "You can't disable your own account")
        if body.disabled and u["role"] == "admin" and _active_admins(excluding=uid) == 0:
            raise HTTPException(400, "There must be at least one active admin")
        db.ex("UPDATE users SET disabled=? WHERE id=?", (int(body.disabled), uid))
        if body.disabled:
            delete_user_sessions(uid)
            await _end_activity(uid, f"account disabled by {user['username']}")
        changes.append("disabled" if body.disabled else "enabled")
    if body.display_name is not None:
        db.ex("UPDATE users SET display_name=? WHERE id=?", (body.display_name.strip()[:80] or None, uid))
    if changes:
        _audit_user_admin(user, f"{u['username']}: " + ", ".join(changes))
    return _user_out(db.one("SELECT * FROM users WHERE id=?", (uid,)))


@app.post("/api/users/{uid}/reset-password")
def reset_user_password(uid: int, user=Admin):
    u = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        raise HTTPException(404)
    pw = temp_password()
    db.ex("UPDATE users SET pw_hash=?, must_change_password=1 WHERE id=?", (hash_password(pw), uid))
    delete_user_sessions(uid)
    _audit_user_admin(user, f"{u['username']}: password reset")
    return {"temporary_password": pw}


@app.post("/api/users/{uid}/reset-mfa")
def reset_user_mfa(uid: int, user=Admin):
    u = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        raise HTTPException(404)
    db.ex("UPDATE users SET totp_secret_enc=NULL WHERE id=?", (uid,))
    delete_user_sessions(uid)
    _audit_user_admin(user, f"{u['username']}: two-factor reset")
    return {"ok": True}


@app.delete("/api/users/{uid}")
async def delete_user(uid: int, user=Admin):
    u = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        raise HTTPException(404)
    if uid == user["id"]:
        raise HTTPException(400, "You can't delete your own account")
    if u["role"] == "admin" and _active_admins(excluding=uid) == 0:
        raise HTTPException(400, "There must be at least one active admin")
    delete_user_sessions(uid)
    await _end_activity(uid, f"account deleted by {user['username']}")
    db.ex("DELETE FROM attachments WHERE owner_id=? AND conversation_id IS NULL", (uid,))  # never-sent uploads
    db.ex("DELETE FROM users WHERE id=?", (uid,))
    _audit_user_admin(user, f"deleted {u['username']}")
    return {"ok": True}

# ---------------------------------------------------------------------- models ----
@app.get("/api/models")
async def models(refresh: bool = False, user=User):
    """Models from every connection this person may use, grouped by connection."""
    out = []
    for c in providers.usable_connections(user["id"]):
        entry = {**providers.conn_out(c), "models": [], "error": ""}
        try:
            entry["models"] = await providers.list_models(c, refresh)
        except Exception as e:
            # Provider errors can name internal hosts (a shared local model server), so the details go only to
            # whoever manages the connection: its owner, or an admin for a shared one. They also see it via Test.
            log.warning("Listing models for connection %s failed: %s: %s", c["id"], type(e).__name__, e)
            entry["error"] = ("Not answering. Use Test on this connection for the details."
                              if c["owner_id"] == user["id"] or has_role(user, "admin")
                              else "This connection isn't answering. Ask an admin to check it.")
        out.append(entry)
    pair = routing.config(cfg)
    usable = {c["id"] for c in providers.usable_connections(user["id"])}
    auto = ({"id": routing.AUTO, "fast": pair["fast"]["model"], "strong": pair["strong"]["model"]}
            if pair and all(v["connection_id"] in usable for v in pair.values()) else None)
    return {"connections": out, "default": cfg("default_model"), "default_connection_id": cfg("default_connection_id"), "mode": providers.policy()["mode"], "auto": auto}


# -------------------------------------------------------------------- settings ----
SETTING_KEYS = list(DEFAULTS)


@app.get("/api/settings")
def get_settings(user=Admin):
    return {k: cfg(k) for k in SETTING_KEYS}


def _check_setting(k: str, v: Any) -> Any:
    if k == "auto_models" and v is not None:
        shared = {c["id"] for c in db.q("SELECT id FROM provider_connections WHERE owner_id IS NULL")}
        if not isinstance(v, dict):
            raise HTTPException(400, "auto_models must be an object")
        for tier in ("fast", "strong"):
            spec = v.get(tier)
            if not (isinstance(spec, dict) and isinstance(spec.get("model"), str) and spec["model"].strip()
                    and spec.get("connection_id") in shared):
                raise HTTPException(400, f"Pick the {tier} model from a shared connection")
        return {t: {"connection_id": v[t]["connection_id"], "model": v[t]["model"].strip()[:200]} for t in ("fast", "strong")}
    if k == "default_connection_id" and v is not None:
        if not db.one("SELECT id FROM provider_connections WHERE id=? AND owner_id IS NULL", (v,)):
            raise HTTPException(400, "The default model must come from a shared connection")
        return v
    if k in ("update_check", "allow_persistent_sessions", "backup_enabled", "backup_key_saved"):
        if not isinstance(v, bool):
            raise HTTPException(400, f"{k} must be true or false")
        return v
    ranges = {"compact_tokens": (20_000, 2_000_000), "output_chars": (4_000, 60_000),
              "session_idle_minutes": (MIN_IDLE, 10_080), "session_max_hours": (1, 168),
              "backup_minute": (0, 1439), "backup_keep_days": (1, 365)}
    if k in ranges:
        low, high = ranges[k]
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
            raise HTTPException(400, f"{k} must be a whole number between {low:,} and {high:,}")
        return v
    if k == "compact_at":
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise HTTPException(400, "compact_at must be a number")
        if not 0.3 <= f <= 0.95:
            raise HTTPException(400, "compact_at must be between 0.3 and 0.95")
        return f
    return v


@app.put("/api/settings")
def put_settings(body: dict[str, Any], user=Admin):
    changed = [k for k in body if k in SETTING_KEYS]
    body = {k: _check_setting(k, body[k]) for k in changed}
    for k in changed:
        db.set_setting(k, body[k])
    if changed:
        _audit_admin(user, "changed settings: " + ", ".join(changed))
    return get_settings(user)


class SearchIn(BaseModel):
    engine: str
    searxng_url: str = ""
    brave_key: str | None = None  # None keeps the saved one


@app.get("/api/admin/search")
def get_search(user=Admin):
    return {**web.config(), "engines": web.ENGINES}


@app.put("/api/admin/search")
def put_search(body: SearchIn, user=Admin):
    """The engine behind the agent's web searches. The address may be internal: only admins set it."""
    url, saved = body.searxng_url.strip().rstrip("/"), db.get_setting("search") or {}
    key = encrypt(body.brave_key.strip()) if (body.brave_key or "").strip() else saved.get("brave_key_enc")
    if body.engine not in web.ENGINES:
        raise HTTPException(400, "Unknown search engine")
    if url and not re.fullmatch(r"https?://[^\s/?#@]+(/[^\s?#]*)?", url):
        raise HTTPException(400, "The SearXNG address must look like http://host:8080")
    if body.engine == "searxng" and not (url or settings.searxng_url):
        raise HTTPException(400, "Enter the address of your SearXNG server")
    if body.engine == "brave" and not key:
        raise HTTPException(400, "Enter a Brave Search API key")
    db.set_setting("search", {"engine": body.engine, "searxng_url": url[:300], "brave_key_enc": key})
    _audit_admin(user, f"web search: {web.ENGINES[body.engine]}")
    return get_search(user)


@app.post("/api/admin/search/test")
async def test_search(user=Admin):
    if not web.engine():
        raise HTTPException(400, "The model provider searches by itself; there is nothing to test here.")
    try:
        found = await web.search("Windows Server release health")
    except web.WebError as e:
        raise HTTPException(502, str(e))
    if not found:
        raise HTTPException(502, "The search engine answered, but found nothing. Its own sources may be blocked or switched off.")
    return {"results": len(found), "first": found[0]["title"]}


def _audit_admin(actor: dict, action: str) -> None:
    db.ex("INSERT INTO audit(ts,username,host,tool,command,decision,ok,duration_ms) VALUES(?,?,?,?,?,?,?,?)",
          (db.now(), actor["username"], None, "admin", action, "changed", 1, 0))


# ------------------------------------------------------------- model providers ----
class ProviderPolicyIn(BaseModel):
    mode: str
    allowed: list[str]


@app.get("/api/admin/providers")
def provider_policy(user=Admin):
    return {**providers.policy(),
            "kinds": [{"kind": k, "label": v["label"], "personal_only": bool(v.get("personal_only")),
                       "shared_only": bool(v.get("shared_only")), "web_search": bool(v.get("web_search"))}
                      for k, v in providers.KINDS.items()]}


@app.put("/api/admin/providers")
def set_provider_policy(body: ProviderPolicyIn, user=Admin):
    if body.mode not in ("shared", "personal"):
        raise HTTPException(400, "mode must be shared or personal")
    allowed = [k for k in body.allowed if k in providers.KINDS]
    if body.mode == "personal" and not allowed:
        raise HTTPException(400, "Allow at least one provider")
    db.set_setting("provider_mode", body.mode)
    db.set_setting("provider_allowed", allowed)
    _audit_admin(user, f"model providers: {body.mode}, allowed {', '.join(allowed)}")
    return provider_policy(user)


class ConnectionIn(BaseModel):
    scope: str = "personal"  # shared | personal
    kind: str = "hatz"
    label: str = ""
    api_key: str = ""   # write-only; blank keeps the stored key (for Bedrock: a Bedrock API key)
    base_url: str = ""  # shared connections only (admins), e.g. a Hatz region or an OpenAI-compatible proxy
    # Local / custom and AWS Bedrock
    models: list[str] = []      # model names typed in, for servers that can't list theirs
    context_window: int = 0     # tokens; 0 = the default for the kind
    region: str = ""            # Bedrock
    aws_access_key_id: str = ""  # Bedrock, write-only; blank keeps the stored keys
    aws_secret_access_key: str = ""
    aws_session_token: str = ""


def _connection_for(cid: int, user: dict) -> dict:
    c = db.one("SELECT * FROM provider_connections WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404)
    if c["owner_id"] is None and not has_role(user, "admin"):
        raise HTTPException(403, "Only an admin can change shared connections")
    if c["owner_id"] is not None and c["owner_id"] != user["id"]:
        raise HTTPException(404)
    return c


def _check_base_url(url: str, kind: str = "") -> str:
    url = url.strip().rstrip("/")
    if kind == "custom":  # a model server on your network: plain http is normal there (admins only)
        if not url.startswith(("http://", "https://")):
            raise HTTPException(400, "Enter the server's address, e.g. http://ollama.lan:11434/v1")
        return url
    if url and not url.startswith("https://") and not settings.allow_insecure_agent:
        raise HTTPException(400, "The base URL must be https://")
    return url


_REGION = re.compile(r"^[a-z]{2}(-gov)?-[a-z]+-\d$")


def _provider_fields(body: ConnectionIn, kind: str, old: dict | None) -> tuple[str | None, str]:
    """(secret_enc, meta) for a new or changed connection. Blank secret fields keep what is stored."""
    meta = providers.meta_of(old) if old else {}
    secret = old["secret_enc"] if old else None
    spec = providers.KINDS[kind]
    if kind in ("custom", "bedrock"):
        meta["models"] = [m.strip() for m in body.models if m.strip()][:200]
        meta["context"] = max(0, min(int(body.context_window or 0), 10_000_000))
    if kind == "bedrock":
        region = body.region.strip() or meta.get("region", "")
        if not _REGION.match(region):
            raise HTTPException(400, "Enter the AWS region, e.g. us-east-1")
        meta["region"] = region
        if body.api_key.strip():
            secret = encrypt(json.dumps({"auth": "api_key", "api_key": body.api_key.strip()}))
        elif body.aws_access_key_id.strip() or body.aws_secret_access_key.strip():
            if not (body.aws_access_key_id.strip() and body.aws_secret_access_key.strip()):
                raise HTTPException(400, "Enter both the access key ID and the secret access key")
            secret = encrypt(json.dumps({"auth": "keys", "access_key_id": body.aws_access_key_id.strip(),
                                         "secret_access_key": body.aws_secret_access_key.strip(),
                                         "session_token": body.aws_session_token.strip()}))
        if not secret:
            raise HTTPException(400, "Enter a Bedrock API key, or an access key ID and secret access key")
    elif body.api_key.strip() and spec["key"]:
        secret = encrypt(body.api_key.strip())
    elif spec["key"] is True and not secret:
        raise HTTPException(400, "Enter the API key")
    return secret, json.dumps(meta)


@app.get("/api/providers/connections")
def list_connections(scope: str = "personal", user=User):
    if scope == "shared":
        if not has_role(user, "admin"):
            raise HTTPException(403)
        rows = db.q("SELECT * FROM provider_connections WHERE owner_id IS NULL ORDER BY id")
    else:
        rows = db.q("SELECT * FROM provider_connections WHERE owner_id=? ORDER BY id", (user["id"],))
    return [providers.conn_out(r) for r in rows]


@app.post("/api/providers/connections")
def add_connection(body: ConnectionIn, user=Operator):
    kind = providers.KINDS.get(body.kind)
    if not kind:
        raise HTTPException(400, "Unknown provider")
    pol = providers.policy()
    if body.scope == "shared":
        if not has_role(user, "admin"):
            raise HTTPException(403)
        if kind.get("personal_only"):
            raise HTTPException(400, f"{kind['label']} belongs to one person; it can only be a personal connection.")
        owner, base = None, _check_base_url(body.base_url, body.kind)
    else:
        if kind.get("shared_only"):
            raise HTTPException(400, f"Only an admin can add {kind['label']} connections.")
        if pol["mode"] != "personal":
            raise HTTPException(400, "This server uses shared model connections set by an admin.")
        if body.kind not in pol["allowed"]:
            raise HTTPException(400, f"{kind['label']} isn't allowed on this server.")
        owner, base = user["id"], ""
    secret, meta = _provider_fields(body, body.kind, None)
    cid = db.ex("INSERT INTO provider_connections(owner_id,kind,label,secret_enc,base_url,meta,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)", (owner, body.kind, body.label.strip()[:60] or kind["label"],
                                            secret, base or None, meta, db.now(), db.now()))
    if owner is None:
        _audit_admin(user, f"added shared connection {kind['label']}")
    return providers.conn_out(db.one("SELECT * FROM provider_connections WHERE id=?", (cid,)))


@app.put("/api/providers/connections/{cid}")
def update_connection(cid: int, body: ConnectionIn, user=Operator):
    c = _connection_for(cid, user)
    base = _check_base_url(body.base_url, c["kind"]) if c["owner_id"] is None else c["base_url"]
    if c["kind"] == "chatgpt":
        secret, meta = c["secret_enc"], c["meta"]
    else:
        secret, meta = _provider_fields(body, c["kind"], c)
    db.ex("UPDATE provider_connections SET label=?, secret_enc=?, base_url=?, meta=?, updated_at=? WHERE id=?",
          (body.label.strip()[:60] or c["label"], secret, base or None, meta, db.now(), cid))
    providers.forget(cid)
    if c["owner_id"] is None:
        _audit_admin(user, f"changed shared connection {c['label']}")
    return providers.conn_out(db.one("SELECT * FROM provider_connections WHERE id=?", (cid,)))


@app.delete("/api/providers/connections/{cid}")
def delete_connection(cid: int, user=User):
    c = _connection_for(cid, user)
    db.ex("DELETE FROM provider_connections WHERE id=?", (cid,))
    db.ex("UPDATE conversations SET connection_id=NULL WHERE connection_id=?", (cid,))
    providers.forget(cid)
    if c["owner_id"] is None:
        _audit_admin(user, f"removed shared connection {c['label']}")
    return {"ok": True}


@app.post("/api/providers/connections/{cid}/test")
async def test_connection(cid: int, user=Operator):
    c = _connection_for(cid, user)
    try:
        ms = await providers.list_models(c, refresh=True)
    except Exception as e:
        raise HTTPException(400, f"{type(e).__name__}: {str(e)[:300]}")
    return {"ok": True, "models": len(ms)}


class PastedUrl(BaseModel):
    url: str


@app.post("/api/providers/connections/{cid}/chatgpt/start")
def chatgpt_start(cid: int, user=Operator):
    c = _connection_for(cid, user)
    if c["kind"] != "chatgpt":
        raise HTTPException(400)
    return {"url": providers.chatgpt_start(cid), "redirect_uri": providers.CHATGPT_REDIRECT}


@app.post("/api/providers/connections/{cid}/chatgpt/finish")
async def chatgpt_finish(cid: int, body: PastedUrl, user=Operator):
    c = _connection_for(cid, user)
    if c["kind"] != "chatgpt":
        raise HTTPException(400)
    try:
        meta = await providers.chatgpt_finish(cid, body.url)
    except (providers.ProviderError, httpx.HTTPError) as e:
        raise HTTPException(400, str(e))
    providers.forget(cid)
    return {"ok": True, "account": meta.get("email", "")}


# ------------------------------------------------------------------ sign-in admin ----
@app.get("/api/admin/sso")
def get_sso(user=Admin):
    c = sso.config()
    return {"enabled": c["enabled"], "tenant_id": c["tenant_id"], "client_id": c["client_id"],
            "has_client_secret": bool(c["client_secret"]), "password_login": c["password_login"],
            "source": c["source"], "redirect_uri": sso.redirect_uri(mcp_oauth.public_url()),
            "require_mfa": settings.require_mfa}


@app.put("/api/admin/sso")
def put_sso(body: dict[str, Any], user=Admin):
    try:
        sso.save_config(body)
    except sso.SsoError as e:
        raise HTTPException(400, str(e))
    _audit_admin(user, "changed Microsoft sign-in settings")
    return get_sso(user)


# ----------------------------------------------------------------------- hosts ----
# Servers are remembered after they connect once (name, OS, notes for the agent) but hold no
# credentials and stay connected only while their PowerShell window is open.
class HostIn(BaseModel):
    name: str
    tags: str = ""
    notes: str = ""
    default_mode: str | None = None


def _host_out(h: dict) -> dict:
    keep = ("id", "name", "address", "tags", "notes", "default_mode", "last_seen", "created_at")
    out = {k: h.get(k) for k in keep}
    out["last_info"] = json.loads(h["last_info"]) if h.get("last_info") else None
    out["connected"] = h["id"] in remote.sessions and not remote.sessions[h["id"]].closed.is_set()
    return out


@app.get("/api/hosts")
def list_hosts(user=User):
    return [_host_out(h) for h in db.q("SELECT * FROM hosts WHERE owner_id IS ? ORDER BY name", (user["id"],))]


def _own_host(hid: int, user: dict) -> dict:
    h = db.one("SELECT * FROM hosts WHERE id=?", (hid,))
    if not h or h["owner_id"] != user["id"]:
        raise HTTPException(404)
    return h


@app.put("/api/hosts/{hid}")
def update_host(hid: int, body: HostIn, user=Operator):
    if body.default_mode and body.default_mode not in MODES:
        raise HTTPException(400, "bad default_mode")
    _own_host(hid, user)
    try:
        db.ex("UPDATE hosts SET name=?,tags=?,notes=?,default_mode=? WHERE id=?",
              (body.name.strip(), body.tags, body.notes, body.default_mode, hid))
    except Exception:
        raise HTTPException(400, "That name is already used")
    return _host_out(db.one("SELECT * FROM hosts WHERE id=?", (hid,)))


@app.post("/api/hosts/{hid}/disconnect")
async def disconnect_host(hid: int, user=Operator):
    h = db.one("SELECT * FROM hosts WHERE id=?", (hid,))
    if not h or (h["owner_id"] != user["id"] and not has_role(user, "admin")):
        raise HTTPException(404)
    waiting = hid not in remote.sessions and remote.returning(hid)
    await remote.disconnect(hid, f"ended by {user['username']}")
    if h["owner_id"] != user["id"]:
        _audit_admin(user, f"ended the session on {h['name']}")
    elif waiting:  # an open session logs its own end
        _audit_session(user["username"], h["name"], "session ended", "disconnect", "ended while it was reconnecting")
    return {"ok": True}


class LimitIn(BaseModel):
    idle_minutes: int  # 0: stay open until someone ends it


def _check_idle(minutes: int) -> int:
    try:
        return check_idle(minutes)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.put("/api/hosts/{hid}/session-limit")
async def set_session_limit(hid: int, body: LimitIn, user=Operator):
    h = _own_host(hid, user)
    minutes = _check_idle(body.idle_minutes)
    try:
        await remote.set_idle(hid, minutes)
    except Exception:  # not open, or its connection broke just now
        raise HTTPException(409, "This server has no open session right now")
    _audit_session(user["username"], h["name"],
                   f"session timeout: {f'{minutes} minutes' if minutes else 'none, stays open until ended'}", "connect")
    return {"ok": True}


def _audit_session(username: str, host: str, what: str, decision: str, detail: str = "", ms: int = 0) -> None:
    db.ex("INSERT INTO audit(ts,username,host,tool,command,risk,decision,ok,duration_ms,output) VALUES(?,?,?,?,?,?,?,?,?,?)",
          (db.now(), username, host, "session", what, None, decision, 1, ms, detail))


@app.get("/api/sessions")
def sessions(user=User):
    return [s for s in remote.status() if s["owner_id"] == user["id"]]


@app.get("/api/sessions/waiting")
def waiting_sessions(user=User):
    """Persistent sessions that lost their connection and reconnect by themselves."""
    return remote.waiting(user["id"])


@app.get("/api/session-limits")
def session_limits(user=User):
    return limits()


@app.get("/api/admin/sessions")
def all_sessions(user=Admin):
    names = {u["id"]: u["username"] for u in db.q("SELECT id, username FROM users")}
    return [{**s, "owner": names.get(s["owner_id"], s["started_by"])}
            for s in [*remote.status(), *({**w, "waiting": True} for w in remote.waiting())]]


# ----------------------------------------------------------- connect-back sessions ----
class JoinIn(BaseModel):
    label: str = ""
    idle_minutes: int | None = None  # None: the default; 0: stay open until someone ends it


@app.post("/api/join-codes")
def new_join_code(body: JoinIn, user=Operator):
    base = mcp_oauth.public_url()
    if not base.startswith("https://") and not settings.allow_insecure_agent:
        raise HTTPException(400, "Set PUBLIC_URL to this server's https:// address (the port-forwarded name) first.")
    if not _SAFE_SERVER.match(base):
        raise HTTPException(400, "This server's public address has unexpected characters. Set PUBLIC_URL.")
    lim = limits()
    idle = lim["idle_minutes"] if body.idle_minutes is None else _check_idle(body.idle_minutes)
    code, exp = enrollment.new_code(user["username"], body.label[:80], user["id"], idle)
    url = f"{base}/c/{code}"
    return {"code": code, "expires_at": exp, "url": url, "command": connect_command(url),
            "idle_minutes": idle, "max_hours": lim["max_hours"]}


_CONNECT_TEMPLATE = (Path(__file__).parent / "connect.ps1").read_text(encoding="utf-8")
assert _CONNECT_TEMPLATE.startswith("# Tether")  # what connect_command looks for


def connect_command(url: str) -> str:
    """The one-liner people paste. It runs the download only if it is Tether's script, so a web filter's block or
    sign-in page isn't run as PowerShell. Older servers need TLS 1.2 switched on first."""
    return (f"[Net.ServicePointManager]::SecurityProtocol='Tls12'; irm '{url}' | "
            "% { if ($_ -like '# Tether*') { iex $_ } else { 'Not from Tether, so not run. Web filter?' } }")


_code_hits: dict[str, list[float]] = {}
# The address is pasted into a script that runs elevated, inside single quotes: allow only URL characters.
_SAFE_SERVER = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?(/[A-Za-z0-9._~\-/]*)?$")


@app.get("/c/{code}")
def connect_script(code: str, request: Request):
    """Public: hands out the connect script for a valid, unused join code (then the code is spent)."""
    ip = request.client.host if request.client else "?"
    now = time.time()
    hits = [t for t in _code_hits.get(ip, []) if t > now - 300]
    if len(hits) >= 20:
        return PlainTextResponse("Too many attempts.", 429)
    _code_hits[ip] = hits + [now]
    if len(_code_hits) > 20000:  # public endpoint: keep the table bounded (IPv6 offers endless addresses)
        for k in [k for k, v in _code_hits.items() if not v or v[-1] < now - 300]:
            _code_hits.pop(k, None)
        if len(_code_hits) > 20000:
            _code_hits.clear()
    if not _SAFE_SERVER.match(mcp_oauth.public_url()):
        return PlainTextResponse("Tether's public address isn't set correctly (PUBLIC_URL).", 503)
    if len(remote.sessions) >= settings.max_sessions:
        return PlainTextResponse("Tether has reached its session limit.", 503)
    token = enrollment.redeem_code(code) if 10 <= len(code) <= 64 else None
    if not token:
        return PlainTextResponse("This connect code is invalid, expired or already used. Create a new one in Tether.", 404)
    script = (_CONNECT_TEMPLATE.replace("__SERVER__", mcp_oauth.public_url())
              .replace("__TOKEN__", token)
              .replace("__RESUME_DAYS__", str(RESUME_DAYS))
              .replace("$__REQUIRE_ELEVATION__", "$true" if settings.require_elevation else "$false"))
    return PlainTextResponse(script, headers={"Cache-Control": "no-store"})


@app.websocket("/ws/agent")
async def ws_agent(ws: WebSocket):
    """Public: the connect script's outbound session. Authenticated by a single-use token."""
    await ws.accept()
    peer = ws.client.host if ws.client else "?"
    try:
        hello = json.loads(await asyncio.wait_for(ws.receive_text(), timeout=15))
        if not isinstance(hello, dict):
            raise ValueError("hello must be an object")
    except Exception:
        await ws.close(code=4400)
        return
    raw_info = hello.get("info") if isinstance(hello.get("info"), dict) else {}
    back = bool(hello.get("resume"))  # a persistent session returning after a lost connection
    grant = None
    if hello.get("type") == "hello":
        grant = remote.resume(str(hello["resume"]), raw_info) if back else enrollment.redeem_token(str(hello.get("token", "")))
    if not grant:
        await ws.send_text(json.dumps({"type": "bye", "reason": "this session was ended in Tether" if back
                                       else "invalid or expired token"}))
        await ws.close(code=4401)
        return
    if grant.idle_minutes == 0 and not limits()["persistent"]:
        grant.idle_minutes = None  # turned off since the command was made
    info = {str(k)[:64]: (str(v)[:300] if not isinstance(v, bool) else v) for k, v in list(raw_info.items())[:40]}
    info["ConnectedFrom"] = peer
    host = upsert_host(info, grant.owner_id)
    if grant.label and host["name"] != grant.label and not db.one(
            "SELECT id FROM hosts WHERE name=? AND owner_id IS ?", (grant.label, grant.owner_id)):
        db.ex("UPDATE hosts SET name=? WHERE id=?", (grant.label, host["id"]))
        host = db.one("SELECT * FROM hosts WHERE id=?", (host["id"],))
    session = AgentSession(host, ws, info, grant.created_by, peer, grant.idle_minutes, grant.started_at)
    key = await remote.register(session, resumed=back)
    _audit_session(grant.created_by, host["name"], "session reconnected" if back else "session started", "connect",
                   f"from {peer}; {info.get('User')}; elevated={info.get('Elevated')}"
                   + ("; stays open until ended" if session.persistent else ""))
    reason, ended = "window closed or connection lost", False
    try:
        welcome = {"type": "welcome", "name": host["name"], "host_id": host["id"],
                   "idle_timeout_minutes": session.idle_minutes, "max_hours": limits()["max_hours"]}
        await ws.send_text(json.dumps({**welcome, "resume": key} if key else welcome))
        while True:
            msg = json.loads(await ws.receive_text())
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "result":
                session.deliver(msg)
            elif msg.get("type") == "bye":
                reason, ended = str(msg.get("reason", "ended on the server"))[:200], True
                break
    except WebSocketDisconnect as e:
        ended = e.code == 1000  # the script closes properly on Ctrl+C; a lost connection has another code
    except (RuntimeError, json.JSONDecodeError, KeyError):  # KeyError: a binary frame
        pass
    finally:
        if not session.closed.is_set():  # else Tether closed it, and has dealt with the resume key
            if ended:
                remote.forget(host["id"])
            elif session.persistent:
                db.ex("UPDATE resume_keys SET last_seen=? WHERE host_id=?", (db.now(), host["id"]))
        session.closed.set()
        again = session.persistent and remote.returning(host["id"]) and remote.sessions.get(host["id"]) in (None, session)
        remote.unregister(session)
        db.ex("UPDATE hosts SET last_seen=? WHERE id=?", (db.now(), host["id"]))
        _audit_session(grant.created_by, host["name"], "session lost its connection" if again else "session ended", "disconnect",
                       "reconnects by itself" if again else reason, int((time.time() - session.connected_at) * 1000))


# ------------------------------------------------------------------------- MCP ----
class McpIn(BaseModel):
    name: str
    transport: str = "stdio"
    command: str | None = None
    args: list[str] = []
    env: dict[str, str] | None = None
    url: str | None = None
    headers: dict[str, str] | None = None
    enabled: bool = True
    auth_type: str = "none"  # none | headers | oauth
    oauth_client_id: str | None = None  # only for servers without dynamic client registration
    oauth_client_secret: str | None = None  # write-only; blank keeps the stored one
    oauth_scope: str | None = None


def _validate_mcp(body: McpIn, user: dict, shared: bool, sid: int | None = None) -> None:
    body.name = body.name.strip()
    if not __import__("re").match(r"^[A-Za-z0-9_-]{1,40}$", body.name):
        raise HTTPException(400, "Use letters, digits, - and _ for the name (it prefixes the tool names)")
    if not shared:
        # Personal servers: remote HTTP only. A stdio server would run a program inside Tether's container,
        # and a URL inside the network would let anyone reach internal services through Tether.
        if body.transport != "http":
            raise HTTPException(400, "Personal MCP servers must be remote (HTTP). Ask an admin for a local one.")
        if web.is_private(body.url or "") or not (body.url or "").startswith("https://"):
            raise HTTPException(400, "Personal MCP servers must be public https:// URLs.")
    owner = None if shared else user["id"]
    clash = db.q("SELECT id FROM mcp_servers WHERE lower(name)=lower(?) AND (owner_id IS NULL OR owner_id IS ? "
                 "OR ? IS NULL) AND id IS NOT ?", (body.name, owner, owner, sid))
    if clash:
        raise HTTPException(400, "That name is already used" + ("" if shared else " (by you or a shared server)"))
    if body.transport not in ("stdio", "http"):
        raise HTTPException(400, "transport must be stdio or http")
    if body.auth_type not in ("none", "headers", "oauth"):
        raise HTTPException(400, "auth_type must be none, headers or oauth")
    if body.auth_type == "oauth" and body.transport != "http":
        raise HTTPException(400, "OAuth applies to HTTP MCP servers only")
    if body.transport == "http" and not (body.url or "").startswith(("https://", "http://")):
        raise HTTPException(400, "Enter the server URL")


def _mcp_row(sid: int, user: dict) -> dict:
    """The server, if this person may manage it: shared ones need an admin, personal ones their owner."""
    r = db.one("SELECT * FROM mcp_servers WHERE id=?", (sid,))
    if not r or (r["owner_id"] is not None and r["owner_id"] != user["id"]):
        raise HTTPException(404)
    if r["owner_id"] is None and not has_role(user, "admin"):
        raise HTTPException(403, "Only an admin can change shared MCP servers")
    return r


@app.get("/api/mcp")
def list_mcp(scope: str = "shared", user=User):
    status = {s["id"]: s for s in mcp.status()}
    out = []
    if scope == "personal":
        rows = db.q("SELECT * FROM mcp_servers WHERE owner_id=? ORDER BY name", (user["id"],))
    else:
        rows = db.q("SELECT * FROM mcp_servers WHERE owner_id IS NULL ORDER BY name")
    admin = has_role(user, "admin")
    for r in rows:
        if r["owner_id"] is None and not admin:  # others see which shared tools exist, not how they're set up
            st = status.get(r["id"], {"status": "stopped", "tools": []})
            out.append({"id": r["id"], "name": r["name"], "transport": r["transport"], "shared": True,
                        "enabled": bool(r["enabled"]), "status": st["status"], "tools": st["tools"], "error": "",
                        "auth_type": r["auth_type"], "auth_url": ""})
            continue
        out.append({"id": r["id"], "name": r["name"], "transport": r["transport"], "command": r["command"],
                     "shared": r["owner_id"] is None,
                     "args": json.loads(r["args"] or "[]"), "url": r["url"], "enabled": bool(r["enabled"]),
                     "has_env": bool(r["env_enc"]), "has_headers": bool(r["headers_enc"]),
                     "auth_type": r["auth_type"], "oauth_scope": r["oauth_scope"],
                     "oauth_client_id": r["oauth_client_id"], "has_client_secret": bool(r["oauth_client_secret_enc"]),
                     "oauth": mcp_oauth.auth_summary(r) if r["auth_type"] == "oauth" else None,
                     **{k: v for k, v in status.get(r["id"], {"status": "stopped", "error": "", "tools": [], "auth_url": ""}).items()
                        if k in ("status", "error", "tools", "auth_url")}})
    return out


@app.get("/api/mcp/oauth/redirect-uri")
def mcp_redirect_uri(user=User):
    return {"redirect_uri": mcp_oauth.redirect_uri(), "public_url_from_env": bool(settings.public_url)}


@app.post("/api/mcp")
async def create_mcp(body: McpIn, scope: str = "shared", user=Operator):
    shared = scope != "personal"
    if shared and not has_role(user, "admin"):
        raise HTTPException(403, "Only an admin can add shared MCP servers")
    _validate_mcp(body, user, shared)
    sid = db.ex("INSERT INTO mcp_servers(name,transport,command,args,env_enc,url,headers_enc,enabled,created_at,"
                "auth_type,oauth_client_id,oauth_client_secret_enc,oauth_scope,owner_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (body.name, body.transport, body.command, json.dumps(body.args),
                 encrypt(json.dumps(body.env)) if body.env else None, body.url,
                 encrypt(json.dumps(body.headers)) if body.headers else None, int(body.enabled), db.now(),
                 body.auth_type, body.oauth_client_id or None, encrypt(body.oauth_client_secret),
                 body.oauth_scope or None, None if shared else user["id"]))
    if shared:
        _audit_admin(user, f"added shared MCP server {body.name}")
    if body.enabled:
        await mcp.start(sid)
    return {"id": sid}


@app.put("/api/mcp/{sid}")
async def update_mcp(sid: int, body: McpIn, user=Operator):
    r = _mcp_row(sid, user)
    _validate_mcp(body, user, r["owner_id"] is None, sid)
    secret = encrypt(body.oauth_client_secret) if body.oauth_client_secret else r["oauth_client_secret_enc"]
    if not body.oauth_client_id:
        secret = None
    db.ex("UPDATE mcp_servers SET name=?,transport=?,command=?,args=?,env_enc=?,url=?,headers_enc=?,enabled=?,"
          "auth_type=?,oauth_client_id=?,oauth_client_secret_enc=?,oauth_scope=? WHERE id=?",
          (body.name, body.transport, body.command, json.dumps(body.args),
           encrypt(json.dumps(body.env)) if body.env else r["env_enc"], body.url,
           encrypt(json.dumps(body.headers)) if body.headers else r["headers_enc"], int(body.enabled),
           body.auth_type, body.oauth_client_id or None, secret, body.oauth_scope or None, sid))
    # A different server, client or scope invalidates earlier tokens.
    if (r["url"], r["oauth_client_id"], r["oauth_scope"]) != (body.url, body.oauth_client_id or None, body.oauth_scope or None):
        mcp_oauth.reset(sid)
    if body.enabled:
        await mcp.start(sid)
    else:
        await mcp.stop(sid)
    return {"ok": True}


@app.post("/api/mcp/{sid}/restart")
async def restart_mcp(sid: int, user=Operator):
    _mcp_row(sid, user)
    st = await mcp.start(sid)
    return {"status": st.status, "error": st.error, "auth_url": st.auth_url}


@app.post("/api/mcp/{sid}/oauth/reset")
async def reset_mcp_oauth(sid: int, user=Operator):
    """Sign out: forget tokens and the registered client, then start a fresh sign-in."""
    _mcp_row(sid, user)
    await mcp.stop(sid)
    mcp_oauth.reset(sid)
    st = await mcp.start(sid)
    return {"status": st.status, "error": st.error, "auth_url": st.auth_url}


@app.get(mcp_oauth.CLIENT_METADATA_PATH)
def mcp_client_metadata():
    # Public: authorization servers fetch it to learn Tether's redirect URI. Contains no secrets.
    if not mcp_oauth.client_metadata_url():
        raise HTTPException(404)
    return JSONResponse(mcp_oauth.client_metadata_document(), headers={"Cache-Control": "public, max-age=3600"})


@app.get(mcp_oauth.CALLBACK_PATH)
async def mcp_oauth_callback(state: str = "", code: str | None = None, error: str | None = None,
                             error_description: str | None = None, iss: str | None = None):
    # No session check: the provider's redirect is a cross-site navigation, so the SameSite=Strict
    # cookie isn't sent. The single-use, unguessable `state` is what ties it to a waiting flow.
    sid, err = mcp_oauth.complete(state, code, error_description or error, iss)
    name = (db.one("SELECT name FROM mcp_servers WHERE id=?", (sid,)) or {}).get("name", "MCP server") if sid else "MCP server"
    from html import escape
    if err:
        body = f"<h2>Sign-in to {escape(name)} failed</h2><p>{escape(err)}</p>"
    else:
        for _ in range(40):  # wait briefly for the token exchange so the page can say it worked
            st = mcp.servers.get(sid)
            if st and st.status in ("ready", "error"):
                break
            await asyncio.sleep(0.25)
        st = mcp.servers.get(sid)
        if st and st.status == "error":
            body = f"<h2>Sign-in to {escape(name)} failed</h2><p>{escape(st.error)}</p>"
        else:
            body = f"<h2>Connected to {escape(name)}</h2><p>You can close this tab.</p><script>setTimeout(()=>window.close(),1500)</script>"
    return Response(f"<!doctype html><meta charset=utf-8><title>Tether</title><body style='font-family:system-ui;"
                    f"background:#0b0e15;color:#e5e7eb;display:grid;place-items:center;height:90vh;text-align:center'>"
                    f"<div>{body}</div>", media_type="text/html")


@app.delete("/api/mcp/{sid}")
async def delete_mcp(sid: int, user=Operator):
    r = _mcp_row(sid, user)
    if r["owner_id"] is None:
        _audit_admin(user, f"removed shared MCP server {r['name']}")
    await mcp.stop(sid)
    db.ex("DELETE FROM mcp_servers WHERE id=?", (sid,))
    return {"ok": True}


# ------------------------------------------------------------------- workflows ----
def _workflows_on() -> None:
    if not settings.workflows_enabled:
        raise HTTPException(404, "Workflows are switched off on this server (WORKFLOWS_ENABLED).")


WorkflowsOn = Depends(_workflows_on)


class WorkflowIn(BaseModel):
    name: str
    description: str = ""
    category: str = "Custom"
    prompt: str
    requires_host: bool = True
    args_hint: str = ""
    default_mode: str | None = None


@app.get("/api/workflows")
def list_workflows(user=User, _wf=WorkflowsOn):
    return db.q("SELECT * FROM workflows ORDER BY category, name")


@app.post("/api/workflows")
def create_workflow(body: WorkflowIn, user=Admin, _wf=WorkflowsOn):
    slug = "custom-" + "".join(c if c.isalnum() else "-" for c in body.name.lower()).strip("-") + f"-{int(time.time())}"
    wid = db.ex("INSERT INTO workflows(slug,name,description,category,prompt,requires_host,args_hint,default_mode,builtin) "
                "VALUES(?,?,?,?,?,?,?,?,0)", (slug, body.name, body.description, body.category, body.prompt,
                                              int(body.requires_host), body.args_hint, body.default_mode))
    return {"id": wid}


@app.put("/api/workflows/{wid}")
def update_workflow(wid: int, body: WorkflowIn, user=Admin, _wf=WorkflowsOn):
    db.ex("UPDATE workflows SET name=?,description=?,category=?,prompt=?,requires_host=?,args_hint=?,default_mode=?,builtin=0 "
          "WHERE id=?", (body.name, body.description, body.category, body.prompt, int(body.requires_host),
                         body.args_hint, body.default_mode, wid))
    return {"ok": True}


@app.delete("/api/workflows/{wid}")
def delete_workflow(wid: int, user=Admin, _wf=WorkflowsOn):
    db.ex("DELETE FROM workflows WHERE id=?", (wid,))
    return {"ok": True}


class RunWorkflowIn(BaseModel):
    host_id: int | None = None
    args: str = ""
    model: str | None = None
    mode: str | None = None


@app.post("/api/workflows/{wid}/run")
async def run_workflow(wid: int, body: RunWorkflowIn, user=Operator, _wf=WorkflowsOn):
    wf = db.one("SELECT * FROM workflows WHERE id=?", (wid,))
    if not wf:
        raise HTTPException(404)
    if wf["requires_host"] and not body.host_id:
        raise HTTPException(400, "This workflow needs a host")
    host = db.one("SELECT * FROM hosts WHERE id=?", (body.host_id,)) if body.host_id else None
    mode = body.mode or wf["default_mode"] or (host or {}).get("default_mode") or "approve"
    title = f"{wf['name']}" + (f" · {host['name']}" if host else "")
    model, conn_id = (body.model, None) if body.model else await _default_choice(user)
    cid = _new_conversation(title, model, mode, body.host_id, user, conn_id)
    runners.get(cid).submit(workflows.render(wf, body.args), user["username"])
    return {"conversation_id": cid}


# --------------------------------------------------------------- conversations ----
class ConvIn(BaseModel):
    title: str | None = None
    model: str | None = None
    mode: str | None = None
    host_id: int | None = None
    host_ids: list[int] | None = None  # several servers; the first is the default target
    ticket: str | None = None  # ticket details pasted by the engineer
    web_search: bool | None = None
    connection_id: int | None = None


MAX_ATTACHED_HOSTS = 20
MAX_TICKET = 20_000


def _check_conv_refs(fields: dict, user: dict) -> None:
    if fields.get("mode") and fields["mode"] not in MODES:
        raise HTTPException(400, "bad mode")
    ids = list(fields.get("host_ids") or []) + ([fields["host_id"]] if fields.get("host_id") else [])
    if len(set(ids)) > MAX_ATTACHED_HOSTS:
        raise HTTPException(400, f"A chat can have up to {MAX_ATTACHED_HOSTS} servers attached")
    for hid in set(ids):
        if not db.one("SELECT id FROM hosts WHERE id=? AND owner_id=?", (hid, user["id"])):
            raise HTTPException(400, "You can only attach your own servers")
    if fields.get("connection_id") and fields["connection_id"] not in {c["id"] for c in providers.usable_connections(user["id"])}:
        raise HTTPException(400, "That model connection isn't available to you")


async def _default_choice(user: dict, only: int | None = None) -> tuple[str, int | None]:
    """The model and connection a new chat starts on: the admin's default where this person can use it, else the
    first model of the first connection they can use. With only, a model on that connection."""
    rows = providers.usable_connections(user["id"])
    if only is not None:
        rows = [c for c in rows if c["id"] == only]
        if not rows:
            raise HTTPException(400, "That model connection isn't available to you")
    usable = {c["id"]: c for c in rows}
    model, conn_id = cfg("default_model") or "", cfg("default_connection_id")
    if model == routing.AUTO and only is None:
        pair = routing.config(cfg)
        if pair and all(v["connection_id"] in usable for v in pair.values()):
            return model, None
    elif model and model != routing.AUTO:
        # The default's own connection first; a default saved without one is looked for in each connection's list.
        for c in sorted(rows, key=lambda c: c["id"] != conn_id):
            try:
                if any(m["id"] == model for m in await providers.list_models(c)):
                    return model, c["id"]
            except Exception:
                if c["id"] == conn_id:
                    return model, conn_id  # its provider isn't answering right now; keep the admin's choice
    for c in rows:
        try:
            ms = await providers.list_models(c)
        except Exception:
            continue
        if ms:
            return ms[0]["id"], c["id"]
    if only is not None:
        return ("" if model == routing.AUTO else model), only
    return model, conn_id if conn_id in usable else None


def _new_conversation(title: str | None, model: str | None, mode: str | None, host_id: int | None,
                      user: dict, connection_id: int | None = None, host_ids: list[int] | None = None) -> int:
    _check_conv_refs({"mode": mode, "host_id": host_id, "host_ids": host_ids, "connection_id": connection_id}, user)
    ids = list(dict.fromkeys(host_ids or ([host_id] if host_id else [])))
    host = db.one("SELECT * FROM hosts WHERE id=?", (ids[0],)) if ids else None
    return db.ex("INSERT INTO conversations(title,model,mode,host_id,host_ids,created_at,updated_at,created_by,owner_id,connection_id) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (title or "New conversation", model or "",
                  mode or (host or {}).get("default_mode") or "approve", ids[0] if ids else None, json.dumps(ids),
                  db.now(), db.now(), user["username"], user["id"], connection_id))


def _conv_out(c: dict | None) -> dict | None:
    """A conversation for the browser: the attached servers as a list, with their names."""
    if c is None:
        return None
    ids = conv_host_ids(c)
    names = {h["id"]: h["name"] for h in db.q(
        f"SELECT id, name FROM hosts WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))} if ids else {}  # nosec B608
    return {**c, "host_ids": ids, "host_names": [names[i] for i in ids if i in names]}


def _may_read(c: dict, user: dict) -> bool:
    return c["owner_id"] == user["id"] or has_role(user, "admin")


@app.get("/api/conversations")
def list_conversations(all: bool = False, owner: int | None = None, user=User):
    """Your own chats. Admins may list one person's chats (owner=) or everyone's (all=true), from Admin > Usage."""
    sql = ("SELECT c.*, h.name AS host_name, u.username AS owner FROM conversations c "
           "LEFT JOIN hosts h ON h.id=c.host_id LEFT JOIN users u ON u.id=c.owner_id ")
    if owner is not None and has_role(user, "admin"):
        rows = db.q(sql + "WHERE c.owner_id=? ORDER BY c.updated_at DESC LIMIT 500", (owner,))
    elif all and has_role(user, "admin"):
        rows = db.q(sql + "ORDER BY c.updated_at DESC LIMIT 500")
    else:
        rows = db.q(sql + "WHERE c.owner_id=? ORDER BY c.updated_at DESC LIMIT 300", (user["id"],))
    for r in rows:
        live = runners.runners.get(r["id"])
        r["running"] = bool(live and live.running)
        r["waiting"] = bool(live and live.pending)
        r["mine"] = r["owner_id"] == user["id"]
    return [_conv_out(r) for r in rows]


@app.post("/api/conversations")
async def create_conversation(body: ConvIn, user=Operator):
    model, conn_id = (body.model, body.connection_id) if body.model else await _default_choice(user, body.connection_id)
    ticket = (body.ticket or "").strip()
    if len(ticket) > MAX_TICKET:
        raise HTTPException(400, f"Ticket text is limited to {MAX_TICKET:,} characters")
    cid = _new_conversation(body.title, model, body.mode, body.host_id, user, conn_id, body.host_ids)
    if body.web_search or ticket:
        db.ex("UPDATE conversations SET web_search=?, ticket=? WHERE id=?", (1 if body.web_search else 0, ticket, cid))
    return _conv_out(db.one("SELECT * FROM conversations WHERE id=?", (cid,)))


@app.get("/api/conversations/{cid}")
def get_conversation(cid: int, messages: bool = True, user=User):
    c = db.one("SELECT c.*, h.name AS host_name, u.username AS owner FROM conversations c "
               "LEFT JOIN hosts h ON h.id=c.host_id LEFT JOIN users u ON u.id=c.owner_id WHERE c.id=?", (cid,))
    if not c or not _may_read(c, user):
        raise HTTPException(404)
    # The chat page leaves the messages out: they arrive with its live connection's snapshot.
    return {**_conv_out(c), "mine": c["owner_id"] == user["id"], **({"messages": stored_messages(cid)} if messages else {})}


def _own_conversation(cid: int, user: dict) -> dict:
    c = db.one("SELECT * FROM conversations WHERE id=?", (cid,))
    if not c or c["owner_id"] != user["id"]:
        raise HTTPException(404)
    return c


@app.patch("/api/conversations/{cid}")
def patch_conversation(cid: int, body: ConvIn, user=Operator):
    _own_conversation(cid, user)
    # host_id / connection_id may be cleared (null); the others are NOT NULL columns, so null means "unchanged".
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items()
              if v is not None or k in ("host_id", "host_ids", "connection_id")}
    if "mode" in fields and fields["mode"] not in MODES:
        raise HTTPException(400, "bad mode")
    if "title" in fields:
        fields["title"] = fields["title"].strip()[:200] or "New conversation"
    if "model" in fields:
        fields["model"] = fields["model"].strip()[:200]
        if not fields["model"]:
            raise HTTPException(400, "Pick a model")
    if "ticket" in fields:
        if len(fields["ticket"]) > MAX_TICKET:
            raise HTTPException(400, f"Ticket text is limited to {MAX_TICKET:,} characters")
        fields["ticket"] = fields["ticket"].strip()
    _check_conv_refs(fields, user)
    # host_ids is the list; host_id stays its first entry. Setting host_id alone (the /connect command, older
    # clients) replaces the list with that one server.
    if "host_ids" in fields:
        ids = list(dict.fromkeys(fields["host_ids"] or []))
        fields["host_ids"], fields["host_id"] = ids, (ids[0] if ids else None)
    elif "host_id" in fields:
        fields["host_ids"] = [fields["host_id"]] if fields["host_id"] else []
    if "host_ids" in fields:
        fields["host_ids"] = json.dumps(fields["host_ids"])
    if "web_search" in fields:
        fields["web_search"] = 1 if fields["web_search"] else 0
    for k, v in fields.items():
        db.ex(f"UPDATE conversations SET {k}=? WHERE id=?", (v, cid))  # k is from a fixed model
    out = _conv_out(db.one("SELECT * FROM conversations WHERE id=?", (cid,)))
    r = runners.runners.get(cid)
    if r:
        r.emit({"type": "conversation_updated", **{k: out[k] for k in fields if k in out},
                **({"host_names": out["host_names"]} if "host_ids" in fields else {})})
    return out


@app.delete("/api/conversations/{cid}")
async def delete_conversation(cid: int, user=Operator):
    c = db.one("SELECT c.owner_id, c.title, u.username AS owner FROM conversations c "
               "LEFT JOIN users u ON u.id=c.owner_id WHERE c.id=?", (cid,))
    if not c or (c["owner_id"] != user["id"] and not has_role(user, "admin")):
        raise HTTPException(404)
    r = runners.runners.get(cid)
    if r:
        await r.stop()
        runners.drop(cid)
    db.ex("DELETE FROM messages WHERE conversation_id=?", (cid,))
    db.ex("DELETE FROM queued_messages WHERE conversation_id=?", (cid,))
    db.ex("DELETE FROM attachments WHERE conversation_id=?", (cid,))
    db.ex("DELETE FROM conversations WHERE id=?", (cid,))
    whose = "" if c["owner_id"] == user["id"] else f" (owned by {c['owner'] or 'a deleted user'})"
    db.ex("INSERT INTO audit(ts,username,tool,command,decision,ok,duration_ms) VALUES(?,?,?,?,?,?,?)",
          (db.now(), user["username"], "chats", f"deleted chat {cid} \"{(c['title'] or '')[:70]}\"{whose}", "user", 1, 0))
    return {"ok": True}


_background: set[asyncio.Task] = set()  # previews run beside the socket loop; keep a reference until done


@app.post("/api/conversations/{cid}/ticket-note")
async def ticket_note(cid: int, user=Operator):
    """A PSA-ready internal note of what was done in this chat, written by the chat's model (the strong one on
    Auto) from the conversation and its command log. Its owner or an admin may ask for it."""
    c = db.one("SELECT * FROM conversations WHERE id=?", (cid,))
    if not c or not _may_read(c, user):
        raise HTTPException(404)
    rows = db.q("SELECT role, content, meta, created_at FROM messages WHERE conversation_id=? ORDER BY id", (cid,))
    if not rows:
        raise HTTPException(400, "Nothing has happened in this chat yet")
    msgs = [{"role": r["role"], "content": json.loads(r["content"])} for r in rows]
    metas: dict = {}
    for r in rows:
        metas.update(json.loads(r["meta"] or "{}").get("tools") or {})
    log_rows = db.q("SELECT ts, host, tool, command, decision, ok FROM audit WHERE conversation_id=? ORDER BY id", (cid,))
    runner = runners.get(cid)
    try:
        conn, model = runner.model_for(c, "strong" if routing.is_auto(c) else None)
    except providers.ProviderError as e:
        raise HTTPException(400, str(e))
    budget = providers.context_window(conn, model) * 3
    text = summaries.fit(summaries.transcript(msgs, metas), int(budget * 0.5))
    if c.get("summary") and c.get("summary_count"):
        text = f"EARLIER SUMMARY: {c['summary']}\n\n" + text
    prompt = summaries.note_prompt(c, text, log_rows, rows[0]["created_at"], rows[-1]["created_at"])
    try:
        reply = await providers.complete(conn, model, summaries.NOTE_SYSTEM,
                                         [{"role": "user", "content": [{"type": "text", "text": prompt}]}], [], 3000,
                                         providers.Hooks())
    except Exception as e:
        log.warning("Ticket note for chat %s failed: %s: %s", cid, type(e).__name__, e)
        raise HTTPException(502, "The model didn't answer. Try again, or pick another model for this chat.")
    record_usage(cid, conn, model, reply, user["id"])
    note = "".join(b.get("text", "") for b in reply.content if b.get("type") == "text").strip()
    return {"note": note, "model": model}


# ---------------------------------------------------------------------- attachments ----
@app.post("/api/attachments")
async def upload_attachment(request: Request, name: str = "", user=Operator):
    """One file as the raw request body. It belongs to the uploader until it is sent with a message."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > attachments.MAX_UPLOAD:
            raise HTTPException(413, f"Files can be up to {attachments.MAX_UPLOAD // 1024 // 1024} MB.")
    try:
        return await asyncio.to_thread(attachments.save, bytes(data), name[:300], user["id"])
    except attachments.AttachmentError as e:
        raise HTTPException(400, str(e))


def _readable_attachment(aid: str, user: dict) -> dict:
    a = db.one("SELECT * FROM attachments WHERE id=?", (aid,))
    if a and a["owner_id"] != user["id"]:
        c = db.one("SELECT owner_id FROM conversations WHERE id=?", (a["conversation_id"],)) if a["conversation_id"] else None
        if not c or not _may_read(c, user):
            a = None
    if not a:
        raise HTTPException(404)
    return a


@app.get("/api/attachments/{aid}")
def get_attachment(aid: str, download: bool = False, user=User):
    a = _readable_attachment(aid, user)
    # Only the four raster image types are ever shown inline (checked from their bytes at upload); anything
    # else downloads, so a file can't run as a page on this origin.
    inline = a["kind"] == "image" and not download
    disposition = "inline" if inline else f"attachment; filename*=UTF-8''{quote(a['name'])}"
    return Response(a["data"], media_type=a["mime"] if inline else "application/octet-stream",
                    headers={"Content-Disposition": disposition, "Cache-Control": "private, max-age=86400"})


@app.delete("/api/attachments/{aid}")
def delete_attachment(aid: str, user=Operator):
    """Remove an upload that hasn't been sent yet (the x on the file before sending)."""
    db.ex("DELETE FROM attachments WHERE id=? AND owner_id=? AND conversation_id IS NULL", (aid, user["id"]))
    return {"ok": True}


@app.websocket("/ws/conversations/{cid}")
async def ws_conversation(ws: WebSocket, cid: int):
    user = ws_user(ws)
    conv = db.one("SELECT owner_id FROM conversations WHERE id=?", (cid,)) if user else None
    if not user or not _origin_ok(ws) or not conv or not _may_read(conv, user):
        await ws.close(code=4401)
        return
    token = ws.cookies.get(COOKIE)
    await ws.accept()
    runner = runners.get(cid)
    q: asyncio.Queue = asyncio.Queue()
    runner.subscribers.add(q)
    await ws.send_json(runner.snapshot())

    def still_allowed() -> dict | None:
        """The account as it is now: a disabled, deleted or signed-out user loses the socket at once."""
        u = ws_user_for_token(token)
        c = db.one("SELECT owner_id FROM conversations WHERE id=?", (cid,)) if u else None
        return u if u and c and _may_read(c, u) else None

    async def pump():
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=30)
            except asyncio.TimeoutError:
                if not still_allowed():
                    await ws.close(code=4401)
                    return
                continue
            await ws.send_json(ev)

    pump_task = asyncio.create_task(pump())
    try:
        while True:
            msg = await ws.receive_json()
            if not isinstance(msg, dict):
                continue
            user = still_allowed()
            if not user:
                await ws.close(code=4401)
                break
            owner = conv["owner_id"] == user["id"]
            t = msg.get("type")
            try:
                if not (owner and has_role(user, "operator")):  # everything a page can send acts on the chat
                    await ws.send_json({"type": "error", "message": "Only the person who started this chat can use it."})
                    continue
                files = msg.get("attachments") or []
                if t == "user_message" and isinstance(msg.get("text"), str) and (msg["text"].strip() or files):
                    nonce = msg["nonce"] if isinstance(msg.get("nonce"), str) and len(msg["nonce"]) <= 64 else None
                    if nonce and nonce in runner.accepted:  # sent again after a dropped connection; it did arrive
                        await ws.send_json({"type": "accepted", "nonce": nonce})
                        continue
                    refs = []
                    try:
                        if len(msg["text"]) > MAX_PROMPT:
                            raise ValueError(f"Messages are limited to {MAX_PROMPT:,} characters.")
                        refs = attachments.claim(files, user["id"], cid) if files else []
                        runner.send(msg["text"], user["username"], refs, nonce)
                    except (ValueError, RuntimeError, attachments.AttachmentError) as e:
                        attachments.release(refs, cid, keep=True)  # not taken: still the page's to send or remove
                        await ws.send_json({"type": "error", "message": str(e), "nonce": nonce})
                elif t in ("queue_edit", "queue_remove") and isinstance(msg.get("id"), int):
                    row = runner.take_back(msg["id"])
                    if not row:
                        await ws.send_json({"type": "error", "message": "The agent has already read that message."})
                        continue
                    refs = json.loads(row["files"])
                    attachments.release(refs, cid, keep=t == "queue_edit")
                    if t == "queue_edit":  # back into the message box of the page that asked
                        await ws.send_json({"type": "queue_returned", "text": row["text"], "files": refs})
                elif t == "queue_send":
                    runner.send_held(user["username"])
                elif t == "stop_command" and isinstance(msg.get("tool_use_id"), str):
                    runner.stop_command(msg["tool_use_id"])
                elif t == "approval" and isinstance(msg.get("approval_id"), str):
                    fb, edited = msg.get("feedback"), msg.get("edited_command")
                    runner.resolve_approval(msg["approval_id"], {
                        "decision": msg.get("decision") if msg.get("decision") in ("approve", "always", "deny") else "deny",
                        "feedback": fb[:4000] if isinstance(fb, str) else None,
                        "edited_command": edited if isinstance(edited, str) and edited.strip() else None,
                        "by": user["username"]})
                elif t == "stop":
                    await runner.stop()
                elif t == "compact":
                    task = asyncio.create_task(runner.compact())
                    _background.add(task)
                    task.add_done_callback(_background.discard)
                elif t == "preview" and isinstance(msg.get("approval_id"), str):
                    cmd = msg.get("command")
                    task = asyncio.create_task(runner.preview(msg["approval_id"], cmd if isinstance(cmd, str) else None,
                                                              user["username"]))
                    _background.add(task)
                    task.add_done_callback(_background.discard)
            except Exception as e:
                await ws.send_json({"type": "error", "message": str(e)})
    except WebSocketDisconnect:
        pass
    finally:
        pump_task.cancel()
        runner.subscribers.discard(q)


# --------------------------------------------------------------------- console ----
@app.websocket("/ws/activity")
async def ws_activity(ws: WebSocket):
    """What the signed-in person's own chats are doing, for the chat list, the tab title and alerts."""
    user = ws_user(ws)
    if not user or not _origin_ok(ws):
        await ws.close(code=4401)
        return
    token = ws.cookies.get(COOKIE)
    await ws.accept()
    q: asyncio.Queue = asyncio.Queue()
    mine = watchers.setdefault(user["id"], set())
    mine.add(q)
    now = [r.activity() for r in runners.runners.values() if r.running]
    chats = [{k: v for k, v in a.items() if k != "owner_id"} for a in now if a["owner_id"] == user["id"]]

    async def pump():
        await ws.send_json({"type": "activity", "chats": chats})
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=30)
            except asyncio.TimeoutError:
                ev = None
            if not ws_user_for_token(token):  # signed out or disabled since
                await ws.close(code=4401)
                return
            if ev:
                await ws.send_json(ev)

    pump_task = asyncio.create_task(pump())
    try:
        while True:
            await ws.receive_text()  # nothing to say; this notices the page closing
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        pump_task.cancel()
        mine.discard(q)
        if not mine and watchers.get(user["id"]) is mine:
            watchers.pop(user["id"], None)


@app.websocket("/ws/console/{hid}")
async def ws_console(ws: WebSocket, hid: int):
    """Direct interactive shell for the engineer. Commands typed here are audited but need no approval."""
    user = ws_user(ws)
    host = db.one("SELECT * FROM hosts WHERE id=?", (hid,))
    if not user or not host or host["owner_id"] != user["id"] or not _origin_ok(ws) or not has_role(user, "operator"):
        await ws.close(code=4401)
        return
    await ws.accept()

    async def send_status():
        try:
            s = remote.get(hid)
            await ws.send_json({"type": "status", "state": "connected", "host": host["name"], "info": s.info})
        except ConnectionError as e:
            await ws.send_json({"type": "status", "state": "error", "host": host["name"], "error": str(e)})

    await send_status()
    cancel = asyncio.Event()
    running: asyncio.Task | None = None

    async def run(cmd: str):
        started = time.time()
        res = await remote.run(hid, cmd, timeout=int(cfg("command_timeout")), cancel=cancel, by=f"{user['username']} (console)")
        db.ex("INSERT INTO audit(ts,username,conversation_id,host,tool,command,risk,decision,ok,duration_ms,output) "
              "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (db.now(), user["username"], None, host["name"], "console", cmd,
                                                 None, "user", int(res.ok), int((time.time() - started) * 1000),
                                                 res.output[:20000]))
        await ws.send_json({"type": "result", **res.as_dict()})

    token = ws.cookies.get(COOKIE)
    try:
        while True:
            msg = await ws.receive_json()
            if not isinstance(msg, dict):
                continue
            # Checked again for every command: disabling, demoting or deleting someone, or ending their
            # sign-in, stops an open console at once.
            now_user = ws_user_for_token(token)
            if not now_user or now_user["id"] != user["id"] or not has_role(now_user, "operator"):
                cancel.set()
                await ws.close(code=4401)
                break
            if msg.get("type") == "exec":
                if not isinstance(msg.get("command"), str):
                    continue
                if running and not running.done():
                    await ws.send_json({"type": "error", "message": "A command is still running"})
                    continue
                cancel = asyncio.Event()
                running = asyncio.create_task(run(msg.get("command", "")))
            elif msg.get("type") == "cancel":
                cancel.set()
            elif msg.get("type") == "status":
                await send_status()
    except WebSocketDisconnect:
        cancel.set()


# ----------------------------------------------------------------- audit/stats ----
@app.get("/api/audit")
def audit(host: str | None = None, tool: str | None = None, decision: str | None = None, q: str | None = None,
          username: str | None = None, limit: int = 200, offset: int = 0, user=Admin):
    where, params = [], []
    if host:
        where.append("host=?"); params.append(host)
    if tool:
        where.append("tool=?"); params.append(tool)
    if username:
        where.append("username=?"); params.append(username)
    if decision:
        where.append("decision LIKE ?"); params.append(f"%{decision}%")
    if q:
        where.append("(command LIKE ? OR output LIKE ?)"); params += [f"%{q}%", f"%{q}%"]
    sql = "SELECT * FROM audit" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY ts DESC LIMIT ? OFFSET ?"
    return db.q(sql, params + [max(1, min(limit, 1000)), max(0, offset)])  # LIMIT -1 would mean no limit


@app.get("/api/stats")
def stats(days: int = 30, user=User):
    """Your own activity (the admin panel has everyone's)."""
    since = time.time() - days * 86400
    day = "strftime('%Y-%m-%d', ts, 'unixepoch')"
    uid, name = user["id"], user["username"]
    return {
        "tokens_by_day": db.q(f"SELECT {day} AS day, SUM(input_tokens) AS input, SUM(output_tokens) AS output "
                              "FROM usage WHERE ts>? AND user_id=? GROUP BY day ORDER BY day", (since, uid)),
        "tokens_by_model": db.q("SELECT model, SUM(input_tokens)+SUM(output_tokens) AS tokens, COUNT(*) AS calls "
                                "FROM usage WHERE ts>? AND user_id=? GROUP BY model ORDER BY tokens DESC", (since, uid)),
        "commands_by_day": db.q(f"SELECT {day} AS day, SUM(ok=1) AS ok, SUM(ok=0) AS failed FROM audit WHERE ts>? "
                                "AND username=? AND tool NOT IN ('sign-in','admin','users','session') "
                                "GROUP BY day ORDER BY day", (since, name)),
        "commands_by_host": db.q("SELECT COALESCE(host,'-') AS host, COUNT(*) AS commands FROM audit WHERE ts>? "
                                 "AND username=? AND tool NOT IN ('sign-in','admin','users','session') "
                                 "GROUP BY host ORDER BY commands DESC LIMIT 15", (since, name)),
        "decisions": db.q("SELECT decision, COUNT(*) AS count FROM audit WHERE ts>? AND username=? "
                          "AND tool NOT IN ('sign-in','admin','users','session') GROUP BY decision "
                          "ORDER BY count DESC", (since, name)),
        "risk": db.q("SELECT COALESCE(risk,'user') AS risk, COUNT(*) AS count FROM audit WHERE ts>? AND username=? "
                     "AND tool NOT IN ('sign-in','admin','users','session') GROUP BY risk", (since, name)),
        "totals": {
            "hosts": db.one("SELECT COUNT(*) AS n FROM hosts WHERE owner_id=?", (uid,))["n"],
            "conversations": db.one("SELECT COUNT(*) AS n FROM conversations WHERE created_at>? AND owner_id=?",
                                    (since, uid))["n"],
            "commands": db.one("SELECT COUNT(*) AS n FROM audit WHERE ts>? AND username=? "
                               "AND tool NOT IN ('sign-in','admin','users','session')", (since, name))["n"],
            "tokens": db.one("SELECT COALESCE(SUM(input_tokens+output_tokens),0) AS n FROM usage WHERE ts>? "
                             "AND user_id=?", (since, uid))["n"],
            "active_sessions": sum(1 for s in remote.status() if s["owner_id"] == uid),
            "mcp_tools": len(mcp.all_tools(uid)),
        },
        "recent": db.q("SELECT id, ts, host, tool, command, decision, ok, duration_ms FROM audit WHERE username=? "
                       "AND tool NOT IN ('sign-in','admin','users','session') ORDER BY ts DESC LIMIT 12", (name,)),
    }


@app.get("/api/admin/usage")
def usage_by_user(days: int = 30, user=Admin):
    since = time.time() - days * 86400
    users = db.q("SELECT id, username, display_name, role, disabled, last_login FROM users ORDER BY username")
    tok = {r["user_id"]: r for r in db.q(
        "SELECT user_id, SUM(input_tokens) AS input, SUM(cached_tokens) AS cached, SUM(output_tokens) AS output, COUNT(*) AS calls "
        "FROM usage WHERE ts>? GROUP BY user_id", (since,))}
    convs = {r["owner_id"]: r["n"] for r in db.q(
        "SELECT owner_id, COUNT(*) AS n FROM conversations WHERE created_at>? GROUP BY owner_id", (since,))}
    cmds = {r["username"]: r for r in db.q(
        "SELECT username, COUNT(*) AS n, SUM(decision LIKE 'denied%' OR decision='denied') AS denied FROM audit "
        "WHERE ts>? AND tool NOT IN ('sign-in','admin','users','session') GROUP BY username", (since,))}
    live = {}
    for s in remote.status():
        live[s["owner_id"]] = live.get(s["owner_id"], 0) + 1
    rows = []
    for u in users:
        t = tok.get(u["id"]) or {}
        c = cmds.get(u["username"]) or {}
        rows.append({**u, "input_tokens": t.get("input") or 0, "cached_tokens": t.get("cached") or 0, "output_tokens": t.get("output") or 0,
                     "model_calls": t.get("calls") or 0, "conversations": convs.get(u["id"], 0),
                     "commands": c.get("n") or 0, "denied": c.get("denied") or 0, "live_sessions": live.get(u["id"], 0)})
    day = "strftime('%Y-%m-%d', ts, 'unixepoch')"
    return {
        "users": rows,
        "by_model": db.q("SELECT COALESCE(u.username,'(before per-user usage)') AS username, g.provider, g.model, "
                         "SUM(g.input_tokens) AS input, SUM(g.cached_tokens) AS cached, SUM(g.output_tokens) AS output, COUNT(*) AS calls "
                         "FROM usage g LEFT JOIN users u ON u.id=g.user_id WHERE g.ts>? "
                         "GROUP BY g.user_id, g.provider, g.model ORDER BY input+output DESC", (since,)),
        "tokens_by_day": db.q(f"SELECT {day} AS day, SUM(input_tokens) AS input, SUM(output_tokens) AS output "
                              "FROM usage WHERE ts>? GROUP BY day ORDER BY day", (since,)),
    }


@app.get("/api/health")
def health():
    return {"ok": True}  # public, so it doesn't say which version is running


@app.get("/api/version")
def version(user=User):
    """What the sidebar polls: the running version, and for admins whether a newer release is out."""
    rel = updates.latest() if has_role(user, "admin") else None
    return {"version": __version__, "update": rel["version"] if rel else None,
            "backup_failed": has_role(user, "admin") and backup.problem() is not None}


def _updates_out() -> dict:
    st = updates.state()
    return {"version": __version__, "latest": updates.latest(), "checked_at": st.get("checked_at"), "error": st.get("error"),
            "auto_check": bool(cfg("update_check")), "releases_url": updates.RELEASES_PAGE,
            "sessions": sum(not x.closed.is_set() for x in remote.sessions.values()),
            "running_chats": sum(r.running for r in runners.runners.values())}


@app.get("/api/admin/updates")
def get_updates(user=Admin):
    return _updates_out()


@app.post("/api/admin/updates/check")
async def check_updates(user=Admin):
    await updates.check_if_older_than(updates.CHECK_MIN_GAP)
    return _updates_out()


def _backups_out() -> dict:
    st = db.get_setting("backup_state") or {}
    return {"enabled": bool(cfg("backup_enabled")), "minute": cfg("backup_minute"), "keep_days": cfg("backup_keep_days"),
            "key_saved": bool(cfg("backup_key_saved")), "available": settings.backup_dir is not None,
            "path": settings.backup_path, "same_disk": backup.same_disk(), "last_ok": st.get("ok_at"),
            "problem": backup.problem(), "backups": backup.listing()}


@app.get("/api/admin/backups")
def get_backups(user=Admin):
    return _backups_out()


@app.post("/api/admin/backups")
def make_backup(user=Admin):
    try:
        st = backup.make()
    except backup.BackupError as e:
        raise HTTPException(500, str(e))
    _audit_admin(user, f"made a backup: {st['name']}")
    return _backups_out()


@app.get("/api/admin/backups/{name}")
def download_backup(name: str, user=Admin):
    """The file is encrypted with SECRET_KEY, which the browser never sees."""
    if name not in {b["name"] for b in backup.listing()}:
        raise HTTPException(404, "No such backup")
    _audit_admin(user, f"downloaded a backup: {name}")
    return FileResponse(settings.backup_dir / name, media_type="application/octet-stream", filename=name)


# ---------------------------------------------------------------- static SPA ----
if settings.static_dir.exists():
    app.mount("/assets", StaticFiles(directory=settings.static_dir / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = settings.static_dir / path
        if path and f.is_file() and settings.static_dir in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(settings.static_dir / "index.html")
