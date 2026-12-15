"""A tiny stand-in for the Hatz API, for UI/agent-loop testing without a real key.

Run:  uvicorn tests.mock_hatz:app --port 9000   (from backend/)
Then: HATZ_BASE_URL=http://127.0.0.1:9000/v1 HATZ_API_KEY=mock

It scripts one troubleshooting conversation: a read-only command, a write command (needs approval in
Approve mode), a chart, then a summary. Streaming is not implemented, so the app's non-streaming
fallback is exercised too.
"""
import json
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI()


@app.get("/v1/chat/models")
def models():
    return {"data": [
        {"name": "anthropic.claude-sonnet-mock", "developer": "Anthropic", "display_name": "Claude Sonnet (mock)", "max_tokens": 200000, "vision": True},
        {"name": "gpt-mock", "developer": "OpenAI", "display_name": "GPT (mock)", "max_tokens": 128000, "vision": False},
    ]}


def tool_use(name, inp):
    return {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:16], "name": name, "input": inp}


def message(content, stop="end_turn"):
    return {"id": "msg_" + uuid.uuid4().hex[:12], "type": "message", "role": "assistant", "model": "mock",
            "content": content, "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 1200, "output_tokens": 150}}


@app.post("/v1/anthropic/v1/messages")
async def messages(req: Request):
    body = await req.json()
    if body.get("stream"):
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "mock: no streaming"}}, status_code=400)
    results = [b for m in body["messages"] if m["role"] == "user" for b in m["content"]
               if isinstance(b, dict) and b.get("type") == "tool_result"]
    n = len(results)
    if n == 0:
        return message([{"type": "text", "text": "Let me look at the services first."},
                        tool_use("remote_powershell", {"command": "Get-Service | Select-Object -First 5 Name, Status | Format-Table -AutoSize",
                                                       "purpose": "See the state of a few services"})], "tool_use")
    if n == 1:
        return message([{"type": "text", "text": "Now I'll write a marker file to test a change."},
                        tool_use("remote_powershell", {"command": "Set-Content -Path $env:TEMP\\hz-mock.txt -Value 'hello'; Get-Item $env:TEMP\\hz-mock.txt | Select Name, Length",
                                                       "purpose": "Write a small test file (a change, so it needs approval)"})], "tool_use")
    if n == 2:
        return message([tool_use("render_chart", {"type": "bar", "title": "Disk usage by volume", "unit": "%",
                                                  "data": [{"volume": "C:", "used": 71}, {"volume": "D:", "used": 93}, {"volume": "E:", "used": 38}],
                                                  "x_key": "volume", "y_keys": ["used"]}),
                        tool_use("render_chart", {"type": "gauge", "title": "Resources", "max": 100, "unit": "%",
                                                  "data": [{"name": "CPU", "value": 34}, {"name": "Memory", "value": 81}]})], "tool_use")
    last = results[-2].get("content") if len(results) >= 2 else ""
    return message([{"type": "text", "text": (
        "## Findings\n\n| Area | Status | Finding |\n|---|---|---|\n| Services | OK | Listed 5 services |\n"
        "| Change test | " + ("Denied" if "denied" in json.dumps(results).lower() else "Done") + " | Marker file step |\n"
        "| Disk D: | **Warning** | 93% used |\n\nNext step: clean up D: or extend the volume.")}])
