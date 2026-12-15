"""Integration test: real app + the real connect script in Windows PowerShell.

Run on Windows from backend/:  python tests/test_connect.py
Starts the app on a free port with a temporary database, creates a join code, runs the one-liner
in powershell.exe, drives commands through the console WebSocket, then ends the session.
"""
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from websockets.asyncio.client import connect

BACKEND = Path(__file__).resolve().parents[1]
PASSWORD = "test-password-" + os.urandom(4).hex()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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


def main() -> None:
    if not shutil.which("powershell.exe"):
        print("skipped: needs Windows PowerShell")
        return
    port = free_port()
    data = tempfile.mkdtemp(prefix="hz-itest-")
    env = {**os.environ, "SECRET_KEY": "k" * 40, "ADMIN_PASSWORD": PASSWORD, "DATA_DIR": data,
           "ALLOW_INSECURE_AGENT": "true", "COOKIE_SECURE": "false", "REQUIRE_ELEVATION": "false",
           "HATZ_API_KEY": "unused", "PUBLIC_URL": ""}
    app = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)], cwd=BACKEND, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(40):
            try:
                httpx.get(base + "/api/health")
                break
            except httpx.HTTPError:
                time.sleep(0.25)
        asyncio.run(scenario(base))
        print("connect integration test passed")
    finally:
        app.terminate()
        app.wait(10)
        shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    main()
