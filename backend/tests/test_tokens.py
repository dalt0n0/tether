"""Token use: prompt caching per provider, long output shortened for the model, and the compaction ceiling.
python -m tests.test_tokens   (from backend/)

The mock below bills like Anthropic does: it caches only at the marks it is sent, and a call reads from the cache only
what is identical, from the first tool definition on, to a prefix an earlier call marked.
"""
import hashlib
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(SECRET_KEY="t" * 40, ADMIN_PASSWORD="first-admin-pass-1", DATA_DIR=tempfile.mkdtemp(prefix="hz-tokens-"),
                  COOKIE_SECURE="false", REQUIRE_MFA="false", ADMIN_ALLOWED_CIDRS="", ALLOW_INSECURE_AGENT="true",
                  HATZ_API_KEY="")

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient

from app import db, providers, summaries
from app import remote as R
from app.main import app

ORIGIN = {"origin": "http://testserver"}
seen: list[dict] = []
cache: set[str] = set()
usages: list[dict] = []
mock = FastAPI()
HUGE = "\n".join(f"row {i:05d} " + "x" * 40 for i in range(2000))  # about 100,000 characters


class FakeSession(R.AgentSession):
    def __init__(self, host, info):
        super().__init__(host, None, info, "admin", "10.0.0.9")

    async def send(self, msg):
        if msg["type"] == "exec":
            out = HUGE if "Huge" in msg["command"] else f"ok: {msg['command']}"
            self.deliver({"id": msg["id"], "output": out, "error_count": 0, "exit_code": 0, "duration_ms": 5})

    async def close(self, reason, again=False):
        self.closed.set()


def bill(body: dict) -> dict:
    system = body["system"] if isinstance(body["system"], list) else [{"type": "text", "text": body["system"]}]
    blocks = [*body.get("tools", []), *system, *({**b, "_role": m["role"]} for m in body["messages"] for b in m["content"])]
    prefixes, marks, total, h = [], [], 0, hashlib.sha256()
    for i, b in enumerate(blocks):
        raw = json.dumps({k: v for k, v in b.items() if k != "cache_control"}, sort_keys=True)
        h.update(raw.encode())
        total += len(raw) // 4
        prefixes.append((h.hexdigest(), total))
        if "cache_control" in b:
            marks.append(i)
    assert len(marks) <= 4
    read = max((prefixes[j][1] for i in marks for j in range(max(0, i - 19), i + 1) if prefixes[j][0] in cache), default=0)
    wrote = max((prefixes[i][1] for i in marks), default=0) - read if marks else 0
    cache.update(prefixes[i][0] for i in marks)
    return {"input_tokens": total - read - wrote, "cache_read_input_tokens": read, "cache_creation_input_tokens": wrote}


def script(text: str, done: int) -> list[str]:
    """The commands the made-up model runs for a request, by how many results it already has."""
    todo = {"six": [f"Get-Step{i}" for i in range(6)], "huge": ["Get-Huge", "Get-After"], "burn": ["Get-Huge"] * 8}
    plan = next((v for k, v in todo.items() if k in text), [])
    return plan[done:done + 1]


@mock.post("/v1/messages")
@mock.post("/anthropic/v1/messages")
async def anthropic(req: Request):
    body = await req.json()
    marked = "cache_control" in json.dumps(body)
    if marked and body["model"] == "refuses":
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "cache_control: extra inputs"}}, 400)
    if marked and body["model"] == "crashes":
        return JSONResponse({"type": "error", "error": {"type": "api_error", "message": "internal"}}, 500)
    if body["model"] == "always-bad":
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "no such model"}}, 400)
    seen.append(body)
    use = bill(body)
    usages.append(use)
    if body["system"] == summaries.COMPACT_SYSTEM:
        content = {"type": "text", "text": "SUMMARY-OK"}
    else:
        asked = max(i for i, m in enumerate(body["messages"]) if m["role"] == "user" and any(b["type"] == "text" for b in m["content"]))
        text = " ".join(b.get("text", "") for b in body["messages"][asked]["content"])
        run = script(text, sum(m["role"] == "assistant" for m in body["messages"][asked + 1:]))
        content = {"type": "tool_use", "id": f"toolu_{len(seen)}", "name": "remote_powershell", "input": {}} if run \
            else {"type": "text", "text": ""}
    delta = {"type": "text_delta", "text": content.get("text") or "All done."} if content["type"] == "text" else \
        {"type": "input_json_delta", "partial_json": json.dumps({"command": run[0], "purpose": "test"})}
    start = {**content, "text": ""} if content["type"] == "text" else content
    events = [
        {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"],
                                              "content": [], "stop_reason": None, "stop_sequence": None,
                                              "usage": {**use, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": start},
        {"type": "content_block_delta", "index": 0, "delta": delta},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 9}},
        {"type": "message_stop"}]
    return StreamingResponse((f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events), media_type="text/event-stream")


@mock.post("/v1/chat/completions")
async def chat(req: Request):
    seen.append(await req.json())
    return StreamingResponse(iter([
        'data: {"choices":[{"delta":{"content":"Hi."},"finish_reason":"stop"}]}\n\n',
        'data: {"choices":[],"usage":{"prompt_tokens":100,"completion_tokens":2,'
        '"prompt_tokens_details":{"cached_tokens":80,"cache_write_tokens":15}}}\n\n', "data: [DONE]\n\n"]),
        media_type="text/event-stream")


@mock.post("/model/{model_id}/converse")
async def converse(model_id: str, req: Request):
    body = await req.json()
    if "nova" in model_id and "cachePoint" in json.dumps(body):
        return JSONResponse({"message": "You invoked an unsupported model or your request did not allow prompt caching."}, 403)
    seen.append(body)
    return {"output": {"message": {"role": "assistant", "content": [{"text": "Hi."}]}}, "stopReason": "end_turn",
            "usage": {"inputTokens": 5, "outputTokens": 2, "cacheReadInputTokens": 70, "cacheWriteInputTokens": 25}}


def turn(client, cid, text):
    with client.websocket_connect(f"/ws/conversations/{cid}", headers=ORIGIN) as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "text": text})
        events = []
        while not events or events[-1]["type"] != "turn_end":
            events.append(ws.receive_json())
        return events


def of(events, kind):
    return [e for e in events if e["type"] == kind]


def main():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    origin = f"http://127.0.0.1:{port}"
    threading.Thread(target=lambda: uvicorn.run(mock, host="127.0.0.1", port=port, log_level="critical"), daemon=True).start()
    providers._bedrock_url = lambda c, path, control=False: origin + path
    with TestClient(app) as admin:
        assert admin.post("/api/login", json={"username": "admin", "password": "first-admin-pass-1"}).status_code == 200
        while socket.socket().connect_ex(("127.0.0.1", port)):
            time.sleep(0.02)
        me = db.one("SELECT id FROM users WHERE username='admin'")["id"]

        def connect(kind, path="", **extra):
            r = admin.post("/api/providers/connections", json={"scope": "shared", "kind": kind, "api_key": "k", **extra})
            assert r.status_code == 200, r.text
            db.ex("UPDATE provider_connections SET base_url=? WHERE id=?", (origin + path, r.json()["id"]))
            return r.json()["id"]

        def server(name):
            info = {"ComputerName": name, "OS": "Windows Server", "Elevated": True}
            h = R.upsert_host(info, me)
            R.remote.sessions[h["id"]] = FakeSession(h, info)
            return h["id"]

        def new(conn, model="claude-mock", hosts=()):
            c = admin.post("/api/conversations", json={"model": model, "connection_id": conn, "mode": "auto",
                                                       "host_id": hosts[0] if hosts else None}).json()
            if len(hosts) > 1:
                assert admin.patch(f"/api/conversations/{c['id']}", json={"host_ids": list(hosts)}).status_code == 200
            return c["id"]

        web = server("WEB01")
        claude = connect("anthropic")

        # ---- every call after the first reads all earlier content from the cache, across turns and minutes
        cid = new(claude, hosts=[web])
        evs = turn(admin, cid, "six steps please")
        assert len(usages) == 7, len(usages)
        for before, after in zip(usages, usages[1:], strict=False):
            assert after["cache_read_input_tokens"] >= before["cache_read_input_tokens"] + before["cache_creation_input_tokens"] - 20, usages
            assert after["cache_creation_input_tokens"] < 200, after
        real_now = db.now
        db.now = lambda: real_now() + 600  # ten minutes on; the mock never expires its cache
        server("SQL01")  # and another server connects, which this chat doesn't use
        turn(admin, cid, "thanks")
        db.now = real_now
        assert usages[-1]["cache_read_input_tokens"] > 1000 and usages[-1]["cache_creation_input_tokens"] < 200, usages[-1]
        system = seen[-1]["system"]
        assert [("cache_control" in b) for b in system] == [True, False] and "Session on WEB01: OPEN" in system[1]["text"]
        assert "Approval mode now: auto" in system[1]["text"] and time.strftime("%Y-%m-%d", time.gmtime()) not in json.dumps(system)
        first = seen[-1]["messages"][0]["content"][0]["text"]
        assert first.startswith("[20") and first.endswith("UTC] six steps please"), first
        stored = admin.get(f"/api/conversations/{cid}").json()["messages"]
        assert stored[0]["content"][0]["text"] == "six steps please" and "cache_control" not in json.dumps(stored)

        # ---- the counts: input is everything read, with the cached part shown beside it
        total = [sum(u.values()) for u in usages]
        assert [e["input_tokens"] for e in of(evs, "usage")] == total[:7]
        row = admin.get("/api/admin/usage").json()["users"][0]
        assert row["input_tokens"] == sum(total) and row["cached_tokens"] == sum(u["cache_read_input_tokens"] for u in usages)
        paid = sum(u["input_tokens"] + 1.25 * u["cache_creation_input_tokens"] + 0.1 * u["cache_read_input_tokens"] for u in usages)
        print(f"  small chat: {sum(total):,} tokens read, charged like {paid:,.0f}")

        # ---- a provider that refuses the marks still answers, and isn't asked again; other errors are not hidden
        for kind, model in (("anthropic", "refuses"), ("hatz", "refuses"), ("hatz", "crashes")):
            conn = connect(kind)
            seen.clear()
            cid = new(conn, model)
            assert of(turn(admin, cid, "hi"), "turn_end")[0]["outcome"] == "done"
            assert "cache_control" not in json.dumps(seen[-1]) and isinstance(seen[-1]["system"], str)
            assert "Approval mode now" in seen[-1]["system"] and (conn, model) in providers._NO_CACHE
        assert of(turn(admin, new(claude, "always-bad"), "hi"), "turn_end")[0]["outcome"] == "failed"
        assert (claude, "always-bad") not in providers._NO_CACHE

        # ---- OpenRouter: asked for on Claude only; OpenAI-style counts
        router = connect("openrouter", "/v1")
        ev = of(turn(admin, new(router, "anthropic/claude-mock"), "hi"), "usage")[0]
        assert seen[-1]["cache_control"] == {"type": "ephemeral"} and (ev["input_tokens"], ev["cached_tokens"]) == (100, 80)
        turn(admin, new(router, "openai/gpt-mock"), "hi")
        assert "cache_control" not in seen[-1] and "Approval mode now" in seen[-1]["messages"][0]["content"]

        # ---- Bedrock: cache points for Claude and Nova, none for others, and a refusal is survived
        aws = connect("bedrock", region="eu-west-1")
        ev = of(turn(admin, new(aws, "eu.anthropic.claude-mock"), "hi"), "usage")[0]
        assert (ev["input_tokens"], ev["cached_tokens"]) == (100, 70)
        point = {"cachePoint": {"type": "default"}}
        assert seen[-1]["system"][1] == point and seen[-1]["messages"][-1]["content"][-1] == point and len(seen[-1]["system"]) == 3
        for model in ("meta.llama", "eu.amazon.nova-mock"):
            assert of(turn(admin, new(aws, model), "hi"), "turn_end")[0]["outcome"] == "done"
            assert "cachePoint" not in json.dumps(seen[-1])

        # ---- a long result: the page keeps all of it, the model gets the start and the end, cut between lines
        cid = new(claude, hosts=[web])
        evs = turn(admin, cid, "huge one")
        shown = of(evs, "tool_result")[0]
        assert shown["shortened"] and HUGE in shown["output"] and not of(evs, "tool_result")[1].get("shortened")
        got = [b for m in seen[-1]["messages"] for b in m["content"] if b["type"] == "tool_result"][0]["content"]
        assert 19_000 < len(got) < 20_400 and got.startswith("row 00000") and "row 01999" in got and "[errors: 0]" in got
        assert "characters left out here" in got and all(len(x) == 50 for x in got.splitlines() if x.startswith("row "))
        kept = admin.get(f"/api/conversations/{cid}").json()["messages"][2]
        assert HUGE in kept["content"][0]["content"] and kept["meta"]["tools"][shown["tool_use_id"]]["shortened"]
        many = "[ran on 3 servers; all succeeded]\n\n" + "\n\n".join(f"===== S{i} =====\n{HUGE}\n[errors: {i}]" for i in range(3))
        cut = summaries.clip_output(many, 20_000)
        assert len(cut) < 21_500 and all(f"===== S{i} =====\nrow 00000" in cut and f"[errors: {i}]" in cut for i in range(3))
        fake = "[ran on 2 servers; all succeeded]\n" + "\n".join(f"===== {i} =====" for i in range(9000))
        assert len(summaries.clip_output(fake, 20_000)) < 20_400  # output that imitates the headers gains nothing

        # ---- the ceiling: compacts by what the provider counted, long before a big window is 70% full
        for bad in (True, 100, 5_000_000, "400000", 1.5):
            assert admin.put("/api/settings", json={"compact_tokens": bad}, headers=ORIGIN).status_code == 400, bad
        assert admin.put("/api/settings", json={"output_chars": 100}, headers=ORIGIN).status_code == 400
        assert admin.get("/api/settings").json()["compact_tokens"] == 400_000
        providers._model_cache[claude] = (time.time(), [{"id": "claude-mock", "name": "m", "group": "", "context": 1_000_000}])
        cid = new(claude, hosts=[web])
        assert not of(turn(admin, cid, "burn it"), "compacted")  # some 40,000 tokens: far below the default
        assert admin.put("/api/settings", json={"compact_tokens": 25_000}, headers=ORIGIN).status_code == 200
        usages.clear()
        cid = new(claude, hosts=[web])
        evs = turn(admin, cid, "burn it")
        assert of(evs, "compacted") and of(evs, "turn_end")[0]["outcome"] == "done"
        assert max(sum(u.values()) for u in usages) < 32_000, [sum(u.values()) for u in usages]
        assert db.one("SELECT summary FROM conversations WHERE id=?", (cid,))["summary"] == "SUMMARY-OK"
        print(f"  compacted {len(of(evs, 'compacted'))} time(s) under a 25,000 ceiling")
    print("tokens: all checks passed")


if __name__ == "__main__":
    main()
