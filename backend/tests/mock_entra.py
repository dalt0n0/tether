"""A tiny stand-in for Microsoft Entra ID's OpenID Connect endpoints, for tests only.

`authorize` returns the code as JSON instead of redirecting; tests set NEXT to choose the claims
(or to tamper with the token) for the next sign-in.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Form, HTTPException

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KID = "test-key-1"
CLIENT_ID = "11111111-2222-3333-4444-555555555555"
CLIENT_SECRET = "mock-client-secret"
BASE = ""  # set by the test once the port is known
NEXT: dict = {}
_codes: dict[str, dict] = {}

app = FastAPI()


@app.get("/{tenant}/v2.0/.well-known/openid-configuration")
def discovery(tenant: str):
    return {"issuer": f"{BASE}/{tenant}/v2.0",
            "authorization_endpoint": f"{BASE}/{tenant}/oauth2/v2.0/authorize",
            "token_endpoint": f"{BASE}/{tenant}/oauth2/v2.0/token",
            "jwks_uri": f"{BASE}/{tenant}/discovery/v2.0/keys"}


@app.get("/{tenant}/discovery/v2.0/keys")
def keys(tenant: str):
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
    return {"keys": [{**jwk, "kid": KID, "use": "sig", "alg": "RS256"}]}


@app.get("/{tenant}/oauth2/v2.0/authorize")
def authorize(tenant: str, client_id: str, redirect_uri: str, state: str, nonce: str, code_challenge: str,
              code_challenge_method: str, response_type: str, scope: str):
    assert client_id == CLIENT_ID and response_type == "code" and code_challenge_method == "S256"
    code = secrets.token_urlsafe(16)
    _codes[code] = {"tenant": tenant, "nonce": nonce, "challenge": code_challenge, "redirect_uri": redirect_uri,
                    "next": dict(NEXT)}
    return {"code": code, "state": state}


@app.post("/{tenant}/oauth2/v2.0/token")
def token(tenant: str, grant_type: str = Form(), code: str = Form(), redirect_uri: str = Form(),
          client_id: str = Form(), client_secret: str = Form(), code_verifier: str = Form(), scope: str = Form("")):
    c = _codes.pop(code, None)
    if not c or client_id != CLIENT_ID or client_secret != CLIENT_SECRET or redirect_uri != c["redirect_uri"]:
        raise HTTPException(400, {"error": "invalid_grant", "error_description": "AADSTS70008: bad code"})
    if base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).rstrip(b"=").decode() != c["challenge"]:
        raise HTTPException(400, {"error": "invalid_grant", "error_description": "AADSTS501481: PKCE mismatch"})
    n = c["next"]
    now = int(time.time())
    claims = {"iss": n.pop("iss", f"{BASE}/{tenant}/v2.0"), "aud": n.pop("aud", CLIENT_ID), "sub": "s-" + n.get("oid", "x"),
              "iat": now, "nbf": now, "exp": now + 3600, "nonce": n.pop("nonce", c["nonce"]),
              "tid": n.pop("tid", tenant), **n}
    key = OTHER_KEY if claims.pop("_wrong_key", False) else KEY
    return {"token_type": "Bearer", "id_token": jwt.encode(claims, key, algorithm="RS256", headers={"kid": KID}),
            "access_token": "unused", "expires_in": 3600}
