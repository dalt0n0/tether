"""Entra ID sign-in against a mock Entra (real RS256 tokens, PKCE, state, nonce).  python tests/test_sso.py"""
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx  # noqa: E402
import uvicorn  # noqa: E402

from tests import mock_entra  # noqa: E402

TENANT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
s = socket.socket(); s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]; s.close()
mock_entra.BASE = f"http://127.0.0.1:{PORT}"
os.environ.update(SECRET_KEY="e" * 40, ADMIN_PASSWORD="first-admin-pass-1", DATA_DIR=tempfile.mkdtemp(prefix="hz-sso-"),
                  COOKIE_SECURE="false", REQUIRE_MFA="true", ADMIN_ALLOWED_CIDRS="", ALLOW_INSECURE_AGENT="true",
                  PUBLIC_URL="http://testserver", ENTRA_TENANT_ID=TENANT, ENTRA_CLIENT_ID=mock_entra.CLIENT_ID,
                  ENTRA_CLIENT_SECRET=mock_entra.CLIENT_SECRET, ENTRA_AUTHORITY=mock_entra.BASE, PASSWORD_LOGIN="admins")

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.settings import settings  # noqa: E402


def sign_in(c: TestClient, *, tamper_state=False, drop_binding=False, **claims):
    """Runs the browser side of the flow. Returns the callback response."""
    mock_entra.NEXT.clear()
    mock_entra.NEXT.update(claims)
    r = c.get("/api/auth/entra/start", follow_redirects=False)
    assert r.status_code == 302, r.text
    q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    assert q["redirect_uri"] == "http://testserver/api/auth/entra/callback"
    a = httpx.get(r.headers["location"]).json()  # the "user signs in at Entra" step
    if drop_binding:
        c.cookies.clear()  # a fresh browser with no session and no flow cookie
    state = "forged" if tamper_state else a["state"]
    return c.get(f"/api/auth/entra/callback?code={a['code']}&state={state}", follow_redirects=False), a


def error_of(r) -> str:
    assert r.status_code == 200 and "sso_error=" in r.text, r.text
    from urllib.parse import unquote
    return unquote(r.text.split("sso_error=")[1].split('"')[0])


def main():
    server = uvicorn.Server(uvicorn.Config(mock_entra.app, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)

    with TestClient(app) as admin:
        assert admin.get("/api/auth/config").json() == {"entra": True, "password_login": "admins"}
        admin.post("/api/login", json={"username": "admin", "password": "first-admin-pass-1"})  # break-glass admin
        from app.security import _totp
        secret = admin.post("/api/mfa/setup").json()["secret"]
        assert admin.post("/api/mfa/enable", json={"code": _totp(secret, int(time.time() // 30))}).status_code == 200
        assert admin.get("/api/users").status_code == 200

        # 1. New user with a Tether app role is created with that role; no local password/MFA steps.
        with TestClient(app) as c:
            r, _ = sign_in(c, oid="oid-alice", preferred_username="alice@contoso.com", name="Alice A",
                           roles=["Tether.Operator"])
            assert r.status_code == 200 and 'url=/"' in r.text, r.text
            me = c.get("/api/me").json()
            assert (me["username"], me["role"], me["sso"], me["must_change_password"]) == ("alice@contoso.com", "operator", True, False)
            assert c.get("/api/conversations").status_code == 200  # REQUIRE_MFA satisfied by Entra
            # Roles are synced at every sign-in (highest wins).
            sign_in(c, oid="oid-alice", preferred_username="alice@contoso.com", roles=["Tether.Viewer", "Tether.Admin"])
            assert c.get("/api/me").json()["role"] == "admin"

        # 2. Unknown user without an app role is refused.
        with TestClient(app) as c:
            r, _ = sign_in(c, oid="oid-mallory", preferred_username="mallory@contoso.com")
            assert "isn" in error_of(r) and c.get("/api/me").status_code == 401

        # 3. Account an admin created by UPN gets linked by oid; then the UPN no longer matters.
        bob = admin.post("/api/users", json={"username": "bob@contoso.com", "role": "viewer"}).json()
        with TestClient(app) as c:
            r, _ = sign_in(c, oid="oid-bob", preferred_username="BOB@contoso.com")
            assert c.get("/api/me").status_code == 200, (r.text, c.get("/api/me").text)
            assert c.get("/api/me").json()["username"] == "bob@contoso.com"
        users = {u["username"]: u for u in admin.get("/api/users").json()}
        assert users["bob@contoso.com"]["entra_linked"]
        with TestClient(app) as c:  # a different Entra user claiming bob's UPN can't take the account
            r, _ = sign_in(c, oid="oid-imposter", preferred_username="bob@contoso.com")
            assert c.get("/api/me").status_code == 401

        # 4. Password sign-in is break-glass only (admins) while PASSWORD_LOGIN=admins.
        tmp = admin.post(f"/api/users/{bob['id']}/reset-password").json()["temporary_password"]
        with TestClient(app) as c:
            assert c.post("/api/login", json={"username": "bob@contoso.com", "password": tmp}).status_code == 403

        # 5. Attacks / bad tokens are all refused.
        cases = {
            "other tenant": dict(tid="99999999-0000-0000-0000-000000000000"),
            "wrong audience": dict(aud="someone-else"),
            "wrong issuer": dict(iss="https://evil.example/v2.0"),
            "wrong nonce": dict(nonce="replayed"),
            "bad signature": dict(_wrong_key=True),
        }
        for label, extra in cases.items():
            with TestClient(app) as c:
                r, _ = sign_in(c, oid="oid-carol", preferred_username="carol@contoso.com", roles=["Tether.Admin"], **extra)
                error_of(r)
                assert c.get("/api/me").status_code == 401, label
        with TestClient(app) as c:
            r, _ = sign_in(c, tamper_state=True, oid="oid-carol", preferred_username="carol@contoso.com", roles=["Tether.Admin"])
            assert "expired" in error_of(r)
        with TestClient(app) as c:  # callback in a browser that didn't start the flow (login CSRF)
            r, _ = sign_in(c, drop_binding=True, oid="oid-carol", preferred_username="carol@contoso.com", roles=["Tether.Admin"])
            assert "different browser" in error_of(r)
        with TestClient(app) as c:  # state is single use
            r, a = sign_in(c, oid="oid-carol", preferred_username="carol@contoso.com", roles=["Tether.Viewer"])
            assert c.get("/api/me").status_code == 200
            again = c.get(f"/api/auth/entra/callback?code={a['code']}&state={a['state']}", follow_redirects=False)
            assert "expired" in error_of(again)

        # 6. Disabling an Entra user blocks sign-in and ends their session.
        alice = {u["username"]: u for u in admin.get("/api/users").json()}["alice@contoso.com"]
        assert admin.put(f"/api/users/{alice['id']}", json={"disabled": True}).status_code == 200
        with TestClient(app) as c:
            r, _ = sign_in(c, oid="oid-alice", preferred_username="alice@contoso.com", roles=["Tether.Operator"])
            assert "disabled" in error_of(r)

        # 6b. An existing account is linked by name only to a member's UPN: not to a guest (whose name their
        #     home directory sets) and not through the unverified email claim.
        r0 = admin.post("/api/users", json={"username": "dave@contoso.com", "role": "operator"}); assert r0.status_code == 200, r0.text
        with TestClient(app) as c:
            r, _ = sign_in(c, oid="oid-guest", preferred_username="dave@contoso.com",
                           idp="https://sts.windows.net/99999999-9999-9999-9999-999999999999/")
            assert "set up" in error_of(r) or "taken" in error_of(r), error_of(r)
            r, _ = sign_in(c, oid="oid-mail", email="dave@contoso.com")
            assert error_of(r), "email claim must not link an account"
        dave = {u["username"]: u for u in admin.get("/api/users").json()}["dave@contoso.com"]
        assert not dave["entra_linked"], dave
        with TestClient(app) as c:
            r, _ = sign_in(c, oid="oid-dave", preferred_username="dave@contoso.com")
            assert r.status_code == 200 and "sso_error=" not in r.text, r.text
        assert {u["username"]: u for u in admin.get("/api/users").json()}["dave@contoso.com"]["entra_linked"]

        # 7. The callback HTML can't be turned into an open redirect or markup injection.
        with TestClient(app) as c:
            r = c.get('/api/auth/entra/callback?error=x&error_description="><script>alert(1)</script>', follow_redirects=False)
            assert "<script>" not in r.text

    assert settings.password_login == "admins"
    server.should_exit = True
    print("sso tests passed")


if __name__ == "__main__":
    main()
