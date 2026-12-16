"""An OAuth-protected MCP server for testing discovery and sign-in.

Run:  uvicorn tests.mock_oauth_mcp:app --port 9100   (from backend/)
Add in Tether: transport HTTP, URL http://127.0.0.1:9100/mcp, auth OAuth.

Implements: 401 + WWW-Authenticate resource_metadata, RFC 9728 protected resource metadata,
RFC 8414 authorization server metadata, RFC 7591 dynamic registration, authorization code + PKCE
(the /authorize page has an Approve button), token refresh.
Set MOCK_NO_DCR=1 to turn registration off (then use client id "preregistered", secret "s3cret").
"""
import base64
import hashlib
import os
import secrets
import time
from urllib.parse import urlencode

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Mount, Route

BASE = os.environ.get("MOCK_BASE", "http://127.0.0.1:9100")
NO_DCR = os.environ.get("MOCK_NO_DCR") == "1"
clients = {"preregistered": {"client_secret": "s3cret", "redirect_uris": None}}
codes: dict[str, dict] = {}
tokens: dict[str, float] = {}
refresh: set[str] = set()

server = MCPServer("mock-oauth")


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def list_devices(org: str = "all") -> str:
    """List managed devices (mock)."""
    return f"devices in {org}: DC01 (online), WEB02 (offline), SQL01 (online)"


@server.tool()
def reboot_device(name: str) -> str:
    """Reboot a device (mock)."""
    return f"reboot scheduled for {name}"


mcp_app = server.streamable_http_app(streamable_http_path="/")


async def prm(request: Request):
    return JSONResponse({"resource": f"{BASE}/mcp", "authorization_servers": [BASE], "scopes_supported": ["mcp"]})


async def asm(request: Request):
    meta = {"issuer": BASE, "authorization_endpoint": f"{BASE}/authorize", "token_endpoint": f"{BASE}/token",
            "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_post"]}
    if not NO_DCR:
        meta["registration_endpoint"] = f"{BASE}/register"
    return JSONResponse(meta)


async def register(request: Request):
    body = await request.json()
    cid = "dyn_" + secrets.token_hex(6)
    clients[cid] = {"client_secret": None, "redirect_uris": body.get("redirect_uris")}
    return JSONResponse({**body, "client_id": cid, "client_id_issued_at": int(time.time())}, status_code=201)


async def authorize(request: Request):
    p = dict(request.query_params)
    c = clients.get(p.get("client_id", ""))
    if not c:
        return HTMLResponse("unknown client", 400)
    if c["redirect_uris"] and p.get("redirect_uri") not in c["redirect_uris"]:
        return HTMLResponse("redirect_uri mismatch", 400)
    if request.method == "POST":
        code = secrets.token_urlsafe(16)
        codes[code] = {"challenge": p["code_challenge"], "client_id": p["client_id"], "redirect_uri": p["redirect_uri"]}
        q = {"code": code, "state": p["state"]}
        return RedirectResponse(p["redirect_uri"] + "?" + urlencode(q), 302)
    return HTMLResponse(f"<h3>Mock sign-in</h3><p>Allow <b>{p['client_id']}</b> to access mock-oauth?</p>"
                        f"<form method=post action='/authorize?{urlencode(p)}'><button id=approve>Approve</button></form>")


async def token(request: Request):
    f = dict(await request.form())
    if f.get("grant_type") == "authorization_code":
        c = codes.pop(f.get("code", ""), None)
        if not c:
            return JSONResponse({"error": "invalid_grant"}, 400)
        digest = base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        if digest != c["challenge"]:
            return JSONResponse({"error": "invalid_grant", "error_description": "PKCE failed"}, 400)
        if f["client_id"] == "preregistered" and f.get("client_secret") != "s3cret":
            return JSONResponse({"error": "invalid_client"}, 401)
    elif f.get("grant_type") == "refresh_token":
        if f.get("refresh_token") not in refresh:
            return JSONResponse({"error": "invalid_grant"}, 400)
    else:
        return JSONResponse({"error": "unsupported_grant_type"}, 400)
    at, rt = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    tokens[at] = time.time() + 3600
    refresh.add(rt)
    return JSONResponse({"access_token": at, "token_type": "Bearer", "expires_in": 3600, "refresh_token": rt, "scope": "mcp"})


class BearerGate:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            auth = dict(scope["headers"]).get(b"authorization", b"").decode()
            tok = auth.removeprefix("Bearer ").strip()
            if tokens.get(tok, 0) < time.time():
                resp = JSONResponse({"error": "invalid_token"}, 401, headers={
                    "WWW-Authenticate": f'Bearer resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp"'})
                return await resp(scope, receive, send)
        await self.app(scope, receive, send)


app = Starlette(
    routes=[
        Route("/.well-known/oauth-protected-resource/mcp", prm),
        Route("/.well-known/oauth-authorization-server", asm),
        Route("/register", register, methods=["POST"]),
        Route("/authorize", authorize, methods=["GET", "POST"]),
        Route("/token", token, methods=["POST"]),
        Mount("/mcp", app=BearerGate(mcp_app)),
    ],
    lifespan=lambda app: mcp_app.router.lifespan_context(app),
)
