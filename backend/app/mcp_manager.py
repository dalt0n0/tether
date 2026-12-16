"""MCP client manager. Each server runs in its own long-lived task so its transport context is
entered and exited in the same task (required by anyio)."""
from __future__ import annotations

import asyncio
import json
import re
from contextlib import AsyncExitStack
from dataclasses import dataclass, field

from . import db, mcp_oauth
from .security import decrypt


@dataclass
class McpServerState:
    id: int
    name: str
    owner_id: int | None = None  # None = shared with everyone
    status: str = "stopped"  # stopped | starting | needs_auth | ready | error
    error: str = ""
    auth_url: str = ""
    tools: list = field(default_factory=list)  # mcp.types.Tool
    session: object = None
    task: asyncio.Task | None = None
    stop: asyncio.Event = field(default_factory=asyncio.Event)


def tool_name(server: str, tool: str) -> str:
    n = re.sub(r"[^a-zA-Z0-9_-]", "_", f"mcp__{server}__{tool}")
    return n[:64]


class McpManager:
    def __init__(self) -> None:
        self.servers: dict[int, McpServerState] = {}

    async def start_all(self) -> None:
        for row in db.q("SELECT * FROM mcp_servers WHERE enabled=1"):
            await self.start(row["id"])

    async def start(self, server_id: int) -> McpServerState:
        await self.stop(server_id)
        row = db.one("SELECT * FROM mcp_servers WHERE id=?", (server_id,))
        if not row:
            raise RuntimeError("MCP server not found")
        st = McpServerState(id=row["id"], name=row["name"], owner_id=row.get("owner_id"), status="starting")
        self.servers[server_id] = st
        ready = asyncio.Event()
        st.task = asyncio.create_task(self._run(row, st, ready))
        try:
            await asyncio.wait_for(ready.wait(), timeout=60)
        except asyncio.TimeoutError:
            st.status, st.error = "error", "timed out starting"
        return st

    async def _run(self, row: dict, st: McpServerState, ready: asyncio.Event) -> None:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        stack = AsyncExitStack()
        try:
            if row["transport"] == "stdio":
                env = json.loads(decrypt(row.get("env_enc")) or "{}")
                params = StdioServerParameters(command=row["command"], args=json.loads(row["args"] or "[]"),
                                               env=env or None)
                ctx = stdio_client(params)
            else:
                import httpx2
                from mcp.client.streamable_http import streamable_http_client
                headers = json.loads(decrypt(row.get("headers_enc")) or "{}")
                auth = None
                if row.get("auth_type") == "oauth":
                    def needs_sign_in(url: str) -> None:
                        if not url.startswith(("https://", "http://")):  # it's opened in the user's browser
                            raise RuntimeError("The server's sign-in address isn't a web address.")
                        st.status, st.auth_url, st.error = "needs_auth", url, ""
                        ready.set()  # let the API call return; the flow keeps waiting for the callback
                    auth = mcp_oauth.build_provider(row, needs_sign_in)
                hooks = {}
                if row.get("owner_id") is not None:
                    # A personal server's URL was checked when it was saved, but the server (or the OAuth
                    # metadata it points to) can still send Tether to an internal address later.
                    async def public_only(request) -> None:
                        from .agent import _is_private_url
                        if await asyncio.to_thread(_is_private_url, str(request.url)):
                            raise PermissionError(f"Blocked: {request.url.host} is inside your network. "
                                                  "Personal MCP servers may only reach public addresses.")
                    hooks = {"request": [public_only]}
                http = await stack.enter_async_context(httpx2.AsyncClient(headers=headers, timeout=60, auth=auth,
                                                                          event_hooks=hooks))
                ctx = streamable_http_client(row["url"], http_client=http)
            async with ctx as streams:
                read, write = streams[0], streams[1]
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = []
                    cursor = None
                    for _page in range(20):  # a server that never stops paging can't hang or flood the agent
                        from mcp.types import PaginatedRequestParams
                        res = await session.list_tools(params=PaginatedRequestParams(cursor=cursor) if cursor else None)
                        tools.extend(res.tools)
                        cursor = getattr(res, "next_cursor", None)
                        if not cursor or len(tools) >= 300:
                            break
                    tools = tools[:300]
                    st.session, st.tools, st.status, st.error, st.auth_url = session, tools, "ready", "", ""
                    ready.set()
                    await st.stop.wait()
        except BaseException as e:  # noqa: BLE001 - includes ExceptionGroup from anyio
            if isinstance(e, asyncio.CancelledError):
                st.status = "stopped"
            else:
                st.status, st.error = "error", _flatten(e)
        finally:
            try:
                await stack.aclose()
            except BaseException:  # noqa: BLE001
                pass
            st.session = None
            if st.status in ("ready", "needs_auth"):
                st.status = "stopped"
            ready.set()

    async def stop(self, server_id: int) -> None:
        st = self.servers.pop(server_id, None)
        if st and st.task:
            st.stop.set()
            try:
                await asyncio.wait_for(st.task, timeout=10)
            except (asyncio.TimeoutError, Exception):
                st.task.cancel()

    async def stop_all(self) -> None:
        for sid in list(self.servers):
            await self.stop(sid)

    def all_tools(self, owner_id: int | None = None, everyone: bool = False) -> list[tuple[McpServerState, object]]:
        """Tools one person's agent may use: the shared servers plus their own."""
        return [(st, t) for st in self.servers.values()
                if st.status == "ready" and (everyone or st.owner_id is None or st.owner_id == owner_id)
                for t in st.tools]

    async def call(self, st: McpServerState, tool: str, args: dict) -> tuple[str, bool]:
        if not st.session:
            return f"MCP server {st.name} is not running", True
        res = await st.session.call_tool(tool, args, read_timeout_seconds=300)
        parts = []
        for c in getattr(res, "content", None) or []:
            ctype = getattr(c, "type", "")
            if ctype == "text":
                parts.append(c.text)
            elif ctype == "image":
                parts.append("[image content omitted]")
            elif ctype == "resource":
                r = getattr(c, "resource", None)
                parts.append(getattr(r, "text", None) or f"[resource {getattr(r, 'uri', '')}]")
            else:
                parts.append(f"[{ctype} content]")
        if not parts and getattr(res, "structured_content", None):
            parts.append(json.dumps(res.structured_content, indent=2))
        return "\n".join(parts) or "(no output)", bool(getattr(res, "is_error", False))

    def status(self) -> list[dict]:
        return [{"id": st.id, "name": st.name, "status": st.status, "error": st.error, "auth_url": st.auth_url,
                 "tools": [{"name": t.name, "description": (t.description or "")[:300],
                            "read_only": bool(t.annotations and t.annotations.read_only_hint)} for t in st.tools]}
                for st in self.servers.values()]


def _flatten(e: BaseException) -> str:
    subs = getattr(e, "exceptions", None)
    if subs:
        return "; ".join(_flatten(s) for s in subs)
    return f"{type(e).__name__}: {e}"


mcp = McpManager()
