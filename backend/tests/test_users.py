"""Multi-user: roles, one-time passwords, last-admin protection, viewer limits.  python tests/test_users.py"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(SECRET_KEY="u" * 40, ADMIN_PASSWORD="first-admin-pass-1", DATA_DIR=tempfile.mkdtemp(prefix="hz-users-"),
                  COOKIE_SECURE="false", REQUIRE_MFA="false", ADMIN_ALLOWED_CIDRS="")

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402


def login(c, user, pw):
    r = c.post("/api/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return c


def main():
    with TestClient(app) as admin:
        login(admin, "admin", "first-admin-pass-1")
        assert admin.get("/api/me").json()["role"] == "admin"

        r = admin.post("/api/users", json={"username": "alice", "display_name": "Alice", "role": "operator"})
        assert r.status_code == 200, r.text
        alice_pw, alice_id = r.json()["temporary_password"], r.json()["id"]
        r = admin.post("/api/users", json={"username": "vic", "role": "viewer"})
        vic_pw, vic_id = r.json()["temporary_password"], r.json()["id"]
        assert admin.post("/api/users", json={"username": "ALICE"}).status_code == 400  # taken (case-insensitive)
        assert admin.post("/api/users", json={"username": "bad name"}).status_code == 400
        assert admin.post("/api/users", json={"username": "x1", "role": "root"}).status_code == 400

        # One-time password: everything blocked until it is changed
        with TestClient(app) as a:
            login(a, "Alice", alice_pw)  # case-insensitive login
            assert a.get("/api/me").json()["must_change_password"] is True
            assert a.get("/api/conversations").json()["detail"] == "password_change_required"
            assert a.post("/api/password", json={"current": alice_pw, "new": alice_pw}).status_code == 400
            assert a.post("/api/password", json={"current": alice_pw, "new": "alice-real-pass-1"}).status_code == 200
            assert a.get("/api/conversations").status_code == 200
            # operator: can create conversations and connect commands' prerequisites, not admin things
            c = a.post("/api/conversations", json={}).json()
            assert c["created_by"] == "alice"
            assert a.put("/api/settings", json={"max_steps": 5}).status_code == 403
            assert a.get("/api/users").status_code == 403
            assert a.post("/api/mcp", json={"name": "x", "transport": "stdio", "command": "x"}).status_code == 403
            # personal MCP servers: remote https only, never a program inside Tether
            assert a.post("/api/mcp?scope=personal", json={"name": "x", "transport": "stdio", "command": "x"}).status_code == 400
            assert a.get("/api/audit").status_code == 403  # the audit log is in the admin panel

        with TestClient(app) as v:
            login(v, "vic", vic_pw)
            v.post("/api/password", json={"current": vic_pw, "new": "viewer-real-pass-1"})
            assert v.get("/api/conversations").json() == []   # sees only their own chats
            assert v.get(f"/api/conversations/{c['id']}").status_code == 404  # not alice's
            assert v.get("/api/audit").status_code == 403
            assert v.post("/api/conversations", json={}).status_code == 403  # can't run things
            assert v.post("/api/join-codes", json={}).status_code == 403
            assert v.delete(f"/api/conversations/{c['id']}").status_code == 403
        assert admin.get(f"/api/conversations/{c['id']}").status_code == 200  # admins can read any chat
        assert any(x["id"] == c["id"] for x in admin.get("/api/conversations?all=true").json())
        assert not any(x["id"] == c["id"] for x in admin.get("/api/conversations").json())

        # Last-admin protection and self-protection
        me_id = admin.get("/api/users").json()[0]["id"]
        admin_row = next(u for u in admin.get("/api/users").json() if u["username"] == "admin")
        assert admin.put(f"/api/users/{admin_row['id']}", json={"role": "operator"}).status_code == 400
        assert admin.put(f"/api/users/{admin_row['id']}", json={"disabled": True}).status_code == 400
        assert admin.delete(f"/api/users/{admin_row['id']}").status_code == 400

        # Disable signs the user out and blocks sign-in
        with TestClient(app) as a:
            login(a, "alice", "alice-real-pass-1")
            assert admin.put(f"/api/users/{alice_id}", json={"disabled": True}).json()["disabled"] is True
            assert a.get("/api/me").status_code == 401
            assert a.post("/api/login", json={"username": "alice", "password": "alice-real-pass-1"}).status_code == 403
        admin.put(f"/api/users/{alice_id}", json={"disabled": False})

        # Reset password: new one-time password, old one stops working
        tmp = admin.post(f"/api/users/{alice_id}/reset-password").json()["temporary_password"]
        with TestClient(app) as a:
            assert a.post("/api/login", json={"username": "alice", "password": "alice-real-pass-1"}).status_code == 401
            login(a, "alice", tmp)
            assert a.get("/api/me").json()["must_change_password"] is True

        # Promote, then the original admin may be demoted; delete works
        admin.put(f"/api/users/{alice_id}", json={"role": "admin"})
        assert admin.put(f"/api/users/{vic_id}", json={"role": "operator"}).json()["role"] == "operator"
        assert admin.delete(f"/api/users/{vic_id}").status_code == 200
        actions = [r["command"] for r in admin.get("/api/audit?tool=users").json().get("rows", [])] \
            if isinstance(admin.get("/api/audit?tool=users").json(), dict) else \
            [r["command"] for r in admin.get("/api/audit?tool=users").json()]
        assert any("created alice" in a for a in actions) and any("deleted vic" in a for a in actions), actions
        # Sign-in attempts are audited and throttled (per address and per account).
        rows = admin.get("/api/audit?tool=sign-in").json()
        rows = rows.get("rows", rows) if isinstance(rows, dict) else rows
        assert any(r["decision"] == "signed in" for r in rows) and any(r["decision"] == "wrong password" for r in rows)
    with TestClient(app) as attacker:
        codes = [attacker.post("/api/login", json={"username": "admin", "password": f"guess-{i}"}).status_code for i in range(12)]
        assert codes[:10] == [401] * 10 and codes[10:] == [429, 429], codes
    print("user management tests passed")


if __name__ == "__main__":
    main()
