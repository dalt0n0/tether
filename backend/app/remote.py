"""Ephemeral connect-back sessions.

A server joins by running a one-line command in an elevated PowerShell window:
    irm https://<public host>/c/<join code> | iex

1. The join code (128-bit, single use, short-lived, created by a signed-in engineer) is exchanged
   for the connect script with a fresh single-use session token (256-bit) baked in.
2. The script opens an outbound WebSocket over TLS to /ws/agent and presents the token. No inbound
   ports, no stored credentials on either side.
3. Commands run in a PowerShell runspace inside that window, so state persists for the session.
4. The session ends after the idle timeout, at the maximum lifetime, when the window is closed,
   on Ctrl+C, or when an engineer ends it. Tokens are never reusable.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import asdict, dataclass

from fastapi import WebSocket

from . import db
from .settings import settings

MAX_OUTPUT = 200_000


@dataclass
class ExecResult:
    output: str
    ok: bool
    error_count: int = 0
    exit_code: int | None = None
    duration_ms: int = 0
    timed_out: bool = False
    cancelled: bool = False
    note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)

    def for_model(self) -> str:
        head = []
        if self.timed_out:
            head.append("[command timed out and was stopped]")
        if self.cancelled:
            head.append("[command was cancelled by the user]")
        if self.note:
            head.append(f"[{self.note}]")
        status = f"[errors: {self.error_count}" + (f", exit code: {self.exit_code}" if self.exit_code not in (None, 0) else "") + "]"
        return "\n".join(head + [self.output.rstrip() or "(no output)", status])


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ------------------------------------------------------------ join codes & tokens ----
@dataclass
class _Grant:
    created_by: str
    expires_at: float
    label: str = ""
    owner_id: int | None = None


class Enrollment:
    """Single-use join codes and session tokens. Only SHA-256 hashes are kept, in memory."""

    def __init__(self) -> None:
        self.codes: dict[str, _Grant] = {}
        self.tokens: dict[str, _Grant] = {}

    def _gc(self) -> None:
        now = time.time()
        for d in (self.codes, self.tokens):
            for k in [k for k, g in d.items() if g.expires_at < now]:
                d.pop(k, None)

    def new_code(self, created_by: str, label: str = "", owner_id: int | None = None) -> tuple[str, float]:
        self._gc()
        code = secrets.token_urlsafe(16)  # 128 bits
        exp = time.time() + settings.join_code_minutes * 60
        self.codes[_hash(code)] = _Grant(created_by, exp, label, owner_id)
        return code, exp

    def redeem_code(self, code: str) -> str | None:
        """Exchange a join code for a session token (both single use)."""
        self._gc()
        g = self.codes.pop(_hash(code), None)
        if not g:
            return None
        token = secrets.token_urlsafe(32)  # 256 bits
        self.tokens[_hash(token)] = _Grant(g.created_by, time.time() + 120, g.label, g.owner_id)  # must connect within 2 min
        return token

    def redeem_token(self, token: str) -> _Grant | None:
        self._gc()
        h = _hash(token)
        for k in list(self.tokens):
            if hmac.compare_digest(k, h):
                return self.tokens.pop(k)
        return None


enrollment = Enrollment()


# ---------------------------------------------------------------------- sessions ----
class AgentSession:
    def __init__(self, host: dict, ws: WebSocket, info: dict, started_by: str, peer: str) -> None:
        self.host = host
        self.ws = ws
        self.info = info
        self.started_by = started_by
        self.peer = peer
        self.lock = asyncio.Lock()  # one command at a time, like a console
        self.pending: dict[str, asyncio.Future] = {}
        self.connected_at = time.time()
        self.last_used = time.time()
        self.closed = asyncio.Event()

    async def send(self, msg: dict) -> None:
        await self.ws.send_text(json.dumps(msg))

    def deliver(self, msg: dict) -> None:
        fut = self.pending.get(str(msg.get("id")))
        if fut and not fut.done():
            fut.set_result(msg)

    async def _my_turn(self, cancel: asyncio.Event | None) -> bool:
        """Take the session's lock once earlier commands are done. False if cancelled while waiting for them."""
        if not cancel:
            await self.lock.acquire()
            return True
        got, stop = asyncio.ensure_future(self.lock.acquire()), asyncio.ensure_future(cancel.wait())
        keep = False
        try:
            await asyncio.wait({got, stop}, return_when=asyncio.FIRST_COMPLETED)
            keep = got.done() and not cancel.is_set()
            return keep
        finally:
            stop.cancel()
            if not keep:
                if got.done() and not got.cancelled():
                    self.lock.release()
                else:
                    got.cancel()

    async def run(self, command: str, timeout: int, cancel: asyncio.Event | None, by: str) -> ExecResult:
        if not await self._my_turn(cancel):
            return ExecResult("", False, 1, None, 0, cancelled=True, note="stopped before it started; nothing was run")
        try:
            if self.closed.is_set():
                raise ConnectionError("session ended")
            self.last_used = time.time()
            cid = secrets.token_hex(8)
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            self.pending[cid] = fut
            started = time.time()
            try:
                await self.send({"type": "exec", "id": cid, "command": command, "timeout": timeout, "by": by})
                waiters = {fut, asyncio.ensure_future(self.closed.wait())}
                if cancel:
                    waiters.add(asyncio.ensure_future(cancel.wait()))
                # The endpoint enforces the timeout itself; allow a grace period on top.
                done, rest = await asyncio.wait(waiters, timeout=timeout + 30, return_when=asyncio.FIRST_COMPLETED)
                for w in rest:
                    if w is not fut:
                        w.cancel()
                if fut not in done:
                    if self.closed.is_set():
                        raise ConnectionError("session ended while the command was running")
                    await self.send({"type": "cancel", "id": cid})
                    try:
                        msg = await asyncio.wait_for(fut, timeout=20)
                    except asyncio.TimeoutError:
                        return ExecResult("", False, 1, None, int((time.time() - started) * 1000), cancelled=True,
                                          note="the endpoint did not confirm the cancel")
                else:
                    msg = fut.result()
            except asyncio.CancelledError:
                try:
                    await self.send({"type": "cancel", "id": cid})
                except Exception:
                    pass
                raise
            finally:
                self.pending.pop(cid, None)
                self.last_used = time.time()
        finally:
            self.lock.release()
        out = str(msg.get("output") or "")[:MAX_OUTPUT]
        n = int(msg.get("error_count") or 0)
        ex = msg.get("exit_code")
        ex = int(ex) if isinstance(ex, (int, float)) else None
        return ExecResult(output=out, ok=n == 0 and ex in (None, 0) and not msg.get("timed_out") and not msg.get("cancelled"),
                          error_count=n, exit_code=ex, duration_ms=int(msg.get("duration_ms") or 0),
                          timed_out=bool(msg.get("timed_out")), cancelled=bool(msg.get("cancelled")))

    async def close(self, reason: str) -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        try:
            await self.send({"type": "bye", "reason": reason})
            await self.ws.close(code=1000)
        except Exception:
            pass


class RemoteManager:
    def __init__(self) -> None:
        self.sessions: dict[int, AgentSession] = {}

    def get(self, host_id: int) -> AgentSession:
        s = self.sessions.get(host_id)
        if not s or s.closed.is_set():
            raise ConnectionError("This server has no open session. Run the connect command on it "
                                  "(Sessions > New connect command) in an elevated PowerShell window.")
        return s

    async def run(self, host_id: int, command: str, timeout: int = 300, cancel: asyncio.Event | None = None,
                  by: str = "Tether") -> ExecResult:
        try:
            s = self.get(host_id)
            return await s.run(command, timeout, cancel, by)
        except ConnectionError as e:
            return ExecResult(output=str(e), ok=False, error_count=1, note="not connected")

    async def register(self, s: AgentSession) -> None:
        old = self.sessions.get(s.host["id"])
        if old:
            await old.close("replaced by a new session from the same computer")
        self.sessions[s.host["id"]] = s

    def unregister(self, s: AgentSession) -> None:
        if self.sessions.get(s.host["id"]) is s:
            self.sessions.pop(s.host["id"], None)
        for fut in s.pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("session ended"))

    async def disconnect(self, host_id: int, reason: str = "ended by an engineer") -> None:
        s = self.sessions.pop(host_id, None)
        if s:
            await s.close(reason)

    def status(self) -> list[dict]:
        now = time.time()
        return [{"host_id": hid, "name": s.host["name"], "owner_id": s.host.get("owner_id"), "info": s.info, "connected_at": s.connected_at,
                 "last_used": s.last_used, "busy": s.lock.locked(), "started_by": s.started_by, "peer": s.peer,
                 "idle_closes_at": s.last_used + settings.remote_idle_minutes * 60,
                 "max_closes_at": s.connected_at + settings.session_max_hours * 3600, "now": now}
                for hid, s in self.sessions.items() if not s.closed.is_set()]

    async def reap(self) -> None:
        while True:
            await asyncio.sleep(30)
            now = time.time()
            for hid, s in list(self.sessions.items()):
                if s.lock.locked():
                    continue
                if now - s.last_used > settings.remote_idle_minutes * 60:
                    await self.disconnect(hid, f"idle for {settings.remote_idle_minutes} minutes")
                elif now - s.connected_at > settings.session_max_hours * 3600:
                    await self.disconnect(hid, f"maximum session length ({settings.session_max_hours} h) reached")

    async def close_all(self) -> None:
        for hid in list(self.sessions):
            await self.disconnect(hid, "Tether is shutting down")


remote = RemoteManager()


def upsert_host(info: dict, owner_id: int | None) -> dict:
    """A server as one person sees it. Each person gets their own record (and session) for a computer,
    so two engineers connecting the same server never replace or use each other's session."""
    name = str(info.get("ComputerName") or "unknown")[:100]
    domain = str(info.get("Domain") or "")
    fqdn = f"{name}.{domain}".lower() if domain and domain.upper() != "WORKGROUP" and "." in domain else name.lower()
    find = "SELECT * FROM hosts WHERE lower(address)=? AND owner_id IS ?"
    row = db.one(find, (fqdn, owner_id))
    if row:
        db.ex("UPDATE hosts SET last_info=?, last_seen=? WHERE id=?", (json.dumps(info), db.now(), row["id"]))
    else:
        base, n = name, 2
        while db.one("SELECT id FROM hosts WHERE lower(name)=lower(?) AND owner_id IS ?", (name, owner_id)):
            name = f"{base}-{n}"
            n += 1
        db.ex("INSERT INTO hosts(name,address,transport,last_info,last_seen,created_at,owner_id) VALUES(?,?,?,?,?,?,?)",
              (name, fqdn, "agent", json.dumps(info), db.now(), db.now(), owner_id))
    return db.one(find, (fqdn, owner_id))
