"""Messages sent while the agent works, stopping one command, the plan, snapshots and the activity feed.
python -m tests.test_chat_flow   (from backend/)

The server is a fake connect-back session whose slow commands run until they are released or cancelled; the model
is a scripted OpenAI-compatible mock that records every request.
"""
import asyncio
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(SECRET_KEY="v" * 40, ADMIN_PASSWORD="first-admin-pass-1", DATA_DIR=tempfile.mkdtemp(prefix="hz-flow-"),
                  COOKIE_SECURE="false", REQUIRE_MFA="false", ADMIN_ALLOWED_CIDRS="", ALLOW_INSECURE_AGENT="true",
                  HATZ_API_KEY="")

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import agent, db, summaries
from app import remote as R
from app.main import app

ORIGIN = {"origin": "http://testserver"}
seen: list[dict] = []
ran: list[str] = []  # commands the fake server started
go = threading.Event()  # releases a slow command
talk = threading.Event()  # releases a slow model reply


class FakeSession(R.AgentSession):
    """Runs through the real locking and cancelling in AgentSession.run; only the far end is made up."""

    def __init__(self, host, info):
        super().__init__(host, None, info, "alice", "10.0.0.9")
        self.work: dict[str, asyncio.Task] = {}

    async def send(self, msg):
        if msg["type"] == "exec":
            ran.append(msg["command"])
            self.work[msg["id"]] = asyncio.ensure_future(self._far_end(msg))
        elif msg["type"] == "cancel" and (t := self.work.get(msg["id"])):
            t.cancel()

    async def _far_end(self, msg):
        try:
            while "Slow" in msg["command"] and not go.is_set():
                await asyncio.sleep(0.01)
            self.deliver({"id": msg["id"], "output": f"ok: {msg['command']}", "error_count": 0, "exit_code": 0, "duration_ms": 5})
        except asyncio.CancelledError:
            self.deliver({"id": msg["id"], "output": "half", "error_count": 0, "duration_ms": 5, "cancelled": True})

    async def close(self, reason, again=False):
        self.closed.set()


# ---------------------------------------------------------------- scripted model ----
mock = FastAPI()


def ps(i, command):
    return {"index": i, "id": f"call_{len(seen)}_{i}", "type": "function",
            "function": {"name": "remote_powershell", "arguments": json.dumps({"command": command, "purpose": "test"})}}


def plan(i, *steps):
    return {"index": i, "id": f"plan_{len(seen)}_{i}", "type": "function", "function": {
        "name": "update_plan", "arguments": json.dumps({"steps": [{"text": t, "status": s} for t, s in steps]})}}


SCRIPT = {  # first word of the newest typed message -> tool calls, given once
    "batch": lambda: [ps(0, "Get-Slow1"), ps(1, "Restart-Service A"), plan(2, ("Look", "done"), ("Fix", "doing")), ps(3, "Get-Service B")],
    "slow": lambda: [ps(0, "Get-Slow2")],
    "change": lambda: [ps(0, "Restart-Service C")],
    "modeflip": lambda: [ps(0, "Get-Slow3"), ps(1, "Restart-Service D")],
    "halfway": lambda: [ps(0, "Get-Quick"), ps(1, "Get-Slow4"), ps(2, "Restart-Service E")],
    "badplan": lambda: [{"index": 0, "id": f"bad_{len(seen)}", "type": "function", "function": {"name": "update_plan", "arguments": "{\"steps\": \"x\"}"}}],
}


def texts(m):
    """What a message says, without the time Tether puts before the engineer's words."""
    c = m["content"]
    parts = [c] if isinstance(c, str) else [p.get("text", "") for p in c or [] if p.get("type") == "text"]
    return [re.sub(r"(?m)^\[\d{4}-\d\d-\d\d \d\d:\d\d UTC\] ", "", p) for p in parts]


@mock.get("/v1/models")
def models():
    return {"data": [{"id": "gpt-mock"}]}


@mock.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    seen.append(body)
    msgs = body["messages"]
    # What the model has not answered yet: everything after its own last message.
    last = max((i for i, m in enumerate(msgs) if m["role"] == "assistant"), default=-1)
    new = " ".join(t for m in msgs[last + 1:] if m["role"] == "user" for t in texts(m))
    calls = SCRIPT[new.split()[0]]() if new.split() and new.split()[0] in SCRIPT else None

    async def gen():
        def line(d, fin=None):
            return f"data: {json.dumps({'choices': [{'delta': d, 'finish_reason': fin}]})}\n\n"
        if new.startswith("ramble"):
            yield line({"content": "Half a thought"})
            while not talk.is_set():
                await asyncio.sleep(0.01)
        if new.startswith("explode"):
            raise RuntimeError("boom")
        yield line({"tool_calls": calls}, "tool_calls") if calls else line({"content": f"answer to: {new or 'results'}"}, "stop")
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


# ------------------------------------------------------------------------ helpers ----
def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Page:
    """One open chat page."""

    def __init__(self, c, cid):
        self.cm = c.websocket_connect(f"/ws/conversations/{cid}", headers=ORIGIN)

    def __enter__(self):
        self.ws = self.cm.__enter__()
        self.snap = self.ws.receive_json()
        assert self.snap["type"] == "snapshot"
        return self

    def __exit__(self, *a):
        return self.cm.__exit__(*a)

    def send(self, **m):
        self.ws.send_json(m)

    def say(self, text, **m):
        self.send(type="user_message", text=text, **m)

    def until(self, kind, **match):
        got = []
        while True:
            ev = self.ws.receive_json()
            got.append(ev)
            if ev["type"] == kind and all(ev.get(k) == v for k, v in match.items()):
                return got


def of(events, kind):
    return [e for e in events if e["type"] == kind]


def wait_for(fn, what):
    for _ in range(500):
        if fn():
            return
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


def reset():
    seen.clear(), ran.clear(), go.clear(), talk.clear()


def main():
    port = free_port()
    threading.Thread(target=lambda: uvicorn.run(mock, host="127.0.0.1", port=port, log_level="critical"), daemon=True).start()
    with TestClient(app) as admin:
        assert admin.post("/api/login", json={"username": "admin", "password": "first-admin-pass-1"}).status_code == 200
        wait_for(lambda: socket.socket().connect_ex(("127.0.0.1", port)) == 0, "the mock model")
        r = admin.post("/api/providers/connections", json={"scope": "shared", "kind": "custom", "label": "Mock",
                                                           "base_url": f"http://127.0.0.1:{port}/v1"})
        assert r.status_code == 200, r.text
        me = db.one("SELECT id FROM users WHERE username='admin'")["id"]
        info = {"ComputerName": "WEB01", "OS": "Windows Server", "Elevated": True}
        host = R.upsert_host(info, me)
        R.remote.sessions[host["id"]] = FakeSession(host, info)

        def new(mode="approve"):
            return admin.post("/api/conversations", json={"model": "gpt-mock", "mode": mode, "host_id": host["id"]}).json()["id"]

        # ---- a message sent mid-command: the command finishes, the rest is skipped, the model reads the message
        cid = new("auto")
        with Page(admin, cid) as p, Page(admin, cid) as other:
            p.say("batch please", nonce="n1")
            evs = p.until("tool_running")
            assert of(evs, "accepted")[0]["nonce"] == "n1"
            assert of(evs, "user_message")[0]["text"] == "batch please"
            p.say("wait, wrong server", nonce="n2")
            q = p.until("queue")[-1]["queue"]
            assert [m["text"] for m in q] == ["wait, wrong server"] and not q[0]["held"]
            p.say("wait, wrong server", nonce="n2")  # the page sends it again after a dropped connection
            assert p.until("accepted")[-1]["nonce"] == "n2"
            assert len(agent.runners.get(cid).queue()) == 1, "a resend was queued twice"
            with Page(admin, cid) as late:  # a page opened now sees all of it
                s = late.snap
                assert s["running"] and len(s["active"]) == 1 and len(s["queue"]) == 1 and s["messages"][0]["role"] == "user"
                assert "n2" in s["accepted"]
            go.set()
            evs = p.until("turn_end")
            assert evs[-1]["outcome"] == "done"
            assert ran == ["Get-Slow1"], f"commands after the message still ran: {ran}"
            skipped = [e for e in of(evs, "tool_result") if e.get("skipped")]
            assert len(skipped) == 2 and all("Not run" in e["output"] and not e["is_error"] for e in skipped)
            assert of(evs, "plan")[-1]["plan"][1] == {"text": "Fix", "status": "doing"}, "the plan only shows: it isn't skipped"
            order = [m["role"] for m in seen[1]["messages"]]
            assert order[-5:] == ["tool"] * 4 + ["user"], order
            assert texts(seen[1]["messages"][-1]) == ["wait, wrong server"]
            assert "wait, wrong server" in str(of(evs, "assistant_message")[-1]["content"])
            assert [e["text"] for e in of(other.until("turn_end"), "user_message")] == ["batch please", "wait, wrong server"], "second tab"
        rows = db.q("SELECT command, decision FROM audit WHERE conversation_id=?", (cid,))
        assert [r["command"] for r in rows] == ["Get-Slow1"], rows
        assert admin.get(f"/api/conversations/{cid}").json()["messages"][-1]["role"] == "assistant"
        assert "messages" not in admin.get(f"/api/conversations/{cid}?messages=false").json()

        # ---- a message sent while the last answer is being written starts another round, not a lost message
        reset()
        cid = new()
        with Page(admin, cid) as p:
            p.say("ramble on")
            p.until("text_delta")
            p.say("and another thing")
            p.until("queue")
            with Page(admin, cid) as late:
                assert late.snap["live"] == "Half a thought", "a reply being written must survive a reload"
            talk.set()
            evs = p.until("turn_end")
            assert len(of(evs, "assistant_message")) == 2 and len(of(evs, "turn_end")) == 1
            assert "and another thing" in str(of(evs, "assistant_message")[-1]["content"])
            assert p.snap["queue"] == [] and agent.runners.get(cid).queue() == []

        # ---- Stop holds what is waiting: nothing starts by itself, and it can be edited, removed or sent
        reset()
        cid = new()
        with Page(admin, cid) as p:
            p.say("slow one")
            p.until("tool_running")
            for t in ("first", "second", "third"):
                p.say(t)
                p.until("queue")
            p.send(type="stop")
            evs = p.until("turn_end")
            assert evs[-1]["outcome"] == "stopped"
            q = of(evs, "queue")[-1]["queue"]
            assert [m["text"] for m in q] == ["first", "second", "third"] and all(m["held"] for m in q)
            time.sleep(0.2)
            assert not agent.runners.get(cid).running and len(seen) == 1, "a stopped chat started again"
            a = db.one("SELECT * FROM audit WHERE conversation_id=?", (cid,))
            assert a and a["command"] == "Get-Slow2" and not a["ok"] and "stopped" in a["output"], "a stopped command left no audit row"
            p.send(type="queue_edit", id=q[0]["id"])
            assert p.until("queue_returned")[-1]["text"] == "first"
            p.send(type="queue_remove", id=q[1]["id"])
            p.until("queue")
            p.send(type="queue_remove", id=q[1]["id"])
            assert "already read" in p.until("error")[-1]["message"]
            # A new message doesn't drag the held one along.
            p.say("fresh start")
            p.until("turn_end")
            assert "third" not in json.dumps(seen[-1]["messages"])
            assert [m["text"] for m in agent.runners.get(cid).queue()] == ["third"]
            p.send(type="queue_send")
            evs = p.until("turn_end")
            assert "answer to: third" in str(of(evs, "assistant_message")[-1]["content"])

        # ---- after a stop, each command's record says what happened to it
        reset()
        cid = new("auto")
        with Page(admin, cid) as p:
            p.say("halfway")
            wait_for(lambda: "Get-Slow4" in ran, "the second command")
            p.send(type="stop")
            evs = p.until("turn_end")
            shown = [e["output"] for e in of(evs, "tool_result")]
            stored = admin.get(f"/api/conversations/{cid}").json()["messages"][-1]
            kept = [b["content"] for b in stored["content"]]
            for got in (shown, kept):
                assert "ok: Get-Quick" in got[0] and "may have done part" in got[1] and got[2].startswith("Not run"), got
            assert [m.get("decision") for m in stored["meta"]["tools"].values()] == ["auto (read-only)", "stopped", "not run"]
            assert ran == ["Get-Quick", "Get-Slow4"]
            p.say("next")  # and the model gets exactly that
            p.until("turn_end")
            assert [m["content"].removeprefix("ERROR: ") for m in seen[-1]["messages"] if m["role"] == "tool"] == kept

        # ---- a stop on the heels of a message never loses the message
        reset()
        cid = new()
        with Page(admin, cid) as p:
            p.say("slow start")
            p.send(type="stop")
            p.until("turn_end")
            assert "slow start" in str(admin.get(f"/api/conversations/{cid}").json()["messages"][0]["content"])

        # ---- held through a restart
        db.ex("INSERT INTO queued_messages(conversation_id,username,text,created_at) VALUES(?,?,?,?)", (cid, "admin", "left over", 0))
        agent.runners.drop(cid)
        with Page(admin, cid) as p:
            assert [(m["text"], m["held"]) for m in p.snap["queue"]] == [("left over", True)] and not p.snap["running"]

        # ---- a half-written answer is kept when stopped; an error holds the queue too and stays on the page
        reset()
        cid = new()
        with Page(admin, cid) as p:
            p.say("ramble more")
            p.until("text_delta")
            p.send(type="stop")
            evs = p.until("turn_end")
            assert "Half a thought" in str(of(evs, "assistant_message")[-1]["content"])
            p.say("explode now")
            evs = p.until("turn_end")
            assert evs[-1]["outcome"] == "failed"
        with Page(admin, cid) as p:
            assert any(n["error"] and n["after"] == 3 for n in p.snap["notices"]), p.snap["notices"]
            assert "Half a thought" in str(p.snap["messages"][1]["content"])

        # ---- stop one command: the agent is told and carries on
        reset()
        cid = new()
        with Page(admin, cid) as p:
            p.say("slow again")
            tid = p.until("tool_running")[-1]["tool_use_id"]
            p.send(type="stop_command", tool_use_id="someone-elses")
            p.send(type="stop_command", tool_use_id=tid)
            evs = p.until("turn_end")
            res = of(evs, "tool_result")[0]
            assert res["stopped"] and res["is_error"] and "half" in res["output"] and "carry on without it" in res["output"]
            assert evs[-1]["outcome"] == "done" and len(seen) == 2

        # ---- a command waiting behind another chat's command can be stopped without ever running
        reset()
        a, b = new(), new()
        with Page(admin, a) as pa, Page(admin, b) as pb:
            pa.say("slow a")
            pa.until("tool_running")
            pb.say("slow b")
            tid = pb.until("tool_running")[-1]["tool_use_id"]
            pb.send(type="stop_command", tool_use_id=tid)
            assert "nothing was run" in of(pb.until("turn_end"), "tool_result")[0]["output"]
            assert ran == ["Get-Slow2"], ran
            go.set()
            pa.until("turn_end")
            pa.say("slow a2")  # the session's lock was given back
            pa.until("turn_end")

        # ---- an approval: a message neither approves nor denies; the approved command still runs
        reset()
        cid = new()
        with Page(admin, cid) as p:
            p.say("change it")
            ev = p.until("approval_request")[-1]
            p.say("yes approve go ahead")
            p.until("queue")
            time.sleep(0.1)
            assert ran == [] and agent.runners.get(cid).pending, "a message was taken as approval"
            with Page(admin, cid) as late:
                assert late.snap["pending_approvals"][0]["approval_id"] == ev["approval_id"]
            p.send(type="approval", approval_id=ev["approval_id"], decision="approve")
            p.until("turn_end")
            assert ran == ["Restart-Service C"]

        # ---- switching Auto off applies to the very next command, not the next round
        reset()
        cid = new("auto")
        with Page(admin, cid) as p:
            p.say("modeflip")
            p.until("tool_running")
            assert admin.patch(f"/api/conversations/{cid}", json={"mode": "approve"}).status_code == 200
            go.set()
            ev = p.until("approval_request")[-1]
            assert ev["command"] == "Restart-Service D" and ran == ["Get-Slow3"]
            p.send(type="approval", approval_id=ev["approval_id"], decision="deny")
            p.until("turn_end")

        # ---- limits, bad input, a plan that isn't one
        reset()
        cid = new()
        with Page(admin, cid) as p:
            p.say("badplan")
            assert of(p.until("turn_end"), "tool_result")[0]["is_error"]
            p.say("slow")
            p.until("tool_running")
            for i in range(agent.MAX_QUEUED):
                p.say(f"m{i}")
                p.until("queue")
            p.say("one too many", nonce="over")
            err = p.until("error")[-1]
            assert err["nonce"] == "over" and "already waiting" in err["message"]
            for bad in ({"type": "queue_remove", "id": "1 OR 1=1"}, {"type": "queue_edit", "id": None}, {"type": "stop_command", "tool_use_id": 5}):
                p.send(**bad)
            p.send(type="stop")
            p.until("turn_end")
        assert agent.clean_plan([{"text": " a ", "status": "nope"}, {"text": ""}, "x", {"status": "done"}]) == [{"text": "a", "status": "todo"}]
        assert len(agent.clean_plan([{"text": "s" * 999, "status": "done"}] * 50)) == 20

        # ---- files on a waiting message: freed when it is edited, deleted when it is removed
        cid = new()
        up = lambda n: admin.post(f"/api/attachments?name={n}", content=b"hello there", headers={"content-type": "application/octet-stream"}).json()
        with Page(admin, cid) as p:
            p.say("slow files")
            p.until("tool_running")
            f1, f2 = up("one.txt"), up("two.txt")
            assert "id" in f1, f1
            p.say("with file", attachments=[f1["id"]])
            q = p.until("queue")[-1]["queue"]
            p.send(type="queue_edit", id=q[0]["id"])
            back = p.until("queue_returned")[-1]
            assert back["files"][0]["id"] == f1["id"]
            assert db.one("SELECT conversation_id FROM attachments WHERE id=?", (f1["id"],))["conversation_id"] is None
            p.say("other", attachments=[f2["id"]])
            wait_for(lambda: agent.runners.get(cid).queue(), "the second message to be queued")
            q = agent.runners.get(cid).queue()
            p.send(type="queue_remove", id=q[0]["id"])
            p.until("queue")
            wait_for(lambda: not db.one("SELECT 1 AS x FROM attachments WHERE id=?", (f2["id"],)), "the file to be deleted")
            p.send(type="stop")
            p.until("turn_end")

        # ---- the activity feed: your own chats only
        r = admin.post("/api/users", json={"username": "bob", "role": "admin"})
        with TestClient(app) as bob:
            pw = r.json()["temporary_password"]
            assert bob.post("/api/login", json={"username": "bob", "password": pw}).status_code == 200
            assert bob.post("/api/password", json={"current": pw, "new": "bob-real-pass-1"}).status_code == 200
            reset()
            cid = new()
            with admin.websocket_connect("/ws/activity", headers=ORIGIN) as mine, bob.websocket_connect("/ws/activity", headers=ORIGIN) as his:
                assert mine.receive_json() == {"type": "activity", "chats": []} == his.receive_json()
                with Page(admin, cid) as p, Page(bob, cid) as watching:
                    p.say("change c")
                    ev = p.until("approval_request")[-1]
                    states = [mine.receive_json() for _ in range(2)]
                    assert [s["state"] for s in states] == ["running", "waiting"] and states[1]["title"] == "change c"
                    assert states[1]["ask"] == "test" and 0 <= states[1]["now"] - states[1]["since"] < 5 and "since" not in states[0], states
                    assert "owner_id" not in states[0]
                    assert [c["waiting"] for c in admin.get("/api/conversations").json() if c["id"] == cid] == [True]
                    # An admin may read the chat, but not steer it.
                    for m in ({"type": "queue_send"}, {"type": "stop_command", "tool_use_id": "x"}, {"type": "queue_remove", "id": 1},
                              {"type": "user_message", "text": "hi"}, {"type": "stop"}):
                        watching.send(**m)
                        assert "Only the person" in watching.until("error")[-1]["message"]
                    with admin.websocket_connect("/ws/activity", headers=ORIGIN) as again:
                        late = again.receive_json()["chats"]
                        assert [c["state"] for c in late] == ["waiting"] and late[0]["since"] == states[1]["since"] == ev["asked"], late
                    p.send(type="approval", approval_id=ev["approval_id"], decision="deny")
                    p.until("turn_end")
                    states = [mine.receive_json() for _ in range(2)]
                    assert [s["state"] for s in states] == ["running", "idle"] and states[1]["outcome"] == "done"
                assert agent.watchers[me] and all(q.empty() for q in agent.watchers[r.json()["id"]]), "bob was told about someone else's chat"
            wait_for(lambda: not agent.watchers, "watchers to be cleaned up")
        for headers in ({"origin": "https://evil.example"}, {}):
            try:
                with (admin if headers else TestClient(app)).websocket_connect("/ws/activity", headers=headers or ORIGIN) as ws:
                    ws.receive_json()
                raise AssertionError("activity feed opened without a right to it")
            except WebSocketDisconnect:
                pass

        # ---- the ticket note's transcript: intentions and skipped commands are not actions
        t = summaries.transcript(
            [{"role": "assistant", "content": [{"type": "tool_use", "id": "p", "name": "update_plan", "input": {"steps": [{"text": "Restart it", "status": "done"}]}},
                                               {"type": "tool_use", "id": "k", "name": "remote_powershell", "input": {"command": "Restart-Service X"}}]},
             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "p", "content": "Shown to the engineer."},
                                          {"type": "tool_result", "tool_use_id": "k", "content": agent.SKIPPED}]}],
            {"k": {"skipped": True, "decision": "skipped"}})
        assert "Restart it" not in t and "Shown to" not in t and "NOT RUN" in t and "AGENT RAN" not in t, t

        # ---- deleting a chat takes its waiting messages along
        db.ex("INSERT INTO queued_messages(conversation_id,username,text,created_at) VALUES(?,?,?,?)", (cid, "admin", "x", 0))
        assert admin.delete(f"/api/conversations/{cid}").status_code == 200
        assert not db.one("SELECT 1 AS x FROM queued_messages WHERE conversation_id=?", (cid,))
    print("chat flow: all checks passed")


if __name__ == "__main__":
    main()
