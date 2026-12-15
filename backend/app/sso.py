"""Microsoft Entra ID single sign-on (OpenID Connect, authorization code flow with PKCE).

- Single tenant only: the token's issuer and `tid` must match ENTRA_TENANT_ID.
- The ID token comes straight from Entra's token endpoint over TLS and is still fully verified:
  RS256 signature against Entra's published keys, audience, issuer, expiry and the nonce.
- `state` is single use, expires in 10 minutes and is bound to the browser that started the
  sign-in by a separate cookie, so a sign-in link can't be replayed or planted in someone else's browser.
- Users are matched by their immutable Entra object id (`oid`). The first time, an existing Tether
  account whose username equals the Entra UPN is linked to that oid.
- Roles come from Entra app roles (Tether.Admin / Tether.Operator / Tether.Viewer) and are synced at
  every sign-in. A user with no Tether app role can sign in only if an admin already created their account.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode

import httpx
import jwt

from . import db
from .security import hash_password
from .settings import settings

APP_ROLES = {"tether.admin": "admin", "tether.operator": "operator", "tether.viewer": "viewer"}
_RANK = ("viewer", "operator", "admin")
FLOW_COOKIE = "tether_sso"
CALLBACK_PATH = "/api/auth/entra/callback"


class SsoError(Exception):
    """Sign-in refused. The message is safe to show the user."""


def enabled() -> bool:
    return bool(settings.entra_tenant_id and settings.entra_client_id and settings.entra_client_secret)


# ---- provider metadata (cached) -------------------------------------------------------
_meta: dict = {}
_meta_at = 0.0
_jwks: jwt.PyJWKSet | None = None
_jwks_at = 0.0


async def _metadata() -> dict:
    global _meta, _meta_at
    if not _meta or time.time() - _meta_at > 3600:
        url = f"{settings.entra_authority}/{settings.entra_tenant_id}/v2.0/.well-known/openid-configuration"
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
_pending: dict[str, dict] = {}  # state -> {binding, nonce, verifier, exp}


def redirect_uri(public_url: str) -> str:
    return public_url.rstrip("/") + CALLBACK_PATH


async def start(public_url: str) -> tuple[str, str]:
    """Returns (authorize URL, browser-binding value for the flow cookie)."""
    now = time.time()
    for s in [s for s, v in _pending.items() if v["exp"] < now]:
        _pending.pop(s, None)
    if len(_pending) > 1000:
        raise SsoError("Too many sign-ins in progress. Try again in a few minutes.")
    state, nonce, verifier, binding = (secrets.token_urlsafe(32) for _ in range(4))
    _pending[state] = {"binding": hashlib.sha256(binding.encode()).hexdigest(), "nonce": nonce,
                       "verifier": verifier, "exp": now + 600}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = {"client_id": settings.entra_client_id, "response_type": "code", "response_mode": "query",
         "redirect_uri": redirect_uri(public_url), "scope": "openid profile email", "state": state,
         "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"}
    return (await _metadata())["authorization_endpoint"] + "?" + urlencode(q), binding


async def finish(public_url: str, code: str, state: str, binding: str | None) -> dict:
    """Validates the callback and returns the Tether user row to sign in."""
    flow = _pending.pop(state or "", None)  # single use, whatever happens next
    if not flow or flow["exp"] < time.time():
        raise SsoError("This sign-in link expired or was already used. Start again.")
    if not binding or not secrets.compare_digest(flow["binding"], hashlib.sha256(binding.encode()).hexdigest()):
        raise SsoError("This sign-in was started in a different browser. Start again.")
    meta = await _metadata()
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(meta["token_endpoint"], data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(public_url),
            "client_id": settings.entra_client_id, "client_secret": settings.entra_client_secret,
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
        issuer = meta["issuer"].replace("{tenantid}", settings.entra_tenant_id)
        claims = jwt.decode(token, key=key.key, algorithms=["RS256"], audience=settings.entra_client_id,
                            issuer=issuer, leeway=60, options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    except SsoError:
        raise
    except jwt.PyJWTError as e:
        raise SsoError(f"The sign-in token is not valid ({type(e).__name__}).")
    if claims.get("nonce") != nonce:
        raise SsoError("The sign-in token doesn't belong to this sign-in.")
    if claims.get("tid", "").lower() != settings.entra_tenant_id.lower():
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
    if not u and upn:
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
