"""Microsoft Entra ID single sign-on (OpenID Connect, authorization code flow with PKCE).

- Configured by an admin under Admin > Sign-in (stored in the database, secret encrypted). Older installs'
  ENTRA_* environment variables are used until an admin saves the settings in the app.
- Single tenant only: the token's issuer and `tid` must match the configured tenant ID.
- The ID token comes straight from Entra's token endpoint over TLS and is still fully verified:
  RS256 signature against Entra's published keys, audience, issuer, expiry and the nonce.
- `state` is single use, expires in 10 minutes and is bound to the browser that started the
  sign-in by an encrypted flow cookie (which also carries the nonce and PKCE verifier, so nothing is
  stored server-side until the callback), so a sign-in link can't be replayed or planted in someone
  else's browser.
- Users are matched by their immutable Entra object id (`oid`). The first time, an existing Tether
  account whose username equals the Entra UPN is linked to that oid.
- Roles come from Entra app roles (Tether.Admin / Tether.Operator / Tether.Viewer) and are synced at
  every sign-in. A user with no Tether app role can sign in only if an admin already created their account.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode

import httpx
import jwt

from . import db
from .security import decrypt, encrypt, hash_password
from .settings import settings

APP_ROLES = {"tether.admin": "admin", "tether.operator": "operator", "tether.viewer": "viewer"}
_RANK = ("viewer", "operator", "admin")
FLOW_COOKIE = "tether_sso"
CALLBACK_PATH = "/api/auth/entra/callback"


class SsoError(Exception):
    """Sign-in refused. The message is safe to show the user."""


_GUID = __import__("re").compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def config() -> dict:
    """Effective Entra settings: the admin's in-app settings, else the legacy environment variables."""
    s = db.get_setting("entra")
    if s is not None:
        return {"enabled": bool(s.get("enabled")), "tenant_id": s.get("tenant_id") or "",
                "client_id": s.get("client_id") or "", "client_secret": decrypt(s.get("client_secret_enc")) or "",
                "password_login": s.get("password_login") or "all", "authority": settings.entra_authority,
                "source": "app"}
    on = bool(settings.entra_tenant_id and settings.entra_client_id and settings.entra_client_secret)
    return {"enabled": on, "tenant_id": settings.entra_tenant_id, "client_id": settings.entra_client_id,
            "client_secret": settings.entra_client_secret, "password_login": settings.password_login,
            "authority": settings.entra_authority, "source": "env" if on else "none"}


def save_config(body: dict) -> None:
    """Validate and store the admin's settings. A blank secret keeps the stored one."""
    cur = config()
    tenant = (body.get("tenant_id") or "").strip()
    client = (body.get("client_id") or "").strip()
    secret = (body.get("client_secret") or "").strip() or cur["client_secret"]
    pw = (body.get("password_login") or "all").strip().lower()
    on = bool(body.get("enabled"))
    if pw not in ("all", "admins"):
        raise SsoError("Password sign-in must be 'all' or 'admins'.")
    if tenant and not _GUID.match(tenant):
        raise SsoError("The tenant ID is your directory's GUID (Entra > Overview), not a domain or 'common'.")
    if client and not _GUID.match(client):
        raise SsoError("The client ID is the app registration's Application (client) ID, a GUID.")
    if on and not (tenant and client and secret):
        raise SsoError("Fill in the tenant ID, client ID and client secret before turning sign-in on.")
    db.set_setting("entra", {"enabled": on, "tenant_id": tenant, "client_id": client,
                             "client_secret_enc": encrypt(secret) if secret else None, "password_login": pw})
    reset_cache()


def reset_cache() -> None:
    global _meta, _meta_at, _jwks, _jwks_at
    _meta, _meta_at, _jwks, _jwks_at = {}, 0.0, None, 0.0


def enabled() -> bool:
    c = config()
    return bool(c["enabled"] and c["tenant_id"] and c["client_id"] and c["client_secret"])


def password_login() -> str:
    return config()["password_login"] if enabled() else "all"


# ---- provider metadata (cached) -------------------------------------------------------
_meta: dict = {}
_meta_at = 0.0
_jwks: jwt.PyJWKSet | None = None
_jwks_at = 0.0


async def _metadata() -> dict:
    global _meta, _meta_at
    if not _meta or time.time() - _meta_at > 3600:
        c = config()
        url = f"{c['authority']}/{c['tenant_id']}/v2.0/.well-known/openid-configuration"
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(url)
            r.raise_for_status()
            _meta, _meta_at = r.json(), time.time()
    return _meta


async def _signing_key(kid: str) -> jwt.PyJWK:
    global _jwks, _jwks_at
    for attempt in range(2):
        if _jwks is None or attempt == 1 or time.time() - _jwks_at > 3600:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get((await _metadata())["jwks_uri"])
                r.raise_for_status()
                _jwks, _jwks_at = jwt.PyJWKSet.from_dict(r.json()), time.time()
        for k in _jwks.keys:
            if k.key_id == kid:
                return k
    raise SsoError("The sign-in token was signed with an unknown key.")


# ---- sign-in flow ---------------------------------------------------------------------
# The flow's secrets (state, nonce, PKCE verifier, expiry) live in the browser's flow cookie, encrypted and
# authenticated with the vault key, so starting a sign-in stores nothing here: anyone able to reach the
# start URL can't fill up memory or crowd out real sign-ins. Only states already used are remembered,
# until they expire, so a callback can't be replayed.
_used: dict[str, float] = {}  # state -> expiry
FLOW_SECONDS = 600


def redirect_uri(public_url: str) -> str:
    return public_url.rstrip("/") + CALLBACK_PATH


async def start(public_url: str) -> tuple[str, str]:
    """Returns (authorize URL, value for the flow cookie)."""
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    cookie = encrypt(json.dumps({"s": state, "n": nonce, "v": verifier, "e": time.time() + FLOW_SECONDS}))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = {"client_id": config()["client_id"], "response_type": "code", "response_mode": "query",
         "redirect_uri": redirect_uri(public_url), "scope": "openid profile email", "state": state,
         "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"}
    return (await _metadata())["authorization_endpoint"] + "?" + urlencode(q), cookie


def _spend(state: str, exp: float) -> None:
    now = time.time()
    for s in [s for s, e in _used.items() if e < now]:
        _used.pop(s, None)
    if len(_used) > 20000:  # keep it bounded; Entra's codes are single use anyway
        for s in sorted(_used, key=_used.get)[:10000]:
            _used.pop(s, None)
    _used[state] = exp


async def finish(public_url: str, code: str, state: str, cookie: str | None) -> dict:
    """Validates the callback and returns the Tether user row to sign in."""
    expired = SsoError("This sign-in link expired or was already used. Start again.")
    if not state or state in _used:
        raise expired
    if not cookie:
        raise SsoError("This sign-in was started in a different browser. Start again.")
    try:
        flow = json.loads(decrypt(cookie) or "{}")
    except Exception:  # noqa: BLE001 - tampered, or from before a SECRET_KEY change
        raise SsoError("This sign-in was started in a different browser. Start again.")
    if not secrets.compare_digest(str(flow.get("s", "")), state) or float(flow.get("e", 0)) < time.time():
        raise expired
    _spend(state, float(flow["e"]))  # single use, whatever happens next
    flow = {"nonce": flow["n"], "verifier": flow["v"]}
    meta = await _metadata()
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(meta["token_endpoint"], data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(public_url),
            "client_id": config()["client_id"], "client_secret": config()["client_secret"],
            "code_verifier": flow["verifier"], "scope": "openid profile email"})
    if r.status_code != 200:
        err = r.json().get("error_description", "") if r.headers.get("content-type", "").startswith("application/json") else ""
        raise SsoError("Entra refused the sign-in" + (f": {err.splitlines()[0][:200]}" if err else "."))
    claims = await _verify_id_token(r.json().get("id_token", ""), flow["nonce"], meta)
    return _user_for_claims(claims)


async def _verify_id_token(token: str, nonce: str, meta: dict) -> dict:
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256":
            raise SsoError("Unexpected token algorithm.")
        key = await _signing_key(header.get("kid", ""))
        cfg = config()
        issuer = meta["issuer"].replace("{tenantid}", cfg["tenant_id"])
        claims = jwt.decode(token, key=key.key, algorithms=["RS256"], audience=cfg["client_id"],
                            issuer=issuer, leeway=60, options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    except SsoError:
        raise
    except jwt.PyJWTError as e:
        raise SsoError(f"The sign-in token is not valid ({type(e).__name__}).")
    if claims.get("nonce") != nonce:
        raise SsoError("The sign-in token doesn't belong to this sign-in.")
    if claims.get("tid", "").lower() != config()["tenant_id"].lower():
        raise SsoError("Accounts from other organisations can't sign in here.")
    if not claims.get("oid"):
        raise SsoError("The sign-in token has no user id.")
    return claims


def _user_for_claims(claims: dict) -> dict:
    oid = claims["oid"]
    upn = (claims.get("preferred_username") or claims.get("upn") or claims.get("email") or "").strip()
    name = (claims.get("name") or "").strip()[:80] or None
    roles = [APP_ROLES[r.lower()] for r in claims.get("roles", []) if r.lower() in APP_ROLES]
    role = max(roles, key=_RANK.index) if roles else None

    u = db.one("SELECT * FROM users WHERE entra_oid=?", (oid,))
    # Linking by name trusts the name, so only a tenant member's UPN counts: never the `email` claim
    # (unverified) and never a guest, whose name is set by their home directory (`idp` names it).
    own_name = (claims.get("preferred_username") or claims.get("upn") or "").strip()
    guest = bool(claims.get("idp")) and claims.get("idp") != claims.get("iss")
    if not u and own_name and not guest:
        upn = own_name
        # First Entra sign-in for an account an admin created with the same username (the UPN).
        u = db.one("SELECT * FROM users WHERE lower(username)=lower(?) AND entra_oid IS NULL", (upn,))
        if u:
            db.ex("UPDATE users SET entra_oid=? WHERE id=?", (oid, u["id"]))
    if not u:
        if not role:
            raise SsoError("Your account isn't set up in Tether. Ask an admin to add you or assign you a Tether app role in Entra.")
        if not upn:
            raise SsoError("Entra didn't send a username for your account.")
        username = upn
        if db.one("SELECT id FROM users WHERE lower(username)=lower(?)", (username,)):
            raise SsoError("A different Tether account already uses your username. Ask an admin.")
        db.ex("INSERT INTO users(username,pw_hash,role,display_name,entra_oid,created_at,created_by) VALUES(?,?,?,?,?,?,?)",
              # The password is random and never shown: this account signs in through Entra only.
              (username, hash_password(secrets.token_urlsafe(32)), role, name, oid, db.now(), "entra"))
        u = db.one("SELECT * FROM users WHERE entra_oid=?", (oid,))
        _audit(username, f"created {username} ({role}) from Entra")
    if u["disabled"]:
        raise SsoError("This account is disabled. Ask an admin.")
    if role and role != u["role"]:
        if u["role"] == "admin" and role != "admin" and _other_admins(u["id"]) == 0:
            pass  # never demote the last admin automatically
        else:
            db.ex("UPDATE users SET role=? WHERE id=?", (role, u["id"]))
            _audit(u["username"], f"{u['username']}: role {u['role']} -> {role} (Entra app role)")
    if name and name != u["display_name"]:
        db.ex("UPDATE users SET display_name=? WHERE id=?", (name, u["id"]))
    return db.one("SELECT * FROM users WHERE id=?", (u["id"],))


def _other_admins(uid: int) -> int:
    return db.one("SELECT count(*) AS n FROM users WHERE role='admin' AND disabled=0 AND id<>?", (uid,))["n"]


def _audit(username: str, action: str) -> None:
    db.ex("INSERT INTO audit(ts,username,tool,command,decision,ok,duration_ms) VALUES(?,?,?,?,?,?,?)",
          (db.now(), username, "users", action, "sso", 1, 0))
