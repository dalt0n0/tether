"""The agent loop: model call -> tool calls -> approvals -> results, streamed to browsers as events."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import secrets
import socket
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

from . import attachments, db, providers
from .mcp_manager import mcp, tool_name as mcp_tool_name
from .remote import remote
from .safety import DEFAULT_ALWAYS_CONFIRM, always_confirm_match, classify_powershell
from .settings import settings

MODES = ("approve", "auto", "readonly")
MAX_TOOL_RESULT = 40_000

DEFAULTS = {
    "auto_approve_readonly": True,
    "always_confirm": DEFAULT_ALWAYS_CONFIRM,
    "enable_web_search": True,
    "web_search_max_uses": 2,  # per reply
    "max_steps": 40,
    "command_timeout": 300,
    "system_prompt_extra": "",
    "default_model": None,
}


def cfg(key: str) -> Any:
    v = db.get_setting(key, None)
    if v is None:
        v = DEFAULTS.get(key)
        if key == "default_model":
            v = settings.default_model
    return v


# ------------------------------------------------------------------------ tools ----
@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class Prepared:
    """What a tool call will do, for the approval decision and the UI."""
    risk: str  # read | write
    reason: str
    target: str = ""  # host name, MCP server, URL
    command: str = ""  # the text shown to the human
    always_key: str = ""
    critical: str | None = None  # always-confirm pattern hit


BUILTIN_TOOLS = [
    {
        "name": "remote_powershell",
        "description": (
            "Run PowerShell on a server that has an open Tether session (the technician ran the connect "
            "command in an elevated PowerShell window there). Variables, modules and the current directory persist "
            "for the session. Output is the formatted text of the pipeline plus an error count. Keep output focused: select "
            "properties, filter, and limit rows. Defaults to the conversation's attached host."),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The command or script to run."},
                "purpose": {"type": "string", "description": "One short sentence: why you are running this."},
                "host": {"type": "string", "description": "Host name from list_hosts. Omit to use the attached host."},
                "timeout_seconds": {"type": "integer", "description": "Max run time, default 300."},
            },
            "required": ["command", "purpose"],
        },
    },
    {
        "name": "list_hosts",
        "description": "List the servers that have an open session right now, with their OS info.",
        "input_schema": {"type": "object", "properties": {"tag": {"type": "string"}}},
    },
    {
        "name": "render_chart",
        "description": (
            "Show a chart or table to the user in the chat. Use it whenever numbers are easier to compare visually "
            "(disk usage, top processes, event counts, latency). data is a list of flat objects. For bar/line/area, "
            "x_key is the category field and y_keys are numeric fields. For pie, x_key is the label and y_keys[0] "
            "the value. For gauge, give one object per gauge with name and value, plus max (e.g. 100 for percent). "
            "For table, all fields are shown."),
        "input_schema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": ["bar", "hbar", "line", "area", "pie", "gauge", "table"]},
                "title": {"type": "string"},
                "data": {"type": "array", "items": {"type": "object"}},
                "x_key": {"type": "string"},
                "y_keys": {"type": "array", "items": {"type": "string"}},
                "unit": {"type": "string", "description": "Unit suffix such as %, GB, ms."},
                "max": {"type": "number", "description": "Gauge maximum."},
                "stacked": {"type": "boolean"},
            },
            "required": ["type", "title", "data"],
        },
    },
    {
        "name": "fetch_url",
        "description": "Fetch a web page or API (GET) and return its text, e.g. vendor docs or a KB article.",
        "input_schema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
    },
]


def _ip_is_internal(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not ip.is_global  # private, loopback, link-local (cloud metadata), CGNAT, reserved...


def _is_private_url(url: str) -> bool:
    """True unless the URL is http(s) and every address its host resolves to is a public one."""
    try:
        u = urlparse(url)
        host = u.hostname or ""
        if u.scheme not in ("http", "https") or "." not in host:
            return True
        return any(_ip_is_internal(info[4][0]) for info in socket.getaddrinfo(host, None))
    except Exception:
        return True


async def _fetch(url: str, allow_internal: bool) -> tuple[int, str, str]:
    """GET with redirects followed by hand: every hop, and the address actually connected to, must be
    public unless the engineer approved an internal URL (so a public page can't bounce the agent into
    the LAN, and DNS rebinding can't either)."""
    async with httpx.AsyncClient(timeout=30, follow_redirects=False, headers={"User-Agent": "tether/1.0"}) as c:
        for _ in range(6):
            if not allow_internal and _is_private_url(url):
                raise PermissionError(f"Blocked: {url} is inside your network. Call fetch_url with it directly "
                                      "so the engineer can approve it.")
            async with c.stream("GET", url) as r:
                peer = r.extensions.get("network_stream")
                addr = peer.get_extra_info("server_addr") if peer else None
                if not allow_internal and addr and _ip_is_internal(addr[0]):
                    raise PermissionError(f"Blocked: {url} resolved to an internal address.")
                if r.is_redirect and "location" in r.headers:
                    url = str(r.url.join(r.headers["location"]))
                    allow_internal = False  # approval covered the original URL only
                    continue
                body = b""
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > 2_000_000:
                        break
                return r.status_code, r.headers.get("content-type", ""), body.decode(r.encoding or "utf-8", "replace")
        raise PermissionError("Too many redirects.")


def _host_by_name(name: str | None, default_id: int | None, owner_id: int | None) -> dict | None:
    """Only the conversation owner's own servers: nobody can drive another person's session."""
    if name:
        return db.one("SELECT * FROM hosts WHERE (lower(name)=lower(?) OR lower(address)=lower(?)) AND owner_id IS ?",
                      (name, name, owner_id))
    if default_id:
        return db.one("SELECT * FROM hosts WHERE id=? AND owner_id IS ?", (default_id, owner_id))
    return None


def _strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    html = re.sub(r"&nbsp;", " ", html)
    return re.sub(r"\s+\n", "\n", re.sub(r"[ \t]+", " ", html)).strip()


# ---------------------------------------------------------------------- runner ----
class ConversationRunner:
    def __init__(self, conv_id: int) -> None:
        self.conv_id = conv_id
        self.subscribers: set[asyncio.Queue] = set()
        self.task: asyncio.Task | None = None
        self.pending: dict[str, asyncio.Future] = {}
        self.pending_events: dict[str, dict] = {}
        self.allow_always: set[str] = set()
        self.cancel_event = asyncio.Event()
        self.turn_events: list[dict] = []
        self.messages: list[dict] | None = None
        self.username = ""

    # ---- plumbing
    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def conv(self) -> dict:
        c = db.one("SELECT * FROM conversations WHERE id=?", (self.conv_id,))
        if not c:
            raise RuntimeError("conversation not found")
        return c

    def emit(self, ev: dict) -> None:
        ev.setdefault("conversation_id", self.conv_id)
        if ev["type"] not in ("text_delta",):
            self.turn_events.append(ev)
        for q in list(self.subscribers):
            q.put_nowait(ev)

    def snapshot(self) -> dict:
        """State a newly connected browser needs to catch up with a running turn."""
        return {"type": "snapshot", "running": self.running, "events": self.turn_events if self.running else [],
                "pending_approvals": list(self.pending_events.values())}

    def _load(self) -> list[dict]:
        if self.messages is None:
            rows = db.q("SELECT role, content FROM messages WHERE conversation_id=? ORDER BY id", (self.conv_id,))
            self.messages = [{"role": r["role"], "content": json.loads(r["content"])} for r in rows]
            self._repair()
        return self.messages

    def _repair(self) -> None:
        """Make sure every tool_use has a tool_result (e.g. after a crash or a stop)."""
        msgs = self.messages or []
        if msgs and msgs[-1]["role"] == "assistant":
            ids = [b["id"] for b in msgs[-1]["content"] if isinstance(b, dict) and b.get("type") == "tool_use"]
            if ids:
                self._append("user", [{"type": "tool_result", "tool_use_id": i, "content": "Interrupted by the user.",
                                       "is_error": True} for i in ids], meta={"interrupted": True})

    def _append(self, role: str, content: list, meta: dict | None = None) -> None:
        msgs = self.messages if self.messages is not None else self._load()
        if msgs and msgs[-1]["role"] == role == "user":
            msgs[-1]["content"].extend(content)
            last = db.one("SELECT id, meta FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT 1", (self.conv_id,))
            merged_meta = {**json.loads(last["meta"] or "{}"), **(meta or {})} if last else meta
            db.ex("UPDATE messages SET content=?, meta=? WHERE id=?",
                  (json.dumps(msgs[-1]["content"]), json.dumps(merged_meta), last["id"]))
        else:
            msgs.append({"role": role, "content": content})
            db.ex("INSERT INTO messages(conversation_id,role,content,meta,created_at) VALUES(?,?,?,?,?)",
                  (self.conv_id, role, json.dumps(content), json.dumps(meta or {}), db.now()))
        db.ex("UPDATE conversations SET updated_at=? WHERE id=?", (db.now(), self.conv_id))

    # ---- public API
    def submit(self, text: str, username: str, files: list[dict] | None = None) -> None:
        if self.running:
            raise RuntimeError("The agent is already working in this conversation.")
        self.username = username
        self.cancel_event = asyncio.Event()
        self.turn_events = []
        self.task = asyncio.create_task(self._turn(text, files or []))

    async def stop(self) -> None:
        self.cancel_event.set()
        for fut in self.pending.values():
            if not fut.done():
                fut.set_result({"decision": "deny", "feedback": "The user stopped the agent."})
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass

    def resolve_approval(self, approval_id: str, decision: dict) -> None:
        fut = self.pending.get(approval_id)
        if fut and not fut.done():
            fut.set_result(decision)

    # ---- the loop
    async def _turn(self, text: str, files: list[dict]) -> None:
        self.emit({"type": "turn_start"})
        try:
            self._load()
            self._append("user", files + ([{"type": "text", "text": text}] if text.strip() else []))
            conv = self.conv()
            if conv["title"] in ("New conversation", ""):
                title = (text.strip().splitlines() or [", ".join(f["name"] for f in files)])[0][:70]
                db.ex("UPDATE conversations SET title=? WHERE id=?", (title, self.conv_id))
                self.emit({"type": "title", "title": title})
            for _step in range(int(cfg("max_steps"))):
                conv = self.conv()
                reply = await self._call_model(conv)
                content = reply.content
                self._append("assistant", content, meta={"model": conv["model"], "stop_reason": reply.stop_reason})
                self.emit({"type": "assistant_message", "content": content})
                calls = [ToolCall(b["id"], b["name"], b["input"] if isinstance(b.get("input"), dict) else {})
                         for b in content if b.get("type") == "tool_use"]
                if not calls:
                    break
                results, meta = [], {}
                for call in calls:
                    out, is_error, m = await self._run_tool(conv, call)
                    results.append({"type": "tool_result", "tool_use_id": call.id, "content": out, "is_error": is_error})
                    meta[call.id] = m
                self._append("user", results, meta={"tools": meta})
            else:
                self.emit({"type": "notice", "text": "Stopped: reached the step limit for one turn."})
        except asyncio.CancelledError:
            self._repair()
            self.emit({"type": "notice", "text": "Stopped by user."})
        except Exception as e:
            traceback.print_exc()
            self._repair()
            self.emit({"type": "error", "message": f"{type(e).__name__}: {e}"})
        finally:
            self.pending.clear()
            self.pending_events.clear()
            self.emit({"type": "turn_end"})

    def _system_prompt(self, conv: dict) -> str:
        host = _host_by_name(None, conv["host_id"], conv["owner_id"])
        hosts = db.q("SELECT id, name, tags FROM hosts WHERE owner_id IS ? ORDER BY name", (conv["owner_id"],))
        lines = [
            "You are Tether, an operations agent that helps an MSP engineer troubleshoot and manage servers.",
            f"Current date/time (UTC): {datetime.now(timezone.utc):%Y-%m-%d %H:%M}.",
            f"Approval mode: {conv['mode']}. "
            + {"approve": "Commands that may change state wait for the engineer's approval; read-only ones may run at once.",
               "auto": "Commands run without approval except a small set of dangerous patterns.",
               "readonly": "Only read-only commands are allowed; anything else is refused. Propose changes as text instead."}[conv["mode"]],
        ]
        if host:
            info = json.loads(host["last_info"] or "{}")
            lines.append(
                f"Attached server: {host['name']} ({host['address']}), PowerShell, session "
                f"{'OPEN' if host['id'] in remote.sessions else 'NOT OPEN (ask the technician to run the connect command)'}. "
                f"Last known info: {json.dumps(info)}. Notes: {host['notes'] or '-'}")
        else:
            lines.append("No host is attached. Use list_hosts and pass host= to remote_powershell if needed.")
        if hosts:
            lines.append("Servers with an open session: " + (", ".join(h["name"] for h in hosts if h["id"] in remote.sessions) or "none"))
        lines += [
            "How to work:",
            "- Start with read-only discovery. Form a hypothesis, gather evidence, then act.",
            "- Fill in `purpose` for every command; the engineer sees it in the approval card.",
            "- Keep output small: Select-Object the properties you need, filter early, use -First/Select -First.",
            "- Before any change, say what it will do and how to roll it back. After a change, verify it worked.",
            "- Prefer one well-built command over many tiny ones, but do not chain unrelated risky changes together.",
            "- If a command is denied, do not retry it in another form; ask or propose alternatives.",
            "- Use render_chart for numeric comparisons and tables of findings.",
            "- Web search (when this chat has it) and fetch_url are for facts you can't get from the server or already know: an unfamiliar "
            "error code or event ID, a specific KB article or vendor advisory, a recent CVE or product change. "
            "Do not search for general Windows/PowerShell knowledge, for anything the server itself can tell you, "
            "or to double-check things you are confident about. Gather local evidence first; search at most once or "
            "twice per question, with a specific query, and say why.",
            "- End with: findings, root cause (if found), what you changed, and recommended next steps.",
        ]
        extra = cfg("system_prompt_extra")
        if extra:
            lines.append(extra)
        return "\n".join(lines)

    def _tool_specs(self, conv: dict, conn: dict) -> list[dict]:
        specs = list(BUILTIN_TOOLS)
        for st, t in mcp.all_tools(conv["owner_id"]):
            specs.append({"name": mcp_tool_name(st.name, t.name),
                          "description": f"[MCP:{st.name}] {(t.description or '')[:1000]}",
                          "input_schema": t.input_schema or {"type": "object", "properties": {}}})
        # Offered only in chats where the engineer switched it on: when the tool is present, Hatz models
        # search on nearly every reply whatever the system prompt says.
        if cfg("enable_web_search") and conv.get("web_search") and providers.KINDS[conn["kind"]].get("web_search"):
            specs.append({"type": "web_search_20250305", "name": "web_search",
                          "max_uses": max(1, min(10, int(cfg("web_search_max_uses") or 2)))})
        return specs

    @staticmethod
    def _flatten_server_tools(msgs: list[dict]) -> list[dict]:
        """Hatz returns web search results without the encrypted page content the upstream API needs when
        they are sent back, so replaying them is rejected (400) by every model. Send a text summary instead;
        the stored conversation keeps the original blocks for the UI."""
        out = []
        for m in msgs:
            if not isinstance(m.get("content"), list) or not any(
                    b.get("type") in ("server_tool_use", "web_search_tool_result") for b in m["content"]):
                out.append(m)
                continue
            blocks = []
            for b in m["content"]:
                if b.get("type") == "server_tool_use":
                    q = (b.get("input") or {}).get("query", "")
                    blocks.append({"type": "text", "text": f"[searched the web: {q}]"})
                elif b.get("type") == "web_search_tool_result":
                    res = b.get("content")
                    if isinstance(res, list):
                        lines = [f"- {r.get('title') or r.get('url')}: {r.get('url')}" for r in res
                                 if isinstance(r, dict) and r.get("url")][:10]
                        blocks.append({"type": "text", "text": "[web search results]\n" + ("\n".join(lines) or "(none)")})
                    else:
                        blocks.append({"type": "text", "text": "[web search failed]"})
                else:
                    blocks.append(b)
            out.append({**m, "content": blocks})
        return out

    @staticmethod
    def _size(m: dict) -> int:
        """Characters this message costs in the context; a stored file counts as its estimated size, not its reference."""
        if not isinstance(m.get("content"), list):
            return len(json.dumps(m))
        files = [b for b in m["content"] if isinstance(b, dict) and b.get("type") == "attachment"]
        return len(json.dumps(m)) + sum(int(b.get("cost") or 0) for b in files)

    def _context_messages(self, conv: dict, conn: dict) -> list[dict]:
        native_pdf = providers.KINDS[conn["kind"]]["api"] == "anthropic" and conn["kind"] != "hatz"
        return attachments.expand(self._trimmed(conv, conn), native_pdf)

    def _trimmed(self, conv: dict, conn: dict) -> list[dict]:
        msgs = self._flatten_server_tools(self._load())
        budget = providers.context_window(conn, conv["model"]) * 3  # ~chars
        total = sum(self._size(m) for m in msgs)
        if total <= budget:
            return msgs
        # Trim old tool outputs (keep the last 6 messages intact).
        out = []
        for i, m in enumerate(msgs):
            if i < len(msgs) - 6 and m["role"] == "user" and total > budget:
                new_content = []
                for b in m["content"]:
                    if b.get("type") == "tool_result" and isinstance(b.get("content"), str) and len(b["content"]) > 500:
                        total -= len(b["content"]) - 60
                        b = {**b, "content": "[older output trimmed to save context]"}
                    new_content.append(b)
                m = {**m, "content": new_content}
            out.append(m)
        # Then older files, oldest first. The files the engineer sent with the current question always go.
        last_user = max((i for i, m in enumerate(out) if m["role"] == "user" and isinstance(m.get("content"), list)
                         and any(isinstance(b, dict) and b.get("type") != "tool_result" for b in m["content"])),
                        default=-1)
        for i, m in enumerate(out):
            if total <= budget:
                break
            if i >= last_user or not isinstance(m.get("content"), list):
                continue
            new_content = []
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "attachment" and total > budget:
                    total -= int(b.get("cost") or 0)
                    b = attachments.placeholder(b)
                new_content.append(b)
            out[i] = {**m, "content": new_content}
        return out

    async def _call_model(self, conv: dict) -> providers.Reply:
        conn = providers.resolve(conv.get("connection_id"), conv["owner_id"])
        self.emit({"type": "model_start", "model": conv["model"], "provider": providers.KINDS[conn["kind"]]["label"]})
        hooks = providers.Hooks(
            text=lambda s: self.emit({"type": "text_delta", "text": s}),
            tool_pending=lambda n: self.emit({"type": "tool_pending", "name": n}),
            notice=lambda s: self.emit({"type": "notice", "text": s}))
        reply = await providers.complete(conn, conv["model"], self._system_prompt(conv),
                                         self._context_messages(conv, conn), self._tool_specs(conv, conn),
                                         settings.max_tokens, hooks)
        db.ex("INSERT INTO usage(ts,conversation_id,model,input_tokens,output_tokens,user_id,provider) "
              "VALUES(?,?,?,?,?,?,?)", (db.now(), self.conv_id, conv["model"], reply.input_tokens,
                                        reply.output_tokens, conv["owner_id"], conn["kind"]))
        self.emit({"type": "usage", "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens})
        return reply

    # ---- tools
    def _prepare(self, conv: dict, call: ToolCall) -> Prepared:
        a = call.input
        if call.name == "remote_powershell":
            host = _host_by_name(a.get("host"), conv["host_id"], conv["owner_id"])
            cmd = str(a.get("command", ""))
            hname = host["name"] if host else (a.get("host") or "?")
            risk, reason = classify_powershell(cmd)
            p = Prepared(risk, reason, hname, cmd, f"remote:{hname}")
            p.critical = always_confirm_match(cmd, cfg("always_confirm") or [])
            return p
        if call.name in ("list_hosts", "render_chart"):
            return Prepared("read", "no side effects")
        if call.name == "fetch_url":
            url = str(a.get("url", ""))
            if _is_private_url(url):
                # Tether's own network position (the proxy, the hypervisor, the LAN) is not something the
                # engineer gave the agent by choosing Auto, so this always asks.
                p = Prepared("write", "URL points inside your network", url, f"GET {url}", "fetch:private")
                p.critical = "internal-url"
                return p
            return Prepared("read", "public URL", url, f"GET {url}")
        for st, t in mcp.all_tools(conv["owner_id"]):
            if mcp_tool_name(st.name, t.name) == call.name:
                ro = bool(t.annotations and t.annotations.read_only_hint)
                return Prepared("read" if ro else "write", "MCP tool marked read-only" if ro else "MCP tool",
                                st.name, json.dumps(a, indent=2)[:4000], f"mcp:{call.name}")
        return Prepared("write", "unknown tool", command=json.dumps(a))

    async def _authorize(self, conv: dict, call: ToolCall, p: Prepared) -> dict:
        mode = conv["mode"]
        if p.critical:
            return await self._ask(call, p, critical=True)
        if p.risk == "read" and (mode in ("auto", "readonly") or cfg("auto_approve_readonly")):
            return {"decision": "approve", "how": "auto (read-only)"}
        if mode == "readonly":
            return {"decision": "deny", "how": "read-only mode",
                    "feedback": f"Read-only mode refused this ({p.reason}). Propose the change as text instead."}
        if mode == "auto":
            return {"decision": "approve", "how": "auto"}
        if p.always_key and p.always_key in self.allow_always:
            return {"decision": "approve", "how": "always-allowed"}
        return await self._ask(call, p, critical=False)

    async def _ask(self, call: ToolCall, p: Prepared, critical: bool) -> dict:
        aid = secrets.token_hex(8)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[aid] = fut
        ev = {"type": "approval_request", "approval_id": aid, "tool_use_id": call.id, "tool": call.name,
              "input": call.input, "risk": p.risk, "reason": p.reason, "target": p.target, "command": p.command,
              "critical": p.critical, "can_always": bool(p.always_key) and not critical}
        self.pending_events[aid] = ev
        self.emit(ev)
        try:
            res = await asyncio.wait_for(fut, timeout=3600)
        except asyncio.TimeoutError:
            res = {"decision": "deny", "feedback": "No answer within an hour."}
        finally:
            self.pending.pop(aid, None)
            self.pending_events.pop(aid, None)
        self.emit({"type": "approval_resolved", "approval_id": aid, "decision": res.get("decision")})
        if res.get("decision") == "always" and p.always_key and not critical:
            self.allow_always.add(p.always_key)
            res["decision"] = "approve"
            res["how"] = "approved (always for this conversation)"
        who = res.get("by") or self.username
        res.setdefault("how", f"approved by {who}" if res.get("decision") == "approve" else f"denied by {who}")
        return res

    async def _run_tool(self, conv: dict, call: ToolCall) -> tuple[str, bool, dict]:
        p = self._prepare(conv, call)
        self.emit({"type": "tool_start", "tool_use_id": call.id, "tool": call.name, "input": call.input,
                   "risk": p.risk, "reason": p.reason, "target": p.target})
        auth = await self._authorize(conv, call, p)
        meta = {"risk": p.risk, "reason": p.reason, "target": p.target, "decision": auth.get("how", auth["decision"])}
        if auth["decision"] != "approve":
            msg = "The user denied this tool call."
            if auth.get("feedback"):
                msg += f" Their note: {auth['feedback']}"
            self._audit(call, p, "denied", False, 0, msg)
            self.emit({"type": "tool_result", "tool_use_id": call.id, "output": msg, "is_error": True, **meta})
            return msg, True, meta
        if isinstance(auth.get("edited_command"), str) and auth["edited_command"].strip() and call.name == "remote_powershell":
            call.input = {**call.input, "command": auth["edited_command"]}
            p.command = auth["edited_command"]
            meta["edited"] = True
        started = time.time()
        try:
            out, is_error, extra = await self._execute(conv, call)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            out, is_error, extra = f"Tool failed: {type(e).__name__}: {e}", True, {}
        dur = int((time.time() - started) * 1000)
        meta.update(extra, duration_ms=dur)
        if len(out) > MAX_TOOL_RESULT:
            out = out[: MAX_TOOL_RESULT // 2] + f"\n...[{len(out) - MAX_TOOL_RESULT} chars cut]...\n" + out[-MAX_TOOL_RESULT // 2:]
        if call.name not in ("render_chart", "list_hosts"):
            self._audit(call, p, meta["decision"], not is_error, dur, out)
        self.emit({"type": "tool_result", "tool_use_id": call.id, "output": out, "is_error": is_error, **meta})
        return out, is_error, meta

    def _audit(self, call: ToolCall, p: Prepared, decision: str, ok: bool, dur: int, output: str) -> None:
        db.ex("INSERT INTO audit(ts,username,conversation_id,host,tool,command,risk,decision,ok,duration_ms,output) "
              "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (db.now(), self.username, self.conv_id, p.target, call.name, p.command or json.dumps(call.input),
               p.risk, decision, int(ok), dur, output[:20000]))

    async def _execute(self, conv: dict, call: ToolCall) -> tuple[str, bool, dict]:
        a = call.input
        if call.name == "remote_powershell":
            host = _host_by_name(a.get("host"), conv["host_id"], conv["owner_id"])
            if not host:
                return "No such host. Call list_hosts, or ask the user to attach one.", True, {}
            timeout = max(5, min(int(a.get("timeout_seconds") or cfg("command_timeout")), 3600))
            # Exactly the text _prepare classified (and the approver saw), never a raw non-string value.
            command = str(a.get("command", ""))
            if not command.strip():
                return "No command given.", True, {}
            res = await remote.run(host["id"], command, timeout=timeout, cancel=self.cancel_event,
                                   by=f"{self.username} via Tether agent")
            return res.for_model(), not res.ok, {"exit_code": res.exit_code, "error_count": res.error_count}
        if call.name == "list_hosts":
            rows = [{k: v for k, v in r.items() if k != "id"}
                    for r in db.q("SELECT id,name,address,tags,notes,last_info,last_seen FROM hosts WHERE owner_id IS ? "
                                  "ORDER BY name", (conv["owner_id"],))
                    if r["id"] in remote.sessions]
            if a.get("tag"):
                rows = [r for r in rows if a["tag"].lower() in (r["tags"] or "").lower()]
            return json.dumps(rows, indent=1), False, {}
        if call.name == "render_chart":
            return f"Chart '{a.get('title', '')}' is shown to the user.", False, {}
        if call.name == "fetch_url":
            url = str(a.get("url", ""))
            try:
                status, ct, body = await _fetch(url, allow_internal=_is_private_url(url))  # internal ones were approved
            except PermissionError as e:
                return str(e), True, {}
            text = _strip_html(body) if "html" in ct else body
            return f"HTTP {status}\n{text[:30000]}", status >= 400, {}
        for st, t in mcp.all_tools(conv["owner_id"]):
            if mcp_tool_name(st.name, t.name) == call.name:
                out, err = await mcp.call(st, t.name, a)
                return out, err, {}
        return f"Unknown tool {call.name}", True, {}


class RunnerRegistry:
    def __init__(self) -> None:
        self.runners: dict[int, ConversationRunner] = {}

    def get(self, conv_id: int) -> ConversationRunner:
        r = self.runners.get(conv_id)
        if r is None:
            r = self.runners[conv_id] = ConversationRunner(conv_id)
        return r

    def drop(self, conv_id: int) -> None:
        self.runners.pop(conv_id, None)


runners = RunnerRegistry()
