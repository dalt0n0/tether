"""Backups: what is in one, who can open it, which are kept, and a full restore with the real command.
python -m tests.test_backup   (from backend/)
"""
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
DATA, OUT = Path(tempfile.mkdtemp(prefix="hz-bak-")), Path(tempfile.mkdtemp(prefix="hz-out-"))
ENV = dict(SECRET_KEY="b" * 40, ADMIN_PASSWORD="first-admin-pass-1", DATA_DIR=str(DATA), BACKUP_DIR=str(OUT),
           COOKIE_SECURE="false", REQUIRE_MFA="false", ADMIN_ALLOWED_CIDRS="", HATZ_API_KEY="")
os.environ.update(ENV)

from fastapi.testclient import TestClient

from app import backup, db
from app.main import app
from app.security import decrypt, encrypt

ORIGIN = {"origin": "http://testserver"}
DAY = backup.DAY


def cli(*args: str, stdin: bytes | None = None, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-X", "utf8", "-m", "app.backup", *args], cwd=BACKEND, capture_output=True,
                          input=stdin if stdin is not None else b"", env={**os.environ, **ENV, **env}, timeout=60)


def title(path: Path) -> str:
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT title FROM conversations").fetchone()[0]
    finally:
        c.close()  # Windows can't rename an open file


def refused(fn, *words: str) -> None:
    try:
        fn()
    except backup.BackupError as e:
        assert all(w in str(e) for w in words), e
    else:
        raise AssertionError("should have been refused")


def unseal(blob: bytes) -> bytes:
    return b"".join(backup._open(io.BytesIO(blob))[1])


def file_format() -> None:
    C = backup.CHUNK
    for size in (0, 1, C - 1, C, C + 1, 3 * C + 17):
        for data in (os.urandom(size), bytes(size)):  # incompressible, and very compressible
            out = io.BytesIO()
            backup._seal(io.BytesIO(data), out)
            assert unseal(out.getvalue()) == data, size
    data, out = os.urandom(3 * C), io.BytesIO()
    backup._seal(io.BytesIO(data), out)
    blob = out.getvalue()
    start = 12 + int.from_bytes(blob[8:12], "big")
    piece = C + backup.TAG
    body = blob[start:]
    flip = lambda i: blob[:i] + bytes([blob[i] ^ 1]) + blob[i + 1:]  # noqa: E731
    bad = {"a changed byte": flip(start + 5), "a changed tag": flip(len(blob) - 1), "cut inside a piece": blob[:-100],
           "cut between pieces": blob[:start + 2 * piece], "header only": blob[:start], "something added": blob + b"x",
           "pieces swapped": blob[:start] + body[piece:2 * piece] + body[:piece] + body[2 * piece:],
           "another date": blob.replace(b'"created_at": 1', b'"created_at": 2', 1)}
    for what, b in bad.items():
        assert b != blob, what
        refused(lambda: unseal(b), "damaged")
    for junk in (b"", b"hello", blob[:10], b"TETHERB1" + b"\xff" * 50, b"TETHERB1\0\0\0\2{}"):
        refused(lambda: unseal(junk))


def which_are_kept() -> None:
    now = 1_800_000_000.0
    b = lambda age: {"name": f"{age:09.3f}", "created_at": now - age * DAY}  # noqa: E731
    daily = [b(i) for i in range(30)]
    assert len(backup.keep(daily, 14, now)) == 14
    assert backup.keep(daily, 14, now) == {x["name"] for x in daily[:14]}
    # clicking "Back up now" all day long doesn't push out the older days
    many = [b(i / 100) for i in range(40)] + [b(i) for i in range(2, 20)]
    kept = backup.keep(many, 14, now)
    assert {x["name"] for x in many[:40]} <= kept and b(10)["name"] in kept
    # when backups stopped long ago, the old ones stay
    assert len(backup.keep([b(i) for i in range(100, 120)], 14, now)) == 14

    at2 = now // DAY * DAY + 7200
    assert backup.due(at2, 120, {}) and not backup.due(at2 + 60, 120, {"ok_at": at2, "tried_at": at2})
    assert not backup.due(at2 - 60, 120, {"ok_at": at2 - DAY + 5, "tried_at": at2 - DAY + 5})
    assert backup.due(at2 + 9 * 3600, 120, {"ok_at": at2 - DAY, "tried_at": at2 - DAY}), "missed while off"
    assert not backup.due(at2 + 60, 120, {"ok_at": at2 - DAY, "tried_at": at2}), "a failure isn't repeated at once"
    assert backup.due(at2 + 3600, 120, {"ok_at": at2 - DAY, "tried_at": at2})


def over_http() -> bytes:
    """Returns the backup that the restore test uses."""
    with TestClient(app) as admin:
        assert admin.post("/api/login", json={"username": "admin", "password": "first-admin-pass-1"}, headers=ORIGIN).status_code == 200
        temp = admin.post("/api/users", json={"username": "olly", "role": "operator"}, headers=ORIGIN).json()["temporary_password"]
        olly = TestClient(app)
        olly.post("/api/login", json={"username": "olly", "password": temp}, headers=ORIGIN)
        olly.post("/api/password", json={"current": temp, "new": "olly-real-pass-1"}, headers=ORIGIN)
        db.set_setting("canary", encrypt("a provider key"))
        db.ex("INSERT INTO conversations(title,model,mode,created_at,updated_at) VALUES('CANARY-CHAT','m','approve',1,1)")
        db.ex("INSERT INTO resume_keys VALUES(1,'h','admin',1,1)")

        for call in (olly.get, olly.post):
            assert call("/api/admin/backups", headers=ORIGIN).status_code == 403
        b = admin.get("/api/admin/backups").json()
        assert b["enabled"] and b["available"] and b["backups"] == [] and b["last_ok"] is None and b["problem"] is None
        assert b["same_disk"] is True

        # a backup while other people keep writing
        stop = threading.Event()
        def busy() -> None:
            while not stop.is_set():
                db.ex("INSERT INTO audit(ts,username,tool,command,decision,ok,duration_ms) VALUES(1,'x','t','c','d',1,0)")
        t = threading.Thread(target=busy)
        t.start()
        r = admin.post("/api/admin/backups", headers=ORIGIN)
        stop.set()
        t.join()
        assert r.status_code == 200, r.text
        b = r.json()
        name = b["backups"][0]["name"]
        assert len(b["backups"]) == 1 and b["last_ok"] and b["problem"] is None and backup.NAME.fullmatch(name)
        assert [p.name for p in OUT.iterdir()] == [name], "nothing unfinished left behind"
        assert not [p for p in DATA.iterdir() if p.name.startswith(".")], "no readable copy left behind"

        r = admin.get(f"/api/admin/backups/{name}")
        blob = r.content
        assert r.status_code == 200 and blob == (OUT / name).read_bytes() and name in r.headers["content-disposition"]
        assert b"CANARY" not in blob and b"SQLite" not in blob, "readable without the key"
        assert olly.get(f"/api/admin/backups/{name}").status_code == 403
        assert TestClient(app).get(f"/api/admin/backups/{name}").status_code == 401
        (OUT / "notes.txt").write_text("private")
        (OUT / "tether-ffffff-20200101T000000Z-1.0.0.tbk").write_text("another Tether's")
        for other in ("notes.txt", "tether-ffffff-20200101T000000Z-1.0.0.tbk", "..%2ftether.db", "%2e%2e%2ftether.db"):
            r = admin.get(f"/api/admin/backups/{other}")
            assert b"private" not in r.content and b"another" not in r.content and b"SQLite" not in r.content, other
        said = [a["command"] for a in admin.get("/api/audit?tool=admin").json()]
        assert f"made a backup: {name}" in said and f"downloaded a backup: {name}" in said

        # what's inside: everything except the sign-ins
        raw = DATA.parent / f"{DATA.name}-open.db"
        raw.write_bytes(unseal(blob))
        c = sqlite3.connect(raw)
        assert c.execute("SELECT title FROM conversations").fetchall() == [("CANARY-CHAT",)]
        assert all(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone() == (0,) for t in backup.SIGN_INS)
        c.close()
        token = db.one("SELECT token FROM sessions LIMIT 1")["token"]
        assert token.encode() not in raw.read_bytes(), "a deleted sign-in is still in the file"
        raw.unlink()

        # settings are checked
        for k, bad in (("backup_minute", 1440), ("backup_minute", "2"), ("backup_keep_days", 0), ("backup_enabled", 1)):
            assert admin.put("/api/settings", json={k: bad}, headers=ORIGIN).status_code == 400, k
        assert admin.put("/api/settings", json={"backup_keep_days": 2}, headers=ORIGIN).status_code == 200

        # old ones go; other files and another Tether's backups stay
        mine = db.get_setting("backup_id")
        for day in range(1, 6):
            (OUT / f"tether-{mine}-2020010{day}T000000Z-1.0.0.tbk").write_text("old")
        assert admin.post("/api/admin/backups", headers=ORIGIN).status_code == 200
        left = sorted(p.name for p in OUT.iterdir())
        assert sum(mine in n for n in left) == 3, left  # both of today, and the newest older day
        assert "notes.txt" in left and "tether-ffffff-20200101T000000Z-1.0.0.tbk" in left

        # a failure says why, and admins (only) are told in the sidebar
        real, backup.settings.backup_dir = backup.settings.backup_dir, OUT / "gone"
        r = admin.post("/api/admin/backups", headers=ORIGIN)
        assert r.status_code == 500 and "Couldn't write the backup" in r.json()["detail"], r.text
        assert admin.get("/api/version").json()["backup_failed"] is True and olly.get("/api/version").json()["backup_failed"] is False
        backup.settings.backup_dir = real
        usage = backup.shutil.disk_usage
        backup.shutil.disk_usage = lambda p: usage(p)._replace(free=1000)
        refused(backup.make, "Not enough free space")
        backup.shutil.disk_usage = usage
        sealing = backup._seal  # the disk returns something else than was written
        backup._seal = lambda s, o: sealing(s, o) and "0" * 64
        refused(backup.make, "read back")
        backup._seal = sealing
        assert not [p for p in OUT.iterdir() if p.name.startswith(".")]
        backup.make()
        assert admin.get("/api/version").json()["backup_failed"] is False

        # restoring is refused while Tether runs
        r = cli("restore", name, "--yes")
        assert r.returncode == 1 and b"still running" in r.stderr, r
        assert cli("verify", name).returncode == 0, "checking one is fine"
        r = cli("now")
        assert r.returncode == 0 and b"tether-" in r.stdout, r
        db.ex("UPDATE conversations SET title='CHANGED-LATER'")
        return blob


def full_restore(blob: bytes) -> None:
    db.conn().close()
    db._conn = None
    first = next(p for p in sorted(OUT.iterdir()) if p.is_file() and p.read_bytes() == blob).name

    r = cli("restore", first)
    assert r.returncode == 1 and b"--yes" in r.stderr and b"2 users, 1 chats" in r.stdout, r
    r = cli("restore", first, "--yes", SECRET_KEY="x" * 40)
    assert r.returncode == 1 and b"different SECRET_KEY" in r.stderr, r
    r = cli("restore", "-", "--yes", stdin=blob[:-50])
    assert r.returncode == 1 and b"damaged" in r.stderr, r
    assert cli("restore", "no-such-file", "--yes").returncode == 1
    assert title(DATA / "tether.db") == "CHANGED-LATER"
    assert not list(DATA.glob("*before-restore*")) and not list(DATA.glob(".restore*")), "refusals change nothing"

    r = cli("restore", first, "--yes")
    assert r.returncode == 0 and b"Restored" in r.stdout, r
    aside = list(DATA.glob("tether.db.before-restore-*"))
    assert len(aside) == 1 and title(aside[0]) == "CHANGED-LATER"
    with TestClient(app) as c:  # starts on the restored database: old passwords work, old sign-ins don't, secrets open
        assert c.post("/api/login", json={"username": "olly", "password": "olly-real-pass-1"}, headers=ORIGIN).status_code == 200
        assert db.one("SELECT title FROM conversations")["title"] == "CANARY-CHAT"
        assert decrypt(db.get_setting("canary")) == "a provider key"
        assert db.one("SELECT COUNT(*) AS n FROM sessions")["n"] == 1
    db.conn().close()
    db._conn = None

    # a new machine: no database yet, the file comes from stdin
    fresh = Path(tempfile.mkdtemp(prefix="hz-new-"))
    r = cli("restore", "-", "--yes", stdin=blob, DATA_DIR=str(fresh))
    assert r.returncode == 0 and [p.name for p in fresh.iterdir()] == ["tether.db"], r

    # a database too damaged to open is set aside too
    (fresh / "tether.db").write_bytes(b"garbage" * 1000)
    r = cli("restore", first, "--yes", DATA_DIR=str(fresh))
    assert r.returncode == 0 and len(list(fresh.glob("*before-restore*"))) == 1, r

    # a backup from a newer Tether waits for that version
    was, backup.__version__ = backup.__version__, "99.0.0"
    out = io.BytesIO()
    backup._seal(io.BytesIO((fresh / "tether.db").read_bytes()), out)
    backup.__version__ = was
    r = cli("restore", "-", "--yes", stdin=out.getvalue(), DATA_DIR=str(fresh))
    assert r.returncode == 1 and b"99.0.0 or newer first" in r.stderr, r
    out = io.BytesIO()
    backup._seal(io.BytesIO(b"not a database" * 100), out)
    r = cli("restore", "-", "--yes", stdin=out.getvalue(), DATA_DIR=str(fresh))
    assert r.returncode == 1 and b"readable Tether database" in r.stderr, r


if __name__ == "__main__":
    file_format()
    which_are_kept()
    full_restore(over_http())
    print("backup: all ok")
