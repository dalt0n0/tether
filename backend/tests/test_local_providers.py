"""Local / custom (OpenAI-compatible) and AWS Bedrock connections.  python -m tests.test_local_providers

Runs a key-less Ollama-style server and a Bedrock Converse mock, then drives real agent turns through each,
including a tool call and its result. Bedrock requests are checked for a valid SigV4 signature and for a
Bedrock API key.
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(SECRET_KEY="l" * 40, ADMIN_PASSWORD="first-admin-pass-1", DATA_DIR=tempfile.mkdtemp(prefix="hz-local-"),
                  COOKIE_SECURE="false", REQUIRE_MFA="false", ADMIN_ALLOWED_CIDRS="", ALLOW_INSECURE_AGENT="false",
                  HATZ_API_KEY="")

import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse, StreamingResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, providers  # noqa: E402
from app.main import app  # noqa: E402

mock = FastAPI()
seen: dict[str, list] = {"ollama": [], "bedrock": []}
AKID, SECRET = "AKIDTEST", "secret/test+key"


def sse(events):
    async def gen():
        for e in events:
            yield f"data: {json.dumps(e)}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


# ---- an Ollama-style server: no key, /v1/models, tool calls over Chat Completions
@mock.get("/v1/models")
def ollama_models(req: Request):
    assert "authorization" not in req.headers  # no key configured, none sent
    return {"data": [{"id": "qwen3:32b"}, {"id": "nomic-embed-text"}]}


@mock.post("/v1/chat/completions")
async def ollama_chat(req: Request):
    body = await req.json()
    seen["ollama"].append(body)
    if not [m for m in body["messages"] if m["role"] == "tool"]:
        return sse([{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_a", "function": {"name": "list_hosts", "arguments": "{}"}}]},
                                  "finish_reason": "tool_calls"}]},
                    {"choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 5}}])
    return sse([{"choices": [{"delta": {"content": "Local model done."}, "finish_reason": "stop"}]},
                {"choices": [], "usage": {"prompt_tokens": 60, "completion_tokens": 4}}])


# ---- Bedrock (runtime and control plane share this mock)
def check_auth(req: Request, body: bytes):
    auth = req.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        assert auth == "Bearer bedrock-api-key", auth
        return "api_key"
    amz = req.headers["x-amz-date"]
    when = datetime.strptime(amz, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    raw_path = req.scope["raw_path"].decode()
    q = req.scope["query_string"].decode()
    full = f"http://{req.headers['host']}{raw_path}" + (f"?{q}" if q else "")
    want = providers.sigv4_headers(req.method, full, body, "eu-west-1", "bedrock", AKID, SECRET, now=when)
    assert auth == want["Authorization"], (auth, want["Authorization"], full)
    return "keys"


@mock.get("/inference-profiles")
async def profiles(req: Request):
    check_auth(req, b"")
    assert req.query_params["typeEquals"] == "SYSTEM_DEFINED"
    return {"inferenceProfileSummaries": [{"inferenceProfileId": "eu.anthropic.claude-sonnet-4-5-20250929-v1:0",
                                           "inferenceProfileName": "EU Claude Sonnet 4.5", "status": "ACTIVE"}]}


@mock.get("/foundation-models")
async def foundation(req: Request):
    check_auth(req, b"")
    return {"modelSummaries": [
        {"modelId": "meta.llama3-1-70b-instruct-v1:0", "modelName": "Llama 3.1 70B", "providerName": "Meta",
         "inferenceTypesSupported": ["ON_DEMAND"]},
        {"modelId": "anthropic.claude-only-profile", "providerName": "Anthropic", "inferenceTypesSupported": ["INFERENCE_PROFILE"]},
    ]}


@mock.post("/model/{model_id}/converse")
async def converse(model_id: str, req: Request):
    raw = await req.body()
    how = check_auth(req, raw)
    assert "%3A" in req.scope["raw_path"].decode()  # the model id's ':' is percent-encoded in the path
    body = json.loads(raw)
    seen["bedrock"].append((how, model_id, body))
    if body["inferenceConfig"]["maxTokens"] > 4096 and model_id.startswith("meta."):
        return JSONResponse({"message": "The maximum tokens you requested exceeds the model limit of 2048"}, 400)
    roles = [m["role"] for m in body["messages"]]
    assert roles[0] == "user" and all(a != b for a, b in zip(roles, roles[1:])), roles
    results = [b["toolResult"] for m in body["messages"] for b in m["content"] if "toolResult" in b]
    if not results:
        assert body["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]["type"] == "object"
        return {"output": {"message": {"role": "assistant", "content": [
                    {"text": "Checking servers."}, {"toolUse": {"toolUseId": "tooluse_1", "name": "list_hosts", "input": {}}}]}},
                "stopReason": "tool_use", "usage": {"inputTokens": 80, "outputTokens": 12}}
    assert results[-1]["toolUseId"] == "tooluse_1" and results[-1]["status"] == "success"
    return {"output": {"message": {"role": "assistant", "content": [{"text": "Bedrock done."}]}},
            "stopReason": "end_turn", "usage": {"inputTokens": 120, "outputTokens": 3}}


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def run_turn(c, cid, text):
    with c.websocket_connect(f"/ws/conversations/{cid}", headers={"origin": "http://testserver"}) as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "text": text})
        events = []
        while True:
            ev = ws.receive_json()
            events.append(ev)
            if ev["type"] == "turn_end":
                return events


def final_text(events):
    errs = [e for e in events if e["type"] == "error"]
    assert not errs, errs
    return [e for e in events if e["type"] == "assistant_message"][-1]["content"][0]["text"]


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
    origin = f"http://127.0.0.1:{port}"
    real_url = providers._bedrock_url
    providers._bedrock_url = lambda c, path, control=False: origin + path  # stands in for *.amazonaws.com

    # AWS's own SigV4 test vector (get-vanilla)
    h = providers.sigv4_headers("GET", "https://example.amazonaws.com/", b"", "us-east-1", "service", "AKIDEXAMPLE",
                                "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", now=datetime(2015, 8, 30, 12, 36, tzinfo=timezone.utc))
    assert h["Authorization"].endswith("Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"), h
    assert real_url({"meta": '{"region": "eu-west-1"}'}, "/model/x/converse") == "https://bedrock-runtime.eu-west-1.amazonaws.com/model/x/converse"
    assert real_url({"meta": '{"region": "eu-west-1"}'}, "/foundation-models", True) == "https://bedrock.eu-west-1.amazonaws.com/foundation-models"

    with TestClient(app) as admin:
        r = admin.post("/api/login", json={"username": "admin", "password": "first-admin-pass-1"})
        assert r.status_code == 200, r.text

        # ---- local / custom: plain http allowed (https is otherwise required here), no key needed
        bad = admin.post("/api/providers/connections", json={"scope": "shared", "kind": "custom", "base_url": "ollama:11434"})
        assert bad.status_code == 400, bad.text
        assert admin.post("/api/providers/connections", json={"scope": "shared", "kind": "openai", "api_key": "k",
                                                              "base_url": origin + "/v1"}).status_code == 400  # still https-only
        r = admin.post("/api/providers/connections", json={"scope": "shared", "kind": "custom", "label": "Ollama",
                                                           "base_url": origin + "/v1/", "context_window": 16384})
        assert r.status_code == 200, r.text
        local = r.json()
        assert local["base_url"] == origin + "/v1" and not local["has_secret"] and local["context"] == 16384
        assert admin.post(f"/api/providers/connections/{local['id']}/test").json() == {"ok": True, "models": 1}  # embeddings skipped
        m = admin.get("/api/models?refresh=true").json()
        ollama = [c for c in m["connections"] if c["id"] == local["id"]][0]
        assert [x["id"] for x in ollama["models"]] == ["qwen3:32b"] and ollama["models"][0]["context"] == 16384
        conv = admin.post("/api/conversations", json={"model": "qwen3:32b", "connection_id": local["id"]}).json()
        assert final_text(run_turn(admin, conv["id"], "which servers?")) == "Local model done."
        req = seen["ollama"][0]
        assert req["max_tokens"] == 4096, req["max_tokens"]  # capped to a quarter of the context window
        assert req["tools"] and req["messages"][0]["role"] == "system"

        # ---- models typed in are used when the server can't list any
        r = admin.post("/api/providers/connections", json={"scope": "shared", "kind": "custom", "label": "Gateway",
                                                           "base_url": origin + "/nowhere", "api_key": "gw-key",
                                                           "models": ["my-model", " "]})
        gw = r.json()
        assert gw["has_secret"] and gw["models"] == ["my-model"]
        assert admin.post(f"/api/providers/connections/{gw['id']}/test").json()["models"] == 1
        assert "gw-key" not in json.dumps(admin.get("/api/providers/connections?scope=shared").json())

        # ---- Bedrock with IAM access keys (SigV4)
        assert admin.post("/api/providers/connections", json={"scope": "shared", "kind": "bedrock", "region": "eu-west-1"}).status_code == 400
        assert admin.post("/api/providers/connections", json={"scope": "shared", "kind": "bedrock", "region": "Europe",
                                                              "api_key": "x"}).status_code == 400
        assert admin.post("/api/providers/connections", json={"scope": "shared", "kind": "bedrock", "region": "eu-west-1",
                                                              "aws_access_key_id": AKID}).status_code == 400  # secret missing
        r = admin.post("/api/providers/connections", json={"scope": "shared", "kind": "bedrock", "label": "AWS",
                                                           "region": "eu-west-1", "aws_access_key_id": AKID,
                                                           "aws_secret_access_key": SECRET})
        assert r.status_code == 200, r.text
        br = r.json()
        assert br["auth"] == "keys" and br["region"] == "eu-west-1"
        listed = json.dumps(admin.get("/api/providers/connections?scope=shared").json())
        assert SECRET not in listed and AKID not in listed
        ms = {x["id"]: x for x in [c for c in admin.get("/api/models?refresh=true").json()["connections"] if c["id"] == br["id"]][0]["models"]}
        assert set(ms) == {"eu.anthropic.claude-sonnet-4-5-20250929-v1:0", "meta.llama3-1-70b-instruct-v1:0"}, ms
        assert ms["eu.anthropic.claude-sonnet-4-5-20250929-v1:0"]["context"] == 200_000
        conv = admin.post("/api/conversations", json={"model": "eu.anthropic.claude-sonnet-4-5-20250929-v1:0",
                                                      "connection_id": br["id"]}).json()
        assert final_text(run_turn(admin, conv["id"], "which servers?")) == "Bedrock done."
        how, model_id, body = seen["bedrock"][-1]
        assert how == "keys" and model_id == "eu.anthropic.claude-sonnet-4-5-20250929-v1:0"
        assert body["system"][0]["text"] and body["inferenceConfig"]["maxTokens"] == 8192

        # ---- older models reject our default max tokens: retried once with 4096
        conv = admin.post("/api/conversations", json={"model": "meta.llama3-1-70b-instruct-v1:0", "connection_id": br["id"]}).json()
        assert final_text(run_turn(admin, conv["id"], "hi")) == "Bedrock done."
        assert seen["bedrock"][-1][2]["inferenceConfig"]["maxTokens"] == 4096

        # ---- switch to a Bedrock API key; blank fields keep it on a later edit
        r = admin.put(f"/api/providers/connections/{br['id']}", json={"kind": "bedrock", "label": "AWS", "api_key": "bedrock-api-key"})
        assert r.status_code == 200 and r.json()["auth"] == "api_key", r.text
        r = admin.put(f"/api/providers/connections/{br['id']}", json={"kind": "bedrock", "label": "AWS EU"})
        assert r.status_code == 200 and r.json()["auth"] == "api_key" and r.json()["region"] == "eu-west-1", r.text
        conv = admin.post("/api/conversations", json={"model": "eu.anthropic.claude-sonnet-4-5-20250929-v1:0",
                                                      "connection_id": br["id"]}).json()
        assert final_text(run_turn(admin, conv["id"], "again")) == "Bedrock done."
        assert seen["bedrock"][-1][0] == "api_key"

        # ---- shared only: not offered to people bringing their own, and they can't add them
        assert admin.put("/api/admin/providers", json={"mode": "personal", "allowed": ["openai", "custom", "bedrock"]}).status_code == 200
        pol = admin.get("/api/admin/providers").json()
        assert pol["allowed"] == ["openai"], pol
        assert {k["kind"] for k in pol["kinds"] if k["shared_only"]} == {"custom", "bedrock"}
        r = admin.post("/api/providers/connections", json={"scope": "personal", "kind": "custom", "base_url": "http://10.0.0.5/v1"})
        assert r.status_code == 400 and "admin" in r.text, r.text

    print("local and bedrock provider tests passed")


if __name__ == "__main__":
    main()
