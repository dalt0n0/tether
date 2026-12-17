"""Providers, per-user ownership and the admin panel API.  python tests/test_multiuser.py

Runs mock OpenAI-compatible (Chat Completions) and ChatGPT (Responses) servers, then drives real agent turns
through each adapter, including a tool call and its result.
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(SECRET_KEY="m" * 40, ADMIN_PASSWORD="first-admin-pass-1", DATA_DIR=tempfile.mkdtemp(prefix="hz-multi-"),
                  COOKIE_SECURE="false", REQUIRE_MFA="false", ADMIN_ALLOWED_CIDRS="", ALLOW_INSECURE_AGENT="true",
                  HATZ_API_KEY="")

import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import StreamingResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402
from app.security import encrypt  # noqa: E402

mock = FastAPI()
seen: dict[str, list] = {"chat": [], "responses": []}


def sse(events):
    async def gen():
        for e in events:
            yield f"data: {json.dumps(e)}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@mock.get("/v1/models")
def models():
    return {"data": [{"id": "gpt-mock", "object": "model"}, {"id": "text-embedding-3-small"}]}


@mock.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    seen["chat"].append(body)
    tool_msgs = [m for m in body["messages"] if m["role"] == "tool"]
    if not tool_msgs:
        args = json.dumps({"type": "table", "title": "Mock", "data": [{"a": 1}]})
        return sse([{"choices": [{"delta": {"content": "Charting. "}}]},
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "render_chart", "arguments": args[:10]}}]}}]},
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": args[10:]}}]}, "finish_reason": "tool_calls"}]},
                    {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 20}}])
    return sse([{"choices": [{"delta": {"content": "Done: " + tool_msgs[-1]["content"][:30]}, "finish_reason": "stop"}]},
                {"choices": [], "usage": {"prompt_tokens": 150, "completion_tokens": 10}}])


@mock.post("/v1/responses")
async def responses(req: Request):
    body = await req.json()
    seen["responses"].append(body)
    assert req.headers["authorization"] == "Bearer chatgpt-access", req.headers
    outputs = [i for i in body["input"] if i.get("type") == "function_call_output"]
    if not outputs:
        item = {"type": "function_call", "call_id": "fc_1", "name": "list_hosts", "arguments": "{}"}
        return sse([{"type": "response.output_item.added", "item": item},
                    {"type": "response.completed", "response": {"output": [item], "usage": {"input_tokens": 50, "output_tokens": 5}}}])
    text = "Hosts checked."
    return sse([{"type": "response.output_text.delta", "delta": text},
                {"type": "response.completed", "response": {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
                                                            "usage": {"input_tokens": 70, "output_tokens": 4}}}])


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def login(c, user, pw):
    r = c.post("/api/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return c


def new_user(admin, name, role="operator"):
    r = admin.post("/api/users", json={"username": name, "role": role})
    assert r.status_code == 200, r.text
    c = TestClient(app)
    c.__enter__()
    login(c, name, r.json()["temporary_password"])
    assert c.post("/api/password", json={"current": r.json()["temporary_password"], "new": f"{name}-real-pass-1"}).status_code == 200
    return c, r.json()["id"]


def run_turn(c, cid, text):
    with c.websocket_connect(f"/ws/conversations/{cid}", headers={"origin": "http://testserver"}) as ws:
        ws.receive_json()  # snapshot
        ws.send_json({"type": "user_message", "text": text})
        events = []
        while True:
            ev = ws.receive_json()
            events.append(ev)
            if ev["type"] == "turn_end":
                return events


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
    base = f"http://127.0.0.1:{port}/v1"

    with TestClient(app) as admin:
        login(admin, "admin", "first-admin-pass-1")
        alice, alice_id = new_user(admin, "alice")
        bob, bob_id = new_user(admin, "bob")

        # ---- shared mode (default): only admins add connections; users see them
        assert admin.get("/api/admin/providers").json()["mode"] == "shared"
        assert alice.post("/api/providers/connections", json={"scope": "shared", "kind": "openai", "api_key": "k"}).status_code == 403
        assert alice.post("/api/providers/connections", json={"scope": "personal", "kind": "openai", "api_key": "k"}).status_code == 400
        assert admin.post("/api/providers/connections", json={"scope": "shared", "kind": "chatgpt"}).status_code == 400  # personal only
        r = admin.post("/api/providers/connections", json={"scope": "shared", "kind": "openai", "label": "Team OpenAI",
                                                           "api_key": "sk-shared", "base_url": base})
        assert r.status_code == 200, r.text
        shared_id = r.json()["id"]
        assert "sk-shared" not in json.dumps(admin.get("/api/providers/connections?scope=shared").json())
        assert alice.get("/api/providers/connections?scope=shared").status_code == 403
        m = alice.get("/api/models").json()
        assert [x["id"] for x in m["connections"][0]["models"]] == ["gpt-mock"], m  # embeddings filtered out

        # ---- a real turn through the Chat Completions adapter, with a tool round trip
        conv = alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": shared_id}).json()
        events = run_turn(alice, conv["id"], "chart something")
        assert not [e for e in events if e["type"] == "error"], events
        assert any(e["type"] == "tool_result" and e["tool_use_id"] == "call_1" for e in events)
        final = [e for e in events if e["type"] == "assistant_message"][-1]["content"]
        assert final[0]["text"].startswith("Done: Chart 'Mock'"), final
        second = seen["chat"][-1]["messages"]
        assert second[0]["role"] == "system" and second[2]["tool_calls"][0]["id"] == "call_1"
        assert second[3] == {"role": "tool", "tool_call_id": "call_1", "content": "Chart 'Mock' is shown to the user."}
        assert seen["chat"][-1]["max_completion_tokens"] > 0 and seen["chat"][-1]["tools"][0]["type"] == "function"

        # ---- privacy: bob can't read, drive or reuse alice's things
        assert bob.get(f"/api/conversations/{conv['id']}").status_code == 404
        assert bob.patch(f"/api/conversations/{conv['id']}", json={"title": "x"}).status_code == 404
        assert bob.get("/api/conversations").json() == []
        from starlette.websockets import WebSocketDisconnect
        try:
            with bob.websocket_connect(f"/ws/conversations/{conv['id']}", headers={"origin": "http://testserver"}):
                raise AssertionError("bob joined alice's chat")
        except WebSocketDisconnect as e:
            assert e.code == 4401
        assert admin.get(f"/api/conversations/{conv['id']}").json()["owner"] == "alice"

        # ---- deleting chats: only the owner or an admin; admins list one person's chats from Usage
        alice_id = conv["owner_id"]
        assert bob.get(f"/api/conversations?owner={alice_id}").json() == []  # not an admin: own chats only
        assert [c["id"] for c in admin.get(f"/api/conversations?owner={alice_id}").json()] == [conv["id"]]
        spare = alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": shared_id}).json()
        assert bob.delete(f"/api/conversations/{spare['id']}").status_code == 404
        assert alice.delete(f"/api/conversations/{spare['id']}").status_code == 200
        assert alice.get(f"/api/conversations/{spare['id']}").status_code == 404
        tmp = alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": shared_id}).json()
        assert admin.delete(f"/api/conversations/{tmp['id']}").status_code == 200
        assert db.one("SELECT count(*) AS n FROM messages WHERE conversation_id=?", (tmp["id"],))["n"] == 0
        logged = db.q("SELECT username, command FROM audit WHERE tool='chats' ORDER BY id")
        assert logged[-1]["username"] == "admin" and "owned by alice" in logged[-1]["command"], logged

        # ---- personal mode with an allowed list
        r = admin.put("/api/admin/providers", json={"mode": "personal", "allowed": ["openai", "chatgpt"]})
        assert r.status_code == 200, r.text
        assert alice.get("/api/models").json()["connections"] == []  # shared ones don't apply any more
        assert alice.post("/api/providers/connections", json={"kind": "anthropic", "api_key": "k"}).status_code == 400
        r = alice.post("/api/providers/connections", json={"kind": "openai", "api_key": "sk-alice", "base_url": "http://169.254.169.254"})
        assert r.status_code == 200 and r.json()["base_url"] == "", r.text  # personal connections can't redirect requests
        alice_conn = r.json()["id"]
        assert bob.put(f"/api/providers/connections/{alice_conn}", json={"api_key": "steal"}).status_code == 404
        assert bob.post("/api/conversations", json={"connection_id": alice_conn}).status_code == 400

        # ---- ChatGPT plan through the Responses adapter (tokens injected; sign-in is OpenAI's side)
        r = bob.post("/api/providers/connections", json={"kind": "chatgpt"})
        assert r.status_code == 200, r.text
        gid = r.json()["id"]
        start = bob.post(f"/api/providers/connections/{gid}/chatgpt/start").json()
        assert start["url"].startswith("https://auth.openai.com/api/accounts/authorize?") and "dynamic_agent_client" in start["url"]
        assert "code_challenge_method=S256" in start["url"] and "ext_agent_host_id=urn%3Auuid%3A" in start["url"]
        assert bob.post(f"/api/providers/connections/{gid}/chatgpt/finish",
                        json={"url": "http://127.0.0.1:1455/auth/callback?code=x&state=wrong"}).status_code == 400
        db.ex("UPDATE provider_connections SET secret_enc=?, base_url=? WHERE id=?",
              (encrypt(json.dumps({"access_token": "chatgpt-access", "refresh_token": "r", "expires_at": time.time() + 3600})), base, gid))
        bconv = bob.post("/api/conversations", json={"model": "gpt-mock", "connection_id": gid}).json()
        events = run_turn(bob, bconv["id"], "which hosts?")
        assert not [e for e in events if e["type"] == "error"], events
        final = [e for e in events if e["type"] == "assistant_message"][-1]["content"]
        assert final == [{"type": "text", "text": "Hosts checked."}], final
        req = seen["responses"][-1]
        assert req["store"] is False and req["stream"] is True and req["instructions"]
        assert any(i.get("type") == "function_call_output" and i["call_id"] == "fc_1" for i in req["input"])

        # ---- MCP: personal servers are https, public, and can't shadow shared names
        assert alice.post("/api/mcp?scope=personal", json={"name": "lan", "transport": "http", "url": "https://10.0.0.5/mcp",
                                                          "enabled": False}).status_code == 400
        assert admin.post("/api/mcp", json={"name": "shared1", "transport": "http", "url": "https://example.com/mcp",
                                            "enabled": False}).status_code == 200
        assert alice.post("/api/mcp?scope=personal", json={"name": "shared1", "transport": "http",
                                                          "url": "https://example.com/mcp", "enabled": False}).status_code == 400
        r = alice.post("/api/mcp?scope=personal", json={"name": "mine", "transport": "http", "url": "https://example.com/mcp",
                                                       "enabled": False})
        assert r.status_code == 200, r.text
        assert [s["name"] for s in alice.get("/api/mcp?scope=personal").json()] == ["mine"]
        assert bob.get("/api/mcp?scope=personal").json() == []
        assert bob.delete(f"/api/mcp/{r.json()['id']}").status_code == 404
        shared_list = alice.get("/api/mcp").json()
        assert shared_list[0]["name"] == "shared1" and "url" not in shared_list[0]  # config hidden from non-admins

        # ---- admin panel: usage by user, sessions, sign-in settings, audit
        usage = admin.get("/api/admin/usage").json()
        by = {u["username"]: u for u in usage["users"]}
        assert by["alice"]["input_tokens"] == 250 and by["bob"]["input_tokens"] == 120, by
        assert any(r["provider"] == "chatgpt" and r["username"] == "bob" for r in usage["by_model"])
        assert alice.get("/api/admin/usage").status_code == 403
        assert admin.get("/api/admin/sessions").json() == [] and alice.get("/api/admin/sessions").status_code == 403
        assert admin.put("/api/admin/sso", json={"enabled": True, "tenant_id": "common"}).status_code == 400
        assert admin.put("/api/admin/sso", json={"enabled": True, "tenant_id": "11111111-1111-1111-1111-111111111111",
                                                 "client_id": "22222222-2222-2222-2222-222222222222"}).status_code == 400  # no secret
        r = admin.put("/api/admin/sso", json={"enabled": True, "tenant_id": "11111111-1111-1111-1111-111111111111",
                                              "client_id": "22222222-2222-2222-2222-222222222222", "client_secret": "s3cret",
                                              "password_login": "admins"})
        assert r.status_code == 200 and r.json()["has_client_secret"] and "s3cret" not in r.text, r.text
        assert admin.get("/api/auth/config").json() == {"entra": True, "password_login": "admins"}
        assert alice.post("/api/login", json={"username": "alice", "password": "alice-real-pass-1"}).status_code == 403
        admin.put("/api/admin/sso", json={"enabled": False, "tenant_id": "", "client_id": ""})
        assert admin.get("/api/auth/config").json()["entra"] is False
        assert alice.get("/api/admin/sso").status_code == 403
        actions = [r["command"] for r in admin.get("/api/audit?tool=admin").json()]
        assert any("Microsoft sign-in" in a for a in actions) and any("model providers" in a for a in actions), actions
        assert bob.get("/api/stats").json()["totals"]["tokens"] == 129

        # ---- cross-site requests are refused even with the cookie (a sibling subdomain is "same site")
        for hdrs in ({"origin": "https://evil.example"}, {"sec-fetch-site": "same-site"},
                     {"sec-fetch-site": "cross-site"}, {"origin": "null"}):
            r = alice.post("/api/conversations", json={"title": "x"}, headers=hdrs)
            assert r.status_code == 403 and "Cross-site" in r.text, (hdrs, r.status_code)
        assert alice.post("/api/conversations", json={"title": "same origin"},
                          headers={"origin": "http://testserver", "sec-fetch-site": "same-origin"}).status_code == 200
        assert alice.get("/api/me", headers={"sec-fetch-site": "cross-site"}).status_code == 200  # reads are fine
        r = TestClient(app).post("/api/login", json={"username": "alice", "password": "alice-real-pass-1"},
                                 headers={"origin": "https://evil.example"})
        assert r.status_code == 403  # no login CSRF either

        # ---- only an admin's request may record the public URL the connect command uses (Host is client-chosen)
        db.set_setting("detected_public_url", "http://testserver")
        alice.get("/api/me", headers={"host": "attacker.example"})
        assert db.get_setting("detected_public_url") == "http://testserver"

        # ---- the connect script only ever embeds a plain URL (it runs elevated, inside single quotes)
        from app.main import _SAFE_SERVER
        assert _SAFE_SERVER.match("https://tether.example.com") and _SAFE_SERVER.match("http://10.0.0.5:8000/tether")
        for bad in ("https://x.example/'; Remove-Item C:\\ -Recurse; '", "https://x.example/$(whoami)", "javascript:x"):
            assert not _SAFE_SERVER.match(bad), bad

        # ---- viewers run nothing, so they can't add model connections either
        vic, _ = new_user(admin, "vic", "viewer")
        assert vic.post("/api/providers/connections", json={"scope": "personal", "kind": "openai",
                                                            "api_key": "k"}).status_code == 403
        vic.__exit__(None, None, None)

        # ---- chat settings: an unknown mode is refused; null leaves the NOT NULL fields as they were
        made = alice.post("/api/conversations", json={"title": "fields"}).json()
        pc = made["id"]
        assert alice.patch(f"/api/conversations/{pc}", json={"mode": ""}).status_code == 400
        assert alice.patch(f"/api/conversations/{pc}", json={"title": None, "model": None, "mode": None}).status_code == 200
        got = alice.get(f"/api/conversations/{pc}").json()
        assert got["title"] == "fields" and got["mode"] == "approve" and got["model"] == made["model"], got
        assert made["model"] not in ("sonnet", "opus", "haiku")  # no alias fallback when no model can be listed

        # ---- malformed or oversized socket messages are refused and the socket stays usable
        with alice.websocket_connect(f"/ws/conversations/{pc}", headers={"origin": "http://testserver"}) as ws:
            ws.receive_json()  # snapshot
            ws.send_json({"type": "approval", "approval_id": ["x"], "decision": "approve"})
            ws.send_json({"type": "user_message", "text": 5})
            ws.send_json({"type": "user_message", "text": "x" * 100_001})
            ev = ws.receive_json()
            assert ev["type"] == "error" and "limited" in ev["message"], ev

        # ---- disabling someone closes their open chat socket at the next action
        cid = alice.post("/api/conversations", json={"title": "revoke"}).json()["id"]
        with alice.websocket_connect(f"/ws/conversations/{cid}", headers={"origin": "http://testserver"}) as ws:
            ws.receive_json()  # snapshot
            assert admin.put(f"/api/users/{alice_id}", json={"disabled": True}).status_code == 200
            ws.send_json({"type": "user_message", "text": "still here?"})
            try:
                ev = ws.receive_json()
                closed = False
            except Exception:  # noqa: BLE001 - WebSocketDisconnect
                closed = True
            assert closed, ev
        assert admin.put(f"/api/users/{alice_id}", json={"disabled": False}).status_code == 200
        for c in (alice, bob):
            c.__exit__(None, None, None)
    server.should_exit = True
    print("multi-user tests passed")


if __name__ == "__main__":
    main()
