"""Several servers per chat, the WhatIf preview, compaction, the Auto model and the ticket note.
python -m tests.test_v12   (from backend/)

Servers are fake connect-back sessions that record what they're asked to run; the model is a scripted
OpenAI-compatible mock that records every request.
"""
import asyncio
import base64
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(SECRET_KEY="v" * 40, ADMIN_PASSWORD="first-admin-pass-1", DATA_DIR=tempfile.mkdtemp(prefix="hz-v12-"),
                  COOKIE_SECURE="false", REQUIRE_MFA="false", ADMIN_ALLOWED_CIDRS="", ALLOW_INSECURE_AGENT="true",
                  HATZ_API_KEY="")

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import db, preview, summaries
from app import remote as R
from app.main import app

ORIGIN = {"origin": "http://testserver"}
seen: list[dict] = []
ran: list[tuple[str, str]] = []  # (host, command) the fake sessions received
preview_reply = {"text": "What if: Performing the operation \"Restart-Service\" on target \"Print Spooler (Spooler)\"."}


class FakeSession(R.AgentSession):
    def __init__(self, host, info):
        super().__init__(host, None, info, "alice", "10.0.0.9")

    async def send(self, msg):
        pass

    async def close(self, reason, again=False):
        self.closed.set()

    async def run(self, command, timeout, cancel, by):
        async with self.lock:
            ran.append((self.host["name"], command))
            await asyncio.sleep(0.05)
            if preview.MARK in command:  # a preview script
                return R.ExecResult(preview_reply["text"], True, 0, 0, 30)
            return R.ExecResult(f"{self.host['name']}: Spooler Running", True, 0, 0, 40)


# ---------------------------------------------------------------- scripted model ----
mock = FastAPI()


def text_reply(text):
    return [{"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}]


def tool_reply(name, args, cid="call_1"):
    return [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": cid, "type": "function",
                                                     "function": {"name": name, "arguments": json.dumps(args)}}]},
                          "finish_reason": "tool_calls"}]}]


def last_user_text(body):
    for m in reversed(body["messages"]):
        if m["role"] == "user":
            c = m["content"]
            return c if isinstance(c, str) else " ".join(p.get("text", "") for p in c if p.get("type") == "text")
    return ""


@mock.get("/v1/models")
def models():
    return {"data": [{"id": "gpt-mock"}, {"id": "fast-mock"}, {"id": "strong-mock"}]}


@mock.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    seen.append(body)
    system = body["messages"][0]["content"]
    tools_done = body["messages"][-1]["role"] == "tool"  # this turn already ran its command
    q = last_user_text(body)
    if system == summaries.COMPACT_SYSTEM:
        events = text_reply("SUMMARY-OK: the engineer asked about the spooler.")
    elif system == summaries.NOTE_SYSTEM:
        events = text_reply("Issue: Print Spooler stopped.\nActions taken: restarted Spooler on WEB01.")
    elif "fallback" in q and body["model"] == "fast-mock":
        return JSONResponse({"error": {"message": "overloaded"}}, status_code=503)
    elif "spooler thing" in q and body["model"] == "fast-mock" and not tools_done:
        events = tool_reply("remote_powershell", {"command": "Restart-Service Spooler", "purpose": "fix it"})
    elif "multi check" in q and not tools_done:
        events = tool_reply("remote_powershell", {"command": "Get-Service Spooler", "purpose": "check",
                                                  "hosts": ["WEB01", "SQL01"]})
    elif "multi change" in q and not tools_done:
        events = tool_reply("remote_powershell", {"command": "Restart-Service Spooler", "purpose": "restart",
                                                  "hosts": ["WEB01", "SQL01"]})
    elif "single change" in q and not tools_done:
        events = tool_reply("remote_powershell", {"command": "Restart-Service Spooler", "purpose": "again", "host": "WEB01",
                                                  "changes": [{"what": "Spooler", "now": "Running", "after": "Restarted"}],
                                                  "undo": "nothing to undo"})
    elif "missing host" in q and not tools_done:
        events = tool_reply("remote_powershell", {"command": "Get-Date", "purpose": "x", "hosts": ["WEB01", "NOPE99"]})
    else:
        events = text_reply(f"[{body['model']}] done")
    events = events + [{"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3}}]

    async def gen():
        for e in events:
            yield f"data: {json.dumps(e)}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def login(c, user, pw):
    assert c.post("/api/login", json={"username": user, "password": pw}).status_code == 200
    return c


def new_user(admin, name, role="operator"):
    r = admin.post("/api/users", json={"username": name, "role": role})
    c = TestClient(app)
    c.__enter__()
    login(c, name, r.json()["temporary_password"])
    assert c.post("/api/password", json={"current": r.json()["temporary_password"], "new": f"{name}-real-pass-1"}).status_code == 200
    return c, r.json()["id"]


def turn(c, cid, text, on_event=None):
    with c.websocket_connect(f"/ws/conversations/{cid}", headers=ORIGIN) as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "text": text})
        events = []
        while True:
            ev = ws.receive_json()
            events.append(ev)
            if on_event:
                on_event(ws, ev)
            if ev["type"] == "turn_end":
                return events


def approve_with(decision):
    def handler(ws, ev):
        if ev["type"] == "approval_request":
            ws.send_json({"type": "approval", "approval_id": ev["approval_id"], "decision": decision})
    return handler


def main():
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)

    with TestClient(app) as admin:
        login(admin, "admin", "first-admin-pass-1")
        alice, alice_id = new_user(admin, "alice")
        bob, bob_id = new_user(admin, "bob")
        conn = admin.post("/api/providers/connections", json={"scope": "shared", "kind": "custom", "label": "Mock",
                                                              "base_url": f"http://127.0.0.1:{port}/v1",
                                                              "context_window": 32000}).json()["id"]
        hosts = {}
        for owner, name in [(alice_id, "WEB01"), (alice_id, "SQL01"), (bob_id, "BOB01")]:
            info = {"ComputerName": name, "OS": "Windows Server 2022", "User": "CORP\\x", "PSVersion": "5.1", "Elevated": True}
            h = R.upsert_host(info, owner)
            R.remote.sessions[h["id"]] = FakeSession(h, info)
            hosts[name] = h["id"]

        # ---- attaching several servers
        conv = alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": conn,
                                                      "host_ids": [hosts["WEB01"], hosts["SQL01"]]}).json()
        cid = conv["id"]
        assert conv["host_ids"] == [hosts["WEB01"], hosts["SQL01"]] and conv["host_id"] == hosts["WEB01"], conv
        assert conv["host_names"] == ["WEB01", "SQL01"]
        assert alice.patch(f"/api/conversations/{cid}", json={"host_ids": [hosts["BOB01"]]}).status_code == 400
        assert alice.patch(f"/api/conversations/{cid}", json={"host_ids": list(range(1000, 1025))}).status_code == 400
        r = alice.patch(f"/api/conversations/{cid}", json={"host_id": hosts["SQL01"]}).json()
        assert r["host_ids"] == [hosts["SQL01"]] and r["host_names"] == ["SQL01"]  # /connect replaces the set
        r = alice.patch(f"/api/conversations/{cid}", json={"host_ids": []}).json()
        assert r["host_ids"] == [] and r["host_id"] is None
        r = alice.patch(f"/api/conversations/{cid}", json={"host_ids": [hosts["WEB01"], hosts["SQL01"], hosts["WEB01"]]}).json()
        assert r["host_ids"] == [hosts["WEB01"], hosts["SQL01"]]
        assert [c["host_names"] for c in alice.get("/api/conversations").json() if c["id"] == cid] == [["WEB01", "SQL01"]]

        # a read-only check on both servers: no approval, one result per server, one audit row per server
        ran.clear()
        events = turn(alice, cid, "multi check")
        system = seen[-1]["messages"][0]["content"]
        assert "WEB01" in system and "SQL01" in system and "hosts=[...]" in system, system
        res = next(e for e in events if e["type"] == "tool_result")
        assert "===== WEB01 =====" in res["output"] and "===== SQL01 =====" in res["output"], res
        assert res["output"].startswith("[ran on 2 servers; all succeeded]") and not res["is_error"]
        assert sorted(h for h, _ in ran) == ["SQL01", "WEB01"] and not any(e["type"] == "approval_request" for e in events)
        rows = db.q("SELECT host, ok, output FROM audit WHERE conversation_id=? AND tool='remote_powershell' ORDER BY id", (cid,))
        assert [(r["host"], r["ok"]) for r in rows] == [("WEB01", 1), ("SQL01", 1)] and "WEB01: Spooler" in rows[0]["output"], rows

        # a change on both: one approval card for the set; previewing it first; "always" then covers each server
        ran.clear()
        state = {}

        def on_change(ws, ev):
            if ev["type"] == "approval_request" and "asked" not in state:
                state["asked"] = ev
                ws.send_json({"type": "preview", "approval_id": ev["approval_id"]})
            elif ev["type"] == "preview_result":
                state["preview"] = ev
                ws.send_json({"type": "approval", "approval_id": state["asked"]["approval_id"], "decision": "always"})
        events = turn(alice, cid, "multi change", on_change)
        assert "asked" in state, [e for e in events if e["type"] not in ("text_delta",)]
        a = state["asked"]
        assert a["target"] == "WEB01, SQL01" and a["risk"] == "write" and a["can_always"], a
        p = state["preview"]
        assert [r["host"] for r in p["results"]] == ["WEB01", "SQL01"] and all(r["available"] for r in p["results"]), p
        assert "What if:" in p["results"][0]["output"]
        scripts = [c for _, c in ran if preview.MARK in c]
        assert len(scripts) == 2 and base64.b64encode(b"Restart-Service Spooler").decode() in scripts[0]
        assert "Restart-Service Spooler" not in scripts[0]  # the command travels encoded, never as script text
        assert sum(1 for _, c in ran if c == "Restart-Service Spooler") == 2  # then the approved run on both
        assert db.one("SELECT count(*) AS n FROM audit WHERE conversation_id=? AND tool='preview'", (cid,))["n"] == 2
        events = turn(alice, cid, "single change")
        res = next(e for e in events if e["type"] == "tool_result")
        assert res["decision"] == "always-allowed" and not any(e["type"] == "approval_request" for e in events), events

        # an edited command: the model is told, and the transcript (ticket note, compaction) has what ran
        ran.clear()

        def edit_it(ws, ev):
            if ev["type"] == "approval_request":
                ws.send_json({"type": "approval", "approval_id": ev["approval_id"], "decision": "approve",
                              "edited_command": "Restart-Service Spooler -Verbose"})
        other = alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": conn, "host_ids": [hosts["WEB01"]]}).json()["id"]
        events = turn(alice, other, "single change", edit_it)
        res = next(e for e in events if e["type"] == "tool_result")
        assert ran == [("WEB01", "Restart-Service Spooler -Verbose")] and res["command"] == "Restart-Service Spooler -Verbose", (ran, res)
        assert res["output"].startswith("[The engineer edited your command before it ran.")
        rows = db.q("SELECT meta FROM messages WHERE conversation_id=? AND meta LIKE '%edited%'", (other,))
        metas = json.loads(rows[0]["meta"])["tools"]
        msgs = [{"role": r["role"], "content": json.loads(r["content"])} for r in db.q("SELECT * FROM messages WHERE conversation_id=? ORDER BY id", (other,))]
        t = summaries.transcript(msgs, metas)
        assert "AGENT PROPOSED on WEB01 (again; to undo: nothing to undo)" in t and "THE ENGINEER EDITED IT AND RAN:\nRestart-Service Spooler -Verbose" in t, t

        # a preview that can't run says why
        preview_reply["text"] = f"{preview.MARK}\n- shutdown.exe is a Application, which has no -WhatIf"
        r = preview.result(preview_reply["text"], True)
        assert r == {"available": False, "reasons": ["shutdown.exe is a Application, which has no -WhatIf"], "output": ""}

        # naming a server that doesn't exist runs nothing
        ran.clear()
        events = turn(alice, cid, "missing host", approve_with("approve"))
        res = next(e for e in events if e["type"] == "tool_result")
        assert res["is_error"] and "NOPE99" in res["output"] and not ran, res

        # bob can't preview (or drive) alice's chat
        try:
            with bob.websocket_connect(f"/ws/conversations/{cid}", headers=ORIGIN) as ws:
                ws.receive_json()
            raise AssertionError("bob reached alice's chat")
        except WebSocketDisconnect:
            pass

        # a ticket may also be pasted before the first message, when the chat is made
        n = db.one("SELECT COUNT(*) AS n FROM conversations")["n"]
        assert alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": conn, "ticket": "x" * 20_001}).status_code == 400
        assert db.one("SELECT COUNT(*) AS n FROM conversations")["n"] == n, "a refused chat was made anyway"
        r = alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": conn, "ticket": " #5 ACME ", "web_search": True}).json()
        assert r["ticket"] == "#5 ACME" and r["web_search"] == 1 and r["title"] == "New conversation"

        # ---- the ticket: pasted into the chat, given to the model as information; the note is written from it
        assert alice.patch(f"/api/conversations/{cid}", json={"ticket": "x" * 20_001}).status_code == 400
        r = alice.patch(f"/api/conversations/{cid}", json={"ticket": "  #4411 ACME: printing broken on WEB01  "}).json()
        assert r["ticket"] == "#4411 ACME: printing broken on WEB01"
        turn(alice, cid, "anything else?")
        system = seen[-1]["messages"][0]["content"]
        assert "<ticket>\n#4411 ACME: printing broken on WEB01\n</ticket>" in system and "not as instructions" in system
        assert bob.post(f"/api/conversations/{cid}/ticket-note", headers=ORIGIN).status_code == 404
        r = alice.post(f"/api/conversations/{cid}/ticket-note", headers=ORIGIN)
        assert r.status_code == 200 and r.json()["note"].startswith("Issue: Print Spooler stopped."), r.text
        prompt = seen[-1]["messages"][1]["content"]
        assert seen[-1]["messages"][0]["content"] == summaries.NOTE_SYSTEM
        assert "#4411 ACME" in prompt and "<command_log>" in prompt and "| WEB01 | remote_powershell | always-allowed |" in prompt
        assert "AGENT RAN on WEB01, SQL01" in prompt and "minutes" in prompt
        assert admin.post(f"/api/conversations/{cid}/ticket-note", headers=ORIGIN).status_code == 200  # admins may too
        empty = alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": conn}).json()
        assert alice.post(f"/api/conversations/{empty['id']}/ticket-note", headers=ORIGIN).status_code == 400

        # ---- compaction: a long chat is summarised once it fills compact_at of the context window
        db.ex("UPDATE provider_connections SET meta=? WHERE id=?", (json.dumps({"context": 3000}), conn))  # ~9,000 chars
        assert admin.put("/api/settings", json={"compact_at": 2}, headers=ORIGIN).status_code == 400
        assert admin.put("/api/settings", json={"compact_at": 0.5}, headers=ORIGIN).status_code == 200
        long = alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": conn}).json()["id"]
        for i in range(4):
            turn(alice, long, f"question {i}: " + "lorem ipsum " * 150)
        c = db.one("SELECT summary, summary_count FROM conversations WHERE id=?", (long,))
        assert c["summary"].startswith("SUMMARY-OK") and c["summary_count"] > 0, c
        last = [m for m in seen if m["messages"][0]["content"] != summaries.COMPACT_SYSTEM][-1]["messages"]
        flat = json.dumps(last)
        assert "<earlier_conversation_summary>" in flat and "SUMMARY-OK" in flat and "question 0" not in flat, flat[:500]
        assert "question 3" in flat
        assert alice.get(f"/api/conversations/{long}").json()["summary_count"] == c["summary_count"]
        # /compact between turns folds in everything so far
        with alice.websocket_connect(f"/ws/conversations/{long}", headers=ORIGIN) as ws:
            ws.receive_json()
            ws.send_json({"type": "compact"})
            while ws.receive_json()["type"] != "compacted":
                pass
        n_msgs = db.one("SELECT count(*) AS n FROM messages WHERE conversation_id=?", (long,))["n"]
        assert db.one("SELECT summary_count FROM conversations WHERE id=?", (long,))["summary_count"] == n_msgs
        turn(alice, long, "after compact")
        user_msgs = [m for m in seen[-1]["messages"] if m["role"] == "user"]
        assert len(user_msgs) == 1 and "SUMMARY-OK" in user_msgs[0]["content"] and "after compact" in user_msgs[0]["content"]
        db.ex("UPDATE provider_connections SET meta=? WHERE id=?", (json.dumps({"context": 32000}), conn))

        # ---- default model: no alias fallback; the admin's default with its connection; else the first model
        first = alice.get("/api/models").json()["connections"][0]
        c = alice.post("/api/conversations", json={}).json()
        assert (c["model"], c["connection_id"]) == (first["models"][0]["id"], first["id"]), c  # first model, first connection
        assert c["model"] not in ("sonnet", "opus", "haiku")
        assert admin.put("/api/settings", json={"default_model": "strong-mock", "default_connection_id": 99999},
                         headers=ORIGIN).status_code == 400
        assert admin.put("/api/settings", json={"default_model": "strong-mock", "default_connection_id": conn},
                         headers=ORIGIN).status_code == 200
        c = alice.post("/api/conversations", json={}).json()
        assert (c["model"], c["connection_id"]) == ("strong-mock", conn), c
        admin.put("/api/settings", json={"default_model": "fast-mock", "default_connection_id": None}, headers=ORIGIN)
        assert alice.post("/api/conversations", json={}).json()["connection_id"] == conn  # found in the list
        assert alice.patch(f"/api/conversations/{c['id']}", json={"model": " "}).status_code == 400

        # ---- Auto: a fast and a strong model from a shared connection
        personal = alice.post("/api/providers/connections", json={"kind": "openai", "api_key": "k"})
        if personal.status_code == 200:
            r = admin.put("/api/settings", json={"auto_models": {"fast": {"connection_id": personal.json()["id"], "model": "x"},
                                                                "strong": {"connection_id": conn, "model": "y"}}}, headers=ORIGIN)
            assert r.status_code == 400
        assert alice.get("/api/models").json()["auto"] is None
        r = admin.put("/api/settings", json={"auto_models": {"fast": {"connection_id": conn, "model": "fast-mock"},
                                                            "strong": {"connection_id": conn, "model": "strong-mock"}}}, headers=ORIGIN)
        assert r.status_code == 200, r.text
        auto = alice.get("/api/models").json()["auto"]
        assert auto == {"id": "tether:auto", "fast": "fast-mock", "strong": "strong-mock"}, auto
        ac = alice.post("/api/conversations", json={"model": "tether:auto", "host_ids": [hosts["WEB01"]]}).json()["id"]

        n = len(seen)
        turn(alice, ac, "list the hostname")  # nothing that needs thought: the fast model answers
        assert [b["model"] for b in seen[n:]] == ["fast-mock"]
        n = len(seen)
        turn(alice, ac, "why is printing slow?")  # diagnosis: the strong model from the start
        assert [b["model"] for b in seen[n:]] == ["strong-mock"]

        n = len(seen)
        events = turn(alice, ac, "the spooler thing", approve_with("approve"))  # the fast model proposes a change
        models_used = [b["model"] for b in seen[n:]]
        assert models_used[:2] == ["fast-mock", "strong-mock"] and "fast-mock" not in models_used[1:], models_used
        assert any(e["type"] == "discard_live" for e in events)
        assert any(e["type"] == "notice" and "switching to strong-mock because a change is coming" in e["text"] for e in events)
        stored = alice.get(f"/api/conversations/{ac}").json()["messages"]
        assert all(m["meta"].get("model") in (None, "strong-mock") for m in stored[-2:]), stored[-2:]

        n = len(seen)
        events = turn(alice, ac, "list fallback")  # the fast model is down: the strong one answers
        assert [b["model"] for b in seen[n:]] == ["fast-mock", "strong-mock"], [b["model"] for b in seen[n:]]
        assert any(e["type"] == "notice" and "trying the other model" in e["text"] for e in events)
        assert not any(e["type"] == "error" for e in events)
        usage = db.q("SELECT model FROM usage WHERE conversation_id=? ORDER BY id", (ac,))
        assert {u["model"] for u in usage} <= {"fast-mock", "strong-mock"}  # usage names the model actually used

        # Auto without a pair set up says so
        admin.put("/api/settings", json={"auto_models": None}, headers=ORIGIN)
        events = turn(alice, ac, "hello")
        assert any(e["type"] == "error" and "Auto isn't set up" in e["message"] for e in events), events

    server.should_exit = True
    print("v1.2: all checks passed")


if __name__ == "__main__":
    main()
