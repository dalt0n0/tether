"""Session timeouts and persistent sessions: python tests/test_sessions.py (from backend/).

Covers what an engineer may pick, changing it on an open session, coming back after a lost connection, and every way
a resume key stops working. test_connect.py runs the same with the real script in Windows PowerShell.
"""
import faulthandler
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

os.environ.update(SECRET_KEY="k" * 40, DATA_DIR=tempfile.mkdtemp(prefix="hz-sess-"), ADMIN_PASSWORD="test-password-123",
                  ALLOW_INSECURE_AGENT="true", COOKIE_SECURE="false", REQUIRE_MFA="false", HATZ_API_KEY="unused",
                  PUBLIC_URL="", ADMIN_ALLOWED_CIDRS="", REMOTE_IDLE_MINUTES="30", SESSION_MAX_HOURS="8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.testclient import TestClient  # noqa: E402

from app import db, remote as R  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_password  # noqa: E402

INFO = {"ComputerName": "SRV1", "Domain": "corp.example", "User": "corp\\op", "Elevated": True}
HOUR = 3600


def join(c, **body) -> dict:
    r = c.post("/api/join-codes", json=body)
    r.raise_for_status()
    return r.json()


def token(c, code: str) -> str:
    script = c.get(f"/c/{code}").text
    assert "__" not in script.split("$RequireElevation")[0], script[:600]  # every placeholder is filled in
    return script.split("$Token = '")[1].split("'")[0]


class Agent:
    """A server's window, as Tether sees it."""

    def __init__(self, c, hello: dict, info: dict | None = None):
        self.cm = c.websocket_connect("/ws/agent")
        self.ws = self.cm.__enter__()
        self.ws.send_text(json.dumps({"type": "hello", "info": info or INFO, **hello}))
        self.first = json.loads(self.ws.receive_text())

    def recv(self) -> dict:
        return json.loads(self.ws.receive_text())

    def leave(self, code: int) -> None:
        self.ws.close(code)
        self.cm.__exit__(None, None, None)
        time.sleep(0.2)


def login(c, name: str) -> None:
    c.post("/api/login", json={"username": name, "password": "test-password-123"}).raise_for_status()


def connect(c, **body) -> Agent:
    a = Agent(c, {"token": token(c, join(c, **body)["code"])})
    assert a.first["type"] == "welcome", a.first
    return a


def refused(c, key: str, info: dict | None = None) -> None:
    a = Agent(c, {"resume": key}, info)
    assert a.first["type"] == "bye" and not a.first.get("again"), a.first
    a.leave(1000)


def checks(admin: TestClient) -> None:
    op = TestClient(app, base_url="http://localhost")
    op.portal = admin.portal  # one event loop, as in the real app
    uid = db.ex("INSERT INTO users(username,pw_hash,role,created_at) VALUES('op',?,'operator',?)",
                (hash_password("test-password-123"), time.time()))
    login(admin, "admin")
    login(op, "op")
    live = lambda: op.get("/api/sessions").json()
    waiting = lambda: op.get("/api/sessions/waiting").json()
    reap = lambda: admin.portal.call(R.remote.reap_once)

    # ---- the timeout ----
    assert op.get("/api/session-limits").json() == {"idle_minutes": 30, "max_hours": 8, "persistent": False}
    assert join(op)["idle_minutes"] == 30 and join(op, idle_minutes=120)["idle_minutes"] == 120
    for bad in (-1, 1, 4, 481, 10**9):
        assert op.post("/api/join-codes", json={"idle_minutes": bad}).status_code == 400, bad
    r = op.post("/api/join-codes", json={"idle_minutes": 0})
    assert r.status_code == 400 and "turned off" in r.text, r.text

    a = connect(op, idle_minutes=120)
    assert a.first["idle_timeout_minutes"] == 120 and "resume" not in a.first
    s = live()[0]
    hid = s["host_id"]
    assert 119 * 60 < s["idle_closes_at"] - s["now"] <= 7200 and 7.9 * HOUR < s["max_closes_at"] - s["now"] <= 8 * HOUR, s
    limit = lambda n, c=op: c.put(f"/api/hosts/{hid}/session-limit", json={"idle_minutes": n})
    assert limit(60).status_code == 200 and a.recv() == {"type": "limits", "idle_timeout_minutes": 60, "resume": None}
    assert live()[0]["idle_minutes"] == 60
    assert limit(0).status_code == 400 and limit(2).status_code == 400
    assert limit(30, admin).status_code == 404  # only the owner
    R.remote.sessions[hid].last_used -= 59 * 60
    reap()
    assert live()
    R.remote.sessions[hid].last_used -= 2 * 60
    reap()
    assert not live() and "idle for 60" in a.recv()["reason"]
    a.leave(1000)
    a = connect(op, idle_minutes=480)
    R.remote.sessions[hid].timed_from -= 8 * HOUR + 1
    reap()
    assert not live() and "maximum session length (8 h)" in a.recv()["reason"] and not waiting()
    a.leave(1000)

    # ---- the admin's settings ----
    put = lambda c=admin, **b: c.put("/api/settings", json=b)
    assert put(op, allow_persistent_sessions=True).status_code == 403
    for bad in ({"allow_persistent_sessions": 1}, {"session_idle_minutes": 4}, {"session_max_hours": 0},
                {"session_max_hours": 169}, {"session_idle_minutes": True}, {"session_max_hours": "8"}):
        assert put(**bad).status_code == 400, bad
    put(session_idle_minutes=600, session_max_hours=4, allow_persistent_sessions=True).raise_for_status()
    assert op.get("/api/session-limits").json() == {"idle_minutes": 240, "max_hours": 4, "persistent": True}

    # ---- persistent: no limits, comes back after a lost connection or a restart ----
    a = connect(op, idle_minutes=0)
    key = a.first["resume"]
    assert a.first["idle_timeout_minutes"] == 0 and len(key) >= 43
    assert key not in json.dumps(db.q("SELECT * FROM resume_keys")), "only the hash is stored"
    s = live()[0]
    assert s["idle_closes_at"] is None and s["max_closes_at"] is None and key not in json.dumps(s), s
    sess = R.remote.sessions[hid]
    sess.last_used -= 90 * HOUR
    sess.connected_at -= 90 * HOUR
    db.ex("UPDATE resume_keys SET started_at=started_at-?", (90 * HOUR,))
    reap()
    assert live() and not waiting()
    a.leave(1006)
    assert not live() and waiting()[0]["name"] == "SRV1", waiting()
    err = admin.portal.call(R.remote.run, hid, "hostname")
    assert "reconnects by itself" in err.output and not err.ok
    assert [x["name"] for x in admin.get("/api/admin/sessions").json() if x.get("waiting")] == ["SRV1"]
    assert admin.get("/api/sessions/waiting").json() == []  # not theirs
    refused(op, "x" * 43)
    refused(op, key, {**INFO, "ComputerName": "SRV2"})  # another computer can't use it
    assert not db.one("SELECT id FROM hosts WHERE name='SRV2'") and waiting()
    a = Agent(op, {"resume": key})
    assert a.first["type"] == "welcome" and "resume" not in a.first, a.first
    assert live()[0]["now"] - live()[0]["connected_at"] > 89 * HOUR and not waiting()

    # A half-open connection is replaced by the window's new one, and the key still works.
    b = Agent(op, {"resume": key})
    assert b.first["type"] == "welcome" and a.recv()["type"] == "bye"
    a.leave(1000)
    assert live() and R.remote.returning(hid)

    # A connection lost in the middle of a command: said plainly, with what to do next.
    run = admin.portal.start_task_soon(R.remote.run, hid, "Install-Thing")
    assert b.recv()["type"] == "exec"
    b.leave(1006)
    res = run.result(10)
    assert not res.ok and "check what the command did" in res.output, res

    # Tether restarts: windows are told to come back, and the key outlives the process (it is in the database).
    a = Agent(op, {"resume": key})
    admin.portal.call(R.remote.close_all)
    assert a.recv() == {"type": "bye", "reason": "Tether is shutting down", "again": True}
    a.leave(1000)
    assert waiting()
    a = Agent(op, {"resume": key})
    assert a.first["type"] == "welcome"

    # ---- every way it ends for good ----
    def again() -> tuple[Agent, str]:
        x = connect(op, idle_minutes=0)
        return x, x.first["resume"]

    op.post(f"/api/hosts/{hid}/disconnect").raise_for_status()  # ended in Tether
    assert a.recv()["again"] is False
    a.leave(1000)
    refused(op, key)
    a, key = again()
    a.leave(1000)  # Ctrl+C on the server
    assert not waiting()
    refused(op, key)
    a, key = again()
    a.leave(1006)
    op.post(f"/api/hosts/{hid}/disconnect").raise_for_status()  # ended while it was away
    assert not waiting()
    refused(op, key)
    a, key = again()
    b = connect(op)  # a newer window on the same server
    assert a.recv()["again"] is False
    a.leave(1000)
    assert live() and not R.remote.returning(hid)
    refused(op, key)
    assert live()
    b.leave(1000)
    a, key = again()
    a.leave(1006)
    db.ex("UPDATE resume_keys SET last_seen=last_seen-?", (R.RESUME_DAYS * 86400,))  # away too long
    assert not waiting()
    refused(op, key)
    reap()
    assert not db.q("SELECT * FROM resume_keys")
    for change, back in (({"disabled": True}, {"disabled": False}), ({"role": "viewer"}, {"role": "operator"})):
        for code in (None, 1006):  # connected, and away
            a, key = again()
            if code:
                a.leave(code)
            admin.put(f"/api/users/{uid}", json=change).raise_for_status()
            if not code:
                assert a.recv()["again"] is False
                a.leave(1000)
            refused(op, key)
            admin.put(f"/api/users/{uid}", json=back).raise_for_status()
            refused(op, key)  # and it stays revoked
            login(op, "op")
    a, key = again()
    db.ex("UPDATE users SET role='viewer' WHERE id=?", (uid,))  # as a sign-in with Entra would
    reap()
    assert "may no longer" in a.recv()["reason"]
    a.leave(1000)
    db.ex("UPDATE users SET role='operator' WHERE id=?", (uid,))

    # ---- switching between the two ----
    a = connect(op)
    assert limit(0).status_code == 200
    m = a.recv()
    key = m["resume"]
    assert m["idle_timeout_minutes"] == 0 and key
    R.remote.sessions[hid].timed_from -= 90 * HOUR
    assert limit(60).status_code == 200 and a.recv()["resume"] is None
    reap()
    assert live()[0]["max_closes_at"] - time.time() > 3.9 * HOUR  # counts from now, so it doesn't close at once
    a.leave(1006)
    assert not waiting() and limit(60).status_code == 409
    refused(op, key)

    # An admin turns the feature off: open ones get the normal limits, absent ones can't return.
    a, key = again()
    code = join(op, idle_minutes=0)["code"]
    put(allow_persistent_sessions=False).raise_for_status()
    reap()
    assert a.recv() == {"type": "limits", "idle_timeout_minutes": 240, "resume": None}
    a.leave(1006)
    refused(op, key)
    a = Agent(op, {"token": token(op, code)})  # a command made before that
    assert a.first["idle_timeout_minutes"] == 240 and "resume" not in a.first
    a.leave(1000)

    log = [r["command"] for r in db.q("SELECT command FROM audit WHERE tool='session' ORDER BY id")]
    for what in ("session started", "session lost its connection", "session reconnected", "session ended",
                 "session timeout: 60 minutes", "session timeout: none, stays open until ended"):
        assert what in log, (what, set(log))


def main() -> None:
    faulthandler.dump_traceback_later(60, exit=True)  # a message that never comes would wait forever
    with TestClient(app, base_url="http://localhost") as admin:
        try:
            checks(admin)
        except BaseException:  # leaving the block would wait for windows the failed check left open
            traceback.print_exc()
            os._exit(1)
    print("session tests passed")


if __name__ == "__main__":
    main()
