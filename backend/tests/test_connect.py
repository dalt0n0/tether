"""Integration test: real app + the real connect script in Windows PowerShell.

Run on Windows from backend/:  python tests/test_connect.py
Starts the app on a free port with a temporary database, creates a join code, runs the one-liner
in powershell.exe, drives commands through the console WebSocket, then ends the session.
"""
import asyncio
import contextlib
import faulthandler
import json
import os
import random
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

BACKEND = Path(__file__).resolve().parents[1]
PASSWORD = "test-password-" + os.urandom(4).hex()


def free_port() -> int:
    """Below the ports Windows gives to outgoing connections, so nothing takes it while the app restarts."""
    while True:
        port = random.randint(20000, 40000)
        with socket.socket() as s, contextlib.suppress(OSError):
            s.bind(("127.0.0.1", port))
            return port


def check_blocked() -> None:
    """A page that isn't Tether's script (a web filter's, say) is never run, in either PowerShell."""
    os.environ.update(SECRET_KEY="k" * 40, DATA_DIR=tempfile.mkdtemp(prefix="hz-itest-"))
    sys.path.insert(0, str(BACKEND))
    from app.main import connect_command
    pages = {"/html": ("text/html", "<!DOCTYPE html><html><title>Blocked</title>\n<script>x</script></html>"),
             "/xml": ("application/xml", "<html><body>Write-Output RAN</body></html>"),
             "/script": ("text/plain", "Write-Output RAN"),
             "/tether": ("text/plain; charset=utf-8", "# Tether remote session.\nWrite-Output RAN")}

    class Page(BaseHTTPRequestHandler):
        def do_GET(self):
            kind, body = pages.get(self.path, ("text/plain", "This connect code is invalid"))
            self.send_response(200 if self.path in pages else 404)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    procs = {(shell, path): subprocess.Popen(
        [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
         connect_command(f"http://127.0.0.1:{srv.server_port}{path}")],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for shell in ("powershell.exe", "pwsh.exe") if shutil.which(shell) for path in (*pages, "/spent-code")}
    for (shell, path), proc in procs.items():
        out = proc.communicate(timeout=60)[0].decode(errors="replace")
        if path == "/tether":
            assert out.strip() == "RAN", (shell, path, out)
        elif path == "/spent-code":
            assert "code is invalid" in out and "RAN" not in out, (shell, path, out)
        else:
            assert out.strip().startswith("Not from Tether") and "RAN" not in out, (shell, path, out)
    srv.shutdown()


@contextlib.contextmanager
def app_running():
    """The real app on a free port with its own database: (address, restart)."""
    port = free_port()
    data = tempfile.mkdtemp(prefix="hz-itest-")
    env = {**os.environ, "SECRET_KEY": "k" * 40, "ADMIN_PASSWORD": PASSWORD, "DATA_DIR": data,
           "ALLOW_INSECURE_AGENT": "true", "COOKIE_SECURE": "false", "REQUIRE_ELEVATION": "false",
           "HATZ_API_KEY": "unused", "PUBLIC_URL": ""}
    base = f"http://127.0.0.1:{port}"
    app = None

    def start() -> None:
        nonlocal app
        app = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)], cwd=BACKEND, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)  # so only it gets the Ctrl+Break
        for _ in range(80):
            try:
                httpx.get(base + "/api/health", timeout=2)
                return
            except httpx.HTTPError:
                time.sleep(0.25)
        raise AssertionError("the app did not start")

    def stop(kill: bool = True) -> None:
        if kill:
            app.kill()  # like a crash or a power cut
        else:
            app.send_signal(signal.CTRL_BREAK_EVENT)  # a normal shutdown, as in an update
        app.wait(20)

    def restart(kill: bool) -> None:
        stop(kill)
        time.sleep(3)  # long enough for the first try to fail
        start()

    try:
        start()
        yield base, restart
    finally:
        stop()
        shutil.rmtree(data, ignore_errors=True)


async def scenario(base: str) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=30) as c:
        (await c.post("/api/login", json={"username": "admin", "password": PASSWORD})).raise_for_status()
        await c.get("/api/me")
        j = (await c.post("/api/join-codes", json={"label": "itest"})).json()
        log = tempfile.TemporaryFile()
        proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", j["command"]],
                                stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(60):
                live = (await c.get("/api/sessions")).json()
                if live:
                    break
                await asyncio.sleep(0.5)
            assert live and live[0]["name"] == "itest", live
            hid = live[0]["host_id"]
            assert (await c.get(f"/c/{j['code']}")).status_code == 404, "join code reused"

            cookie = {"Cookie": f"hz_session={c.cookies['hz_session']}"}
            try:
                async with connect(base.replace("http", "ws") + f"/ws/console/{hid}", origin="https://evil.example",
                                   additional_headers=cookie) as ws:
                    await ws.recv()
                raise AssertionError("cross-origin socket accepted")
            except AssertionError:
                raise
            except Exception:
                pass

            async with connect(base.replace("http", "ws") + f"/ws/console/{hid}", origin=base,
                               additional_headers=cookie) as ws:
                assert json.loads(await ws.recv())["state"] == "connected"

                async def run(cmd):
                    await ws.send(json.dumps({"type": "exec", "command": cmd}))
                    while True:
                        m = json.loads(await ws.recv())
                        if m["type"] == "result":
                            return m

                r = await run("$x = 41; $x + 1")
                assert "42" in r["output"] and r["ok"], r
                r = await run("$x * 2")
                assert "82" in r["output"], r  # state persists
                r = await run("Get-Item C:\\does-not-exist-hz")
                assert not r["ok"] and r["error_count"] >= 1 and "does-not-exist-hz" in r["output"], r
                r = await run("Get-Item C:\\does-not-exist-hz -ErrorAction SilentlyContinue; 'quiet'")
                assert r["ok"] and "quiet" in r["output"], r
                r = await run("throw 'boom'")
                assert "boom" in r["output"] and not r["ok"], r
                r = await run("'multi'\n'line' | ForEach-Object { $_.ToUpper() }")
                assert "LINE" in r["output"], r
                r = await run("cmd /c exit 3")
                assert r["exit_code"] == 3 and not r["ok"], r
                await ws.send(json.dumps({"type": "exec", "command": "Start-Sleep 60"}))
                await asyncio.sleep(1.5)
                await ws.send(json.dumps({"type": "cancel"}))
                while True:
                    m = json.loads(await ws.recv())
                    if m["type"] == "result":
                        break
                assert m["cancelled"], m
                r = await run("$x")
                assert "41" in r["output"], r

            (await c.post(f"/api/hosts/{hid}/disconnect")).raise_for_status()
            proc.wait(timeout=15)
            assert not (await c.get("/api/sessions")).json()
        finally:
            if proc.poll() is None:
                proc.kill()
            log.seek(0)
            out = log.read().decode(errors="replace")
        assert "session ended" in out, out


async def persistent(base: str, shell: str, restart, kill: bool) -> None:
    """A persistent window outlives a Tether restart with its PowerShell state, and ends when told to."""
    async with httpx.AsyncClient(base_url=base, timeout=30) as c:
        (await c.post("/api/login", json={"username": "admin", "password": PASSWORD})).raise_for_status()
        (await c.put("/api/settings", json={"allow_persistent_sessions": True})).raise_for_status()
        await c.get("/api/me")
        j = (await c.post("/api/join-codes", json={"idle_minutes": 60})).json()
        log = tempfile.TemporaryFile()
        proc = subprocess.Popen([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", j["command"]],
                                stdout=log, stderr=subprocess.STDOUT)

        async def live(want: bool = True, seconds: int = 45) -> dict:
            for _ in range(seconds * 4):
                try:
                    rows = (await c.get("/api/sessions")).json()
                    if bool(rows) == want:
                        return rows[0] if rows else {}
                except httpx.HTTPError:
                    pass  # restarting
                await asyncio.sleep(0.25)
            raise AssertionError(f"session open: expected {want}")

        async def run(hid: int, cmd: str, during=None) -> dict:
            async with connect(base.replace("http", "ws") + f"/ws/console/{hid}", origin=base,
                               additional_headers={"Cookie": f"hz_session={c.cookies['hz_session']}"}) as ws:
                await ws.recv()
                await ws.send(json.dumps({"type": "exec", "command": cmd}))
                if during:  # with the console still open: closing it would cancel the command
                    await asyncio.sleep(1.5)
                    during()
                    return {}
                while True:
                    m = json.loads(await ws.recv())
                    if m["type"] == "result":
                        return m

        try:
            s = await live()
            hid = s["host_id"]
            assert s["idle_minutes"] == 60, s
            (await c.put(f"/api/hosts/{hid}/session-limit", json={"idle_minutes": 0})).raise_for_status()
            r = await run(hid, "$kept = 'still here'; $PID")
            pid = r["output"].strip()
            marker = Path(tempfile.gettempdir()) / f"tether-itest-{os.urandom(4).hex()}"
            # Lost in the middle of a command: the command stops, the window comes back.
            began = time.time()
            with contextlib.suppress(ConnectionClosed):
                await run(hid, f"Start-Sleep 12; Set-Content '{marker}' x", during=lambda: restart(kill))
            s = await live()
            assert s["idle_closes_at"] is None, s
            r = await run(hid, '"$PID $kept"')
            assert r["output"].strip() == f"{pid} still here", r
            await asyncio.sleep(max(0, 14 - (time.time() - began)))
            assert not marker.exists(), "the interrupted command carried on"
            (await c.post(f"/api/hosts/{hid}/disconnect")).raise_for_status()
            proc.wait(timeout=15)
            assert not (await c.get("/api/sessions/waiting")).json()
        finally:
            if proc.poll() is None:
                proc.kill()
            log.seek(0)
            out = log.read().decode(errors="replace")
            print(f"--- {shell}\n{out}" if "-v" in sys.argv else "", end="")
        for text in ("60 min idle", "stays open until", "Connection lost", "Connected again", "session ended (closed by server"):
            assert text in out, (text, out)


def persistent_run(shell: str, kill: bool) -> None:
    with app_running() as (base, restart):
        asyncio.run(persistent(base, shell, restart, kill))


def main() -> None:
    if not shutil.which("powershell.exe"):
        print("skipped: needs Windows PowerShell")
        return
    faulthandler.dump_traceback_later(90, exit=True)
    check_blocked()

    def basics() -> None:
        with app_running() as (base, _):
            asyncio.run(scenario(base))

    # Each on its own copy of the app, at the same time.
    with ThreadPoolExecutor() as pool:
        for f in [pool.submit(basics), *(
                pool.submit(persistent_run, sh, sh == "powershell.exe") for sh in ("powershell.exe", "pwsh.exe") if shutil.which(sh))]:
            f.result()
    print("connect integration test passed")


if __name__ == "__main__":
    main()
