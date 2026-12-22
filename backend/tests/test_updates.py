"""Release notifications: version order, what is accepted from GitHub, who sees it, and the on/off setting.
python -m tests.test_updates   (from backend/)

GitHub is a mock transport; nothing leaves this machine.
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(SECRET_KEY="u" * 40, ADMIN_PASSWORD="first-admin-pass-1", DATA_DIR=tempfile.mkdtemp(prefix="hz-upd-"),
                  COOKIE_SECURE="false", REQUIRE_MFA="false", ADMIN_ALLOWED_CIDRS="", HATZ_API_KEY="")

import httpx
from fastapi.testclient import TestClient

from app import db, updates
from app.main import app

ORIGIN = {"origin": "http://testserver"}
calls: list[httpx.Request] = []
answer: dict = {}


def github(req: httpx.Request) -> httpx.Response:
    calls.append(req)
    if answer.get("down"):
        raise httpx.ConnectError("no route")
    return httpx.Response(answer.get("status", 200), json=answer.get("json"))


def release(tag: str, **kw) -> dict:
    return {"tag_name": tag, "draft": False, "prerelease": False, "body": "### Added\n- things", "published_at": "2027-01-02T00:00:00Z",
            "html_url": "https://evil.example/x", **kw}


def main() -> None:
    p = updates.parse
    assert p("1.2.0-rc.1") < p("1.2.0") < p("1.2.1") < p("1.10.0") < p("2.0.0")
    assert p("") is None and p("1.2") is None and p("v1.2.3") is None

    updates._client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(github))
    updates.__version__ = "1.2.0-rc.1"

    with TestClient(app) as admin:
        r = admin.post("/api/login", json={"username": "admin", "password": "first-admin-pass-1"}, headers=ORIGIN)
        assert r.status_code == 200, r.text
        temp = admin.post("/api/users", json={"username": "olly", "role": "operator"}, headers=ORIGIN).json()["temporary_password"]
        olly = TestClient(app)
        assert olly.post("/api/login", json={"username": "olly", "password": temp}, headers=ORIGIN).status_code == 200
        assert olly.post("/api/password", json={"current": temp, "new": "olly-real-pass-1"}, headers=ORIGIN).status_code == 200

        def check() -> dict:
            st = updates.state()
            if st:
                db.set_setting("update_check_state", {**st, "checked_at": 0})
            r = admin.post("/api/admin/updates/check", headers=ORIGIN)
            assert r.status_code == 200, r.text
            return r.json()

        assert admin.get("/api/admin/updates").json()["latest"] is None
        assert not calls, "opening the page doesn't contact GitHub"

        # the final release of the pre-release that's running counts as newer; the link is ours, not GitHub's answer
        answer.update(json=release("v1.2.0"))
        u = check()
        assert u["latest"]["version"] == "1.2.0" and not u["latest"]["major"] and u["error"] is None
        assert u["latest"]["url"] == "https://github.com/dalt0n0/tether/releases/tag/v1.2.0"
        sent = calls[-1]
        assert str(sent.url) == updates.RELEASES_API and "1.2.0" not in str(sent.headers), "our version isn't sent"

        # only admins hear about it
        assert admin.get("/api/version").json()["update"] == "1.2.0"
        assert olly.get("/api/version").json()["update"] is None
        assert olly.get("/api/admin/updates").status_code == 403
        assert olly.post("/api/admin/updates/check", headers=ORIGIN).status_code == 403
        assert TestClient(app).get("/api/version").status_code == 401

        # "Check now" twice in a row asks GitHub once
        n = len(calls)
        admin.post("/api/admin/updates/check", headers=ORIGIN)
        assert len(calls) == n

        # a major version is marked; the same or an older one is not an update
        answer.update(json=release("v2.0.0"))
        assert check()["latest"]["major"] is True
        updates.__version__ = "2.0.0"
        assert admin.get("/api/version").json()["update"] is None, "the notice goes away once it's installed"
        updates.__version__ = "1.2.0"
        answer.update(json=release("v1.1.0"))
        assert check()["latest"] is None

        # a tag goes into a root command, so anything that isn't exactly vX.Y.Z is refused and the last answer kept
        answer.update(json=release("v1.3.0"))
        check()
        for bad in (release("v1.4.0; reboot"), release("v1.4.0\n"), release("1.4.0"), release("v1.4.0-rc.1"), release("v1.4.0", draft=True),
                    release("v1.4.0", prerelease=True), release("v١.4.0"), {}, ["v1.4.0"], None):
            answer.update(json=bad)
            u = check()
            assert u["error"] and u["latest"]["version"] == "1.3.0", bad

        # GitHub down or limiting: said plainly, known release kept
        answer.update(status=403, json={})
        assert "limiting" in check()["error"]
        answer.update(status=500)
        assert "500" in check()["error"]
        answer.update(status=200, down=True)
        assert "reach GitHub" in check()["error"]
        answer.update(down=False, json=release("v1.3.0", body="x" * 50_000))
        u = check()
        assert u["error"] is None and len(u["latest"]["notes"]) == updates.MAX_NOTES

        # the setting turns the scheduled check off and only takes true or false
        assert admin.put("/api/settings", json={"update_check": "no"}, headers=ORIGIN).status_code == 400
        updates.FIRST_CHECK = 0

        async def watch_once() -> int:
            db.set_setting("update_check_state", {**updates.state(), "checked_at": 0})
            before = len(calls)
            from app.agent import cfg
            t = asyncio.create_task(updates.watch(lambda: bool(cfg("update_check"))))
            await asyncio.sleep(0.3)
            t.cancel()
            return len(calls) - before

        assert admin.put("/api/settings", json={"update_check": False}, headers=ORIGIN).status_code == 200
        assert asyncio.run(watch_once()) == 0
        assert admin.put("/api/settings", json={"update_check": True}, headers=ORIGIN).status_code == 200
        assert asyncio.run(watch_once()) == 1

    print("updates: all checks passed")


if __name__ == "__main__":
    main()
