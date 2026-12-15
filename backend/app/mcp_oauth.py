"""OAuth 2.1 for remote (streamable HTTP) MCP servers.

Discovery is automatic, via the MCP SDK's OAuthClientProvider:
  401 + WWW-Authenticate resource_metadata  ->  RFC 9728 protected resource metadata
  -> RFC 8414 / OIDC authorization server metadata  ->  RFC 7591 dynamic client registration
  -> authorization code + PKCE  ->  tokens, refreshed automatically.

If an authorization server does not allow dynamic registration, set a pre-registered client ID
(and secret) on the server: registration is then skipped.

The browser part of the flow works through this web app: the sign-in URL is shown in the UI, the
provider redirects back to /api/mcp/oauth/callback, and that request completes the waiting flow.
Tokens and the registered client are stored encrypted in the database.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Callable
from urllib.parse import parse_qs, urlparse

from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from . import db
from .security import decrypt, encrypt
from .settings import settings

CALLBACK_PATH = "/api/mcp/oauth/callback"
# Client ID Metadata Document (CIMD): this URL *is* Tether's client_id at authorization servers that
# advertise client_id_metadata_document_supported (the MCP spec's successor to dynamic client registration).
CLIENT_METADATA_PATH = "/api/mcp/oauth/client.json"
SIGN_IN_TIMEOUT = 900  # seconds the flow waits for the user to finish signing in

# state -> (server id, future resolved by the callback endpoint)
_pending: dict[str, tuple[int, asyncio.Future]] = {}


def public_url() -> str:
    return settings.public_url or db.get_setting("detected_public_url") or "http://localhost:8000"


def redirect_uri() -> str:
    return public_url() + CALLBACK_PATH


def client_metadata_url() -> str | None:
    """Only usable when the authorization server can fetch it: a public https PUBLIC_URL."""
    return settings.public_url + CLIENT_METADATA_PATH if settings.public_url.startswith("https://") else None


def client_metadata_document() -> dict:
    return {"client_id": client_metadata_url(), "client_name": "Tether", "client_uri": settings.public_url,
            "redirect_uris": [redirect_uri()], "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none"}


class DbTokenStorage:
    """TokenStorage backed by the mcp_servers row (encrypted)."""

    def __init__(self, server_id: int) -> None:
        self.server_id = server_id

    def _row(self) -> dict:
        return db.one("SELECT oauth_state_enc, oauth_client_id, oauth_client_secret_enc, oauth_scope "
                      "FROM mcp_servers WHERE id=?", (self.server_id,)) or {}

    def _state(self) -> dict:
        return json.loads(decrypt(self._row().get("oauth_state_enc")) or "{}")

    def _save(self, state: dict) -> None:
        db.ex("UPDATE mcp_servers SET oauth_state_enc=? WHERE id=?", (encrypt(json.dumps(state)), self.server_id))

    async def get_tokens(self) -> OAuthToken | None:
        t = self._state().get("tokens")
        if not t:
            return None
        # Re-base expires_in on the time the token was saved, so expiry survives restarts.
        saved_at = t.pop("_saved_at", None)
        if saved_at and t.get("expires_in"):
            t["expires_in"] = max(0, int(t["expires_in"] - (time.time() - saved_at)))
        return OAuthToken.model_validate(t)

    async def set_tokens(self, tokens: OAuthToken) -> None:
        state = self._state()
        state["tokens"] = {**tokens.model_dump(mode="json", exclude_none=True), "_saved_at": time.time()}
        self._save(state)

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        row = self._row()
        if row.get("oauth_client_id"):  # pre-registered client: skip dynamic registration
            secret = decrypt(row.get("oauth_client_secret_enc"))
            return OAuthClientInformationFull(
                client_id=row["oauth_client_id"], client_secret=secret or None,
                redirect_uris=[redirect_uri()], grant_types=["authorization_code", "refresh_token"],
                response_types=["code"], token_endpoint_auth_method="client_secret_post" if secret else "none",
                scope=row.get("oauth_scope") or None)
        c = self._state().get("client")
        return OAuthClientInformationFull.model_validate(c) if c else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        state = self._state()
        state["client"] = client_info.model_dump(mode="json", exclude_none=True)
        state["client_redirect_uri"] = redirect_uri()
        self._save(state)


def reset(server_id: int) -> None:
    """Forget tokens and the dynamically registered client (forces a fresh sign-in)."""
    db.ex("UPDATE mcp_servers SET oauth_state_enc=NULL WHERE id=?", (server_id,))


def auth_summary(row: dict) -> dict:
    state = json.loads(decrypt(row.get("oauth_state_enc")) or "{}")
    return {"signed_in": bool(state.get("tokens")), "registered_client": bool(state.get("client")),
            "client_id": row.get("oauth_client_id") or (state.get("client") or {}).get("client_id")}


def build_provider(row: dict, on_sign_in_needed: Callable[[str], None]) -> OAuthClientProvider:
    """on_sign_in_needed(url) is called when the user must open the sign-in page."""
    sid = row["id"]
    storage = DbTokenStorage(sid)
    # A client registered for another redirect URI (PUBLIC_URL changed) can't be used any more.
    state = storage._state()
    if state.get("client") and state.get("client_redirect_uri") not in (None, redirect_uri()):
        reset(sid)

    current_state: dict[str, str] = {}

    async def redirect_handler(url: str) -> None:
        st = parse_qs(urlparse(url).query).get("state", [""])[0]
        fut = asyncio.get_running_loop().create_future()
        _pending[st] = (sid, fut)
        current_state["state"] = st
        on_sign_in_needed(url)

    async def callback_handler() -> AuthorizationCodeResult:
        st = current_state.get("state", "")
        entry = _pending.get(st)
        if not entry:
            raise RuntimeError("OAuth flow lost its state")
        try:
            return await asyncio.wait_for(entry[1], timeout=SIGN_IN_TIMEOUT)
        finally:
            _pending.pop(st, None)

    metadata = OAuthClientMetadata(
        client_name="Tether", redirect_uris=[redirect_uri()], grant_types=["authorization_code", "refresh_token"],
        response_types=["code"], token_endpoint_auth_method="none", scope=row.get("oauth_scope") or None)
    # A pre-registered client ID (stored) wins; otherwise CIMD where the server supports it, else DCR.
    return OAuthClientProvider(server_url=row["url"], client_metadata=metadata, storage=storage,
                               redirect_handler=redirect_handler, callback_handler=callback_handler,
                               client_metadata_url=client_metadata_url())


def complete(state: str, code: str | None, error: str | None, iss: str | None) -> tuple[int | None, str | None]:
    """Called by the callback endpoint. Returns (server id, error message)."""
    entry = _pending.get(state)
    if not entry:
        return None, "This sign-in link has expired or was already used. Start it again from the MCP page."
    sid, fut = entry
    if fut.done():
        return sid, "Already completed."
    if error or not code:
        fut.set_exception(RuntimeError(f"Authorization failed: {error or 'no code returned'}"))
        return sid, error or "no code returned"
    fut.set_result(AuthorizationCodeResult(code=code, state=state, iss=iss))
    return sid, None
