"""Model providers.

The agent keeps every conversation in Anthropic's message format (text / tool_use / tool_result blocks).
Each provider adapter translates that to its own API and back, and returns a `Reply` in the same format.

Kinds:
  hatz        Hatz AI, Anthropic-compatible route ({base}/anthropic/v1/messages), shared or personal key
  anthropic   Anthropic API (API key)
  openai      OpenAI API, Chat Completions (API key)
  openrouter  OpenRouter, Chat Completions (API key)
  chatgpt     A person's ChatGPT plan via OpenAI's "Sign in with ChatGPT" for open-source apps
              (Responses API). Personal only: one plan belongs to one person.
  custom      Any OpenAI-compatible server: Ollama, vLLM, LM Studio, LiteLLM, llama.cpp, a company gateway.
              Plain http and private addresses are allowed, so only admins add these (shared only).
  bedrock     AWS Bedrock through the Converse API, signed with SigV4 (access keys) or a Bedrock API key.
              Shared only.

Claude.ai (Pro/Max) subscriptions are deliberately not supported: Anthropic does not allow third-party
apps to offer Claude.ai sign-in or to route requests through consumer plan credentials.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import parse_qs, quote, urlencode, urlparse, urlsplit

import httpx
from anthropic import AsyncAnthropic

from . import db
from .security import decrypt, encrypt
from .settings import settings

KINDS: dict[str, dict] = {
    "hatz": {"label": "Hatz AI", "api": "anthropic", "base": settings.hatz_base_url, "key": True,
             "web_search": True},
    "anthropic": {"label": "Anthropic API", "api": "anthropic", "base": "https://api.anthropic.com", "key": True,
                  "web_search": True},
    "openai": {"label": "OpenAI API", "api": "chat", "base": "https://api.openai.com/v1", "key": True},
    "openrouter": {"label": "OpenRouter", "api": "chat", "base": "https://openrouter.ai/api/v1", "key": True},
    "chatgpt": {"label": "ChatGPT plan", "api": "responses", "base": "https://api.openai.com/v1", "key": False,
                "personal_only": True},
    "custom": {"label": "Local / custom (OpenAI-compatible)", "api": "chat", "base": "", "key": "optional",
               "shared_only": True},
    "bedrock": {"label": "AWS Bedrock", "api": "bedrock", "base": "", "key": True, "shared_only": True},
}
FALLBACK_CONTEXT = 128_000
CUSTOM_CONTEXT = 32_768  # local models usually run with far less than the cloud's 128k
_NO_STREAM: set[tuple[str, str]] = set()  # (kind, model) whose streaming failed once
_NO_CACHE: set[tuple[int, str]] = set()  # (connection id, model) that refused prompt-cache markers


class ProviderError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class Reply:
    content: list[dict]
    stop_reason: str | None
    input_tokens: int = 0  # everything the model read, cached or not
    output_tokens: int = 0
    cached_tokens: int = 0  # the part of input_tokens read from the provider's prompt cache (cheaper)
    cache_write_tokens: int = 0  # the part written to it for the next call


@dataclass
class Hooks:
    text: Callable[[str], None] = lambda t: None
    tool_pending: Callable[[str], None] = lambda n: None
    notice: Callable[[str], None] = lambda t: None
    streamed: bool = field(default=False)


# ------------------------------------------------------------------ connections ----
def policy() -> dict:
    allowed = db.get_setting("provider_allowed") or list(KINDS)
    return {"mode": db.get_setting("provider_mode") or "shared",  # shared | personal
            "allowed": [k for k in allowed if k in KINDS and not KINDS[k].get("shared_only")]}


def meta_of(c: dict) -> dict:
    return json.loads(c.get("meta") or "{}")


def usable(c: dict) -> bool:
    """Has what it needs to make a request (a key, a sign-in, or a key-less local server)."""
    return bool(c.get("secret_enc")) or KINDS[c["kind"]]["key"] == "optional"


def conn_out(c: dict) -> dict:
    meta = meta_of(c)
    auth = ""
    if c["kind"] == "bedrock" and c.get("secret_enc"):
        auth = (json.loads(decrypt(c["secret_enc"]) or "{}")).get("auth", "")
    return {"id": c["id"], "kind": c["kind"], "label": c["label"] or KINDS[c["kind"]]["label"],
            "kind_label": KINDS[c["kind"]]["label"], "base_url": c.get("base_url") or "",
            "shared": c["owner_id"] is None, "has_secret": bool(c.get("secret_enc")),
            "account": meta.get("email") or "", "signed_in": bool(c.get("secret_enc")) or c["kind"] != "chatgpt",
            "region": meta.get("region") or "", "models": meta.get("models") or [], "context": meta.get("context") or 0,
            "auth": auth, "updated_at": c.get("updated_at")}


def usable_connections(user_id: int) -> list[dict]:
    """The connections this person's chats may use under the current policy."""
    p = policy()
    if p["mode"] == "personal":
        rows = db.q("SELECT * FROM provider_connections WHERE owner_id=? ORDER BY id", (user_id,))
        rows = [r for r in rows if r["kind"] in p["allowed"]]
    else:
        rows = db.q("SELECT * FROM provider_connections WHERE owner_id IS NULL ORDER BY id")
        rows = [r for r in rows if not KINDS[r["kind"]].get("personal_only")]
    return [r for r in rows if usable(r)]


def resolve(conn_id: int | None, user_id: int) -> dict:
    rows = usable_connections(user_id)
    if not rows:
        if policy()["mode"] == "personal":
            raise ProviderError("You have no model provider connected. Add one under Settings > Model provider.")
        raise ProviderError("No model provider is configured. An admin can add one under Admin > Model providers.")
    for r in rows:
        if r["id"] == conn_id:
            return r
    return rows[0]


def migrate_env_key() -> None:
    """Installs from before multi-provider support kept one Hatz key in .env or in settings."""
    if db.one("SELECT id FROM provider_connections LIMIT 1"):
        return
    key = decrypt(db.get_setting("hatz_api_key_override")) or settings.hatz_api_key
    if key:
        db.ex("INSERT INTO provider_connections(owner_id,kind,label,secret_enc,created_at,updated_at) "
              "VALUES(NULL,'hatz','Hatz AI',?,?,?)", (encrypt(key), db.now(), db.now()))


def _base(c: dict) -> str:
    return (c.get("base_url") or KINDS[c["kind"]]["base"]).rstrip("/")


# ----------------------------------------------------------------------- models ----
_model_cache: dict[int, tuple[float, list[dict]]] = {}


async def list_models(c: dict, refresh: bool = False) -> list[dict]:
    """[{id, name, context}] for one connection."""
    hit = _model_cache.get(c["id"])
    if hit and not refresh and time.time() - hit[0] < 600:
        return hit[1]
    kind = c["kind"]
    async with httpx.AsyncClient(timeout=30) as h:
        if kind == "hatz":
            r = await h.get(f"{_base(c)}/chat/models", headers={"X-API-Key": decrypt(c["secret_enc"])})
            r.raise_for_status()
            out = [{"id": m["name"], "name": m.get("display_name") or m["name"], "group": m.get("developer") or "",
                    "context": int(m.get("max_tokens") or FALLBACK_CONTEXT)} for m in r.json().get("data", [])]
        elif kind == "anthropic":
            r = await h.get(f"{_base(c)}/v1/models?limit=100",
                            headers={"x-api-key": decrypt(c["secret_enc"]), "anthropic-version": "2023-06-01"})
            r.raise_for_status()
            out = [{"id": m["id"], "name": m.get("display_name") or m["id"], "group": "Anthropic",
                    "context": int(m.get("max_input_tokens") or 200_000)} for m in r.json().get("data", [])]
        elif kind == "openrouter":
            r = await h.get(f"{_base(c)}/models")
            r.raise_for_status()
            out = [{"id": m["id"], "name": m.get("name") or m["id"], "group": m["id"].split("/")[0],
                    "context": int(m.get("context_length") or FALLBACK_CONTEXT)}
                   for m in r.json().get("data", []) if "tools" in (m.get("supported_parameters") or [])]
        elif kind == "openai":
            r = await h.get(f"{_base(c)}/models", headers={"Authorization": f"Bearer {decrypt(c['secret_enc'])}"})
            r.raise_for_status()
            skip = ("audio", "realtime", "tts", "transcribe", "image", "search", "embedding", "moderation", "dall-e",
                    "whisper", "davinci", "babbage", "instruct")
            out = [{"id": m["id"], "name": m["id"], "group": "OpenAI", "context": FALLBACK_CONTEXT}
                   for m in r.json().get("data", [])
                   if m["id"].startswith(("gpt-", "o1", "o3", "o4", "o5", "chatgpt-")) and not any(s in m["id"] for s in skip)]
        elif kind == "custom":
            out = await _custom_models(h, c)
        elif kind == "bedrock":
            out = await _bedrock_models(h, c)
        else:  # chatgpt
            tok = await chatgpt_access_token(c)
            r = await h.get(f"{_base(c)}/models", headers={"Authorization": f"Bearer {tok}"})
            r.raise_for_status()
            out = [{"id": m.get("slug") or m["id"], "name": m.get("display_name") or m.get("slug") or m["id"],
                    "group": "ChatGPT", "context": int(m.get("context_window") or FALLBACK_CONTEXT)}
                   for m in r.json().get("data", []) if m.get("visibility", "list") == "list"]
    out.sort(key=lambda m: (m["group"].lower(), m["name"].lower()))
    _model_cache[c["id"]] = (time.time(), out)
    return out


def _manual_models(c: dict, group: str, context: int) -> list[dict]:
    return [{"id": m, "name": m, "group": group, "context": context} for m in meta_of(c).get("models") or []]


async def _custom_models(h: httpx.AsyncClient, c: dict) -> list[dict]:
    """The server's /models list, plus any model names the admin typed in (for servers without one)."""
    ctx = int(meta_of(c).get("context") or CUSTOM_CONTEXT)
    manual = _manual_models(c, c.get("label") or "Custom", ctx)
    key = decrypt(c["secret_enc"]) if c.get("secret_enc") else ""
    try:
        r = await h.get(f"{_base(c)}/models", headers={"Authorization": f"Bearer {key}"} if key else {})
        r.raise_for_status()
        found = [{"id": m["id"], "name": m["id"], "group": c.get("label") or "Custom", "context": ctx}
                 for m in r.json().get("data", []) if "embed" not in m["id"].lower()]
    except Exception:
        if manual:
            return manual
        raise
    seen = {m["id"] for m in manual}
    return manual + [m for m in found if m["id"] not in seen]


def context_window(c: dict, model: str) -> int:
    for m in (_model_cache.get(c["id"]) or (0, []))[1]:
        if m["id"] == model:
            return m["context"]
    if c["kind"] in ("custom", "bedrock"):
        return int(meta_of(c).get("context") or CUSTOM_CONTEXT)
    return FALLBACK_CONTEXT


def forget(conn_id: int) -> None:
    _model_cache.pop(conn_id, None)


# ----------------------------------------------------------------- completions ----
def _marks_cache(c: dict, model: str) -> bool:
    """Whether to mark what the provider should cache. Claude caches only what is marked; OpenAI, ChatGPT and most
    others cache a repeated beginning by themselves and need no marks."""
    m = model.lower()
    if (c["id"], model) in _NO_CACHE:
        return False
    return (KINDS[c["kind"]]["api"] == "anthropic" or (c["kind"] == "openrouter" and m.startswith("anthropic/"))
            or (c["kind"] == "bedrock" and ("anthropic." in m or "amazon.nova" in m)))


def _refused(e: Exception, c: dict) -> bool:
    """Could the cache markers be why this call was turned down? Hatz documents none, so any answer of 500 counts too."""
    status = getattr(e, "status_code", None)
    return status in (400, 422) or (status == 403 and "cach" in str(e).lower()) or (status == 500 and c["kind"] == "hatz")


async def complete(c: dict, model: str, system: str, messages: list[dict], tools: list[dict],
                   max_tokens: int, hooks: Hooks, status: str = "", cache: bool = False) -> Reply:
    """One model call. status: the part of the instructions that changes during a chat, sent after the rest so that what
    comes before it can be cached. cache: this conversation will be sent again, so ask for it to be cached."""
    if cache and _marks_cache(c, model):
        try:
            return await _complete(c, model, system, status, messages, tools, max_tokens, hooks, True)
        except Exception as e:
            if hooks.streamed or not _refused(e, c):
                raise
        # Try once without the markers, and leave them out from now on only if that works.
        reply = await _complete(c, model, system, status, messages, tools, max_tokens, hooks, False)
        _NO_CACHE.add((c["id"], model))
        return reply
    return await _complete(c, model, system, status, messages, tools, max_tokens, hooks, False)


async def _complete(c, model, system, status, messages, tools, max_tokens, hooks, cache) -> Reply:
    api = KINDS[c["kind"]]["api"]
    if api == "anthropic":
        if cache:
            system, messages = _cache_marks(system, status, messages)
        else:
            system = _joined(system, status)
        return await _anthropic(c, model, system, messages, tools, max_tokens, hooks)
    tools = [t for t in tools if "input_schema" in t]  # server tools (web search) are Anthropic-only
    if api == "chat":
        if c["kind"] == "custom":  # leave room for the prompt in a small local context window
            max_tokens = max(512, min(max_tokens, context_window(c, model) // 4))
        return await _chat(c, model, _joined(system, status), messages, tools, max_tokens, hooks, cache)
    if api == "bedrock":
        return await _bedrock(c, model, system, status, messages, tools, max_tokens, hooks, cache)
    return await _responses(c, model, _joined(system, status), messages, tools, hooks)


def _joined(system: str, status: str) -> str:
    return f"{system}\n{status}" if status else system


def _cache_marks(system: str, status: str, messages: list[dict]) -> tuple[list[dict], list[dict]]:
    """Anthropic: mark the end of the fixed instructions (tools come before them, so they are covered) and the end of
    the conversation so far. The next call finds the second mark's prefix again and pays full price only for what is new."""
    mark = {"cache_control": {"type": "ephemeral"}}
    sys = [{"type": "text", "text": system, **mark}] + ([{"type": "text", "text": status}] if status else [])
    # The provider looks back only 20 blocks from a mark, so a step with many results could miss the one before it: the
    # user message before the last is marked as well.
    before = max((i for i, m in enumerate(messages[:-1]) if m["role"] == "user"), default=None)
    messages = list(messages)
    for i in {len(messages) - 1, before} - {None, -1}:
        m = messages[i]
        if isinstance(m.get("content"), list) and m["content"]:
            b = m["content"][-1]
            if b.get("type") in ("tool_result", "image", "document") or (b.get("type") == "text" and b.get("text")):
                messages[i] = {**m, "content": m["content"][:-1] + [{**b, **mark}]}
    return sys, messages


async def _anthropic(c, *args) -> Reply:
    base = f"{_base(c)}/anthropic" if c["kind"] == "hatz" else _base(c)
    # Closed here: left to the garbage collector, its connections can be closed from another thread's event loop.
    async with AsyncAnthropic(api_key=decrypt(c["secret_enc"]), base_url=base, max_retries=2, timeout=600) as client:
        return await _anthropic_once(client, c, *args)


async def _anthropic_once(client, c, model, system, messages, tools, max_tokens, hooks) -> Reply:
    kwargs = dict(model=model, max_tokens=max_tokens, system=system, messages=messages, **({"tools": tools} if tools else {}))
    key = (c["kind"], model)
    try:
        if key in _NO_STREAM:
            raise _SkipStream()
        async with client.messages.stream(**kwargs) as stream:
            async for ev in stream:
                if ev.type == "text":
                    hooks.streamed = True
                    hooks.text(ev.text)
                elif ev.type == "content_block_start" and getattr(ev.content_block, "type", "") in ("tool_use", "server_tool_use"):
                    hooks.tool_pending(ev.content_block.name)
            msg = await stream.get_final_message()
    except Exception as e:
        if hooks.streamed or getattr(e, "status_code", None) in (401, 403, 404, 413, 429):
            raise  # the same answer would come back without streaming
        # Some upstream models only work without streaming. Retry once without it, and remember that only
        # if the retry works (otherwise the request itself is the problem, not streaming).
        msg = await client.messages.create(**kwargs)
        if not isinstance(e, _SkipStream):
            _NO_STREAM.add(key)
            hooks.notice(f"Streaming failed for {model} ({type(e).__name__}); using non-streaming responses for it.")
        for b in msg.content:
            if b.type == "text":
                hooks.text(b.text)
    u = msg.usage
    read, wrote = getattr(u, "cache_read_input_tokens", 0) or 0, getattr(u, "cache_creation_input_tokens", 0) or 0
    return Reply([b.model_dump(mode="json", exclude_none=True) for b in msg.content], msg.stop_reason,
                 (getattr(u, "input_tokens", 0) or 0) + read + wrote, getattr(u, "output_tokens", 0) or 0, read, wrote)


class _SkipStream(Exception):
    pass


def _result_text(b: dict) -> str:
    c = b.get("content")
    if isinstance(c, list):
        return "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
    return str(c or "")


def _data_url(b: dict) -> str:
    src = b.get("source") or {}
    return f"data:{src.get('media_type', 'image/png')};base64,{src.get('data', '')}"


def _to_chat(system: str, messages: list[dict]) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}]
    for m in messages:
        blocks = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": str(m["content"])}]
        if m["role"] == "assistant":
            text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})}}
                     for b in blocks if b.get("type") == "tool_use"]
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        else:
            for b in blocks:  # tool results must directly follow the assistant message that asked
                if b.get("type") == "tool_result":
                    content = _result_text(b)
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                "content": ("ERROR: " + content) if b.get("is_error") else content})
            text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            images = [{"type": "image_url", "image_url": {"url": _data_url(b)}} for b in blocks if b.get("type") == "image"]
            if images:  # parts only when needed: some local servers accept nothing but a plain string
                out.append({"role": "user", "content": images + ([{"type": "text", "text": text}] if text else [])})
            elif text:
                out.append({"role": "user", "content": text})
    return out


async def _sse(resp: httpx.Response):
    async for line in resp.aiter_lines():
        if line.startswith("data:"):
            data = line[5:].strip()
            if data and data != "[DONE]":
                try:
                    yield json.loads(data)
                except json.JSONDecodeError:
                    continue


async def _raise_for(resp: httpx.Response, what: str) -> None:
    if resp.status_code >= 400:
        body = (await resp.aread()).decode("utf-8", "replace")[:600]
        try:
            err = json.loads(body).get("error")
            body = err.get("message") if isinstance(err, dict) else (err or body)
        except Exception:
            pass
        raise ProviderError(f"{what} returned {resp.status_code}: {body}", resp.status_code)


def _arguments(raw: Any) -> dict:
    """A tool call's arguments. Text that isn't a JSON object is passed on as it came: the agent refuses such a call
    and tells the model why, instead of running it with something missing."""
    if isinstance(raw, dict):
        return raw
    try:
        args = json.loads(raw or "{}")
    except (json.JSONDecodeError, TypeError):
        return {"_unparsed": str(raw)}
    return args if isinstance(args, dict) else {"_unparsed": str(raw)}


def _add_call(calls: list[dict], tc: dict, hooks: Hooks) -> None:
    """Add a streamed piece of a tool call. Servers differ: OpenAI numbers the calls and sends each in pieces; some local
    ones give every call the same number, repeat the name with each piece, or send the arguments as an object."""
    fn, index = tc.get("function") or {}, tc.get("index", 0)
    slot = next((s for s in reversed(calls) if s["index"] == index), None)
    if slot is None or (tc.get("id") and slot["id"] and tc["id"] != slot["id"]):
        slot = {"index": index, "id": "", "name": "", "args": ""}
        calls.append(slot)
    slot["id"] = slot["id"] or tc.get("id") or ""
    if fn.get("name") and fn["name"] != slot["name"]:
        slot["name"] += fn["name"]
        hooks.tool_pending(slot["name"])
    args = fn.get("arguments")
    if isinstance(args, dict):
        slot["args"] = json.dumps(args)
    elif args:
        slot["args"] += str(args)


async def _chat(c, model, system, messages, tools, max_tokens, hooks, cache=False) -> Reply:
    body: dict[str, Any] = {"model": model, "messages": _to_chat(system, messages), "stream": True,
                            "stream_options": {"include_usage": True}}
    if cache:  # OpenRouter places the marks itself
        body["cache_control"] = {"type": "ephemeral"}
    body["max_completion_tokens" if c["kind"] == "openai" else "max_tokens"] = max_tokens
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                           "parameters": t["input_schema"]}} for t in tools]
    key = decrypt(c["secret_enc"]) if c.get("secret_enc") else ""
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if c["kind"] == "openrouter":
        headers.update({"X-Title": "Tether", "HTTP-Referer": "https://github.com/dalt0n0/tether"})
    text, calls, finish, usage = "", [], None, {}
    async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=30)) as h:
        async with h.stream("POST", f"{_base(c)}/chat/completions", json=body, headers=headers) as resp:
            await _raise_for(resp, KINDS[c["kind"]]["label"])
            async for ev in _sse(resp):
                if ev.get("error"):
                    raise ProviderError(str(ev["error"].get("message") if isinstance(ev["error"], dict) else ev["error"]))
                if ev.get("usage"):
                    usage = ev["usage"]
                for ch in ev.get("choices") or []:
                    d = ch.get("delta") or {}
                    if d.get("content"):
                        text += d["content"]
                        hooks.text(d["content"])
                    for tc in d.get("tool_calls") or []:
                        _add_call(calls, tc, hooks)
                    finish = ch.get("finish_reason") or finish
    content: list[dict] = [{"type": "text", "text": text}] if text else []
    for s in calls:
        content.append({"type": "tool_use", "id": s["id"] or f"call_{secrets.token_hex(6)}", "name": s["name"],
                        "input": _arguments(s["args"])})
    stop = {"length": "max_tokens", "content_filter": "refusal"}.get(finish or "", "tool_use" if calls else "end_turn")
    seen = usage.get("prompt_tokens_details") or {}
    return Reply(content, stop, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0),
                 int(seen.get("cached_tokens") or 0), int(seen.get("cache_write_tokens") or 0))


# ------------------------------------------------------------------ AWS Bedrock ----
def sigv4_headers(method: str, url: str, body: bytes, region: str, service: str, access_key: str, secret_key: str,
                  session_token: str = "", now: datetime | None = None) -> dict:
    """AWS Signature Version 4 for one request. `url` must already be percent-encoded as it will be sent."""
    now = now or datetime.now(timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    u = urlsplit(url)
    # Every service but S3 signs the path encoded twice: the request has %3A, the canonical form %253A.
    canonical_uri = quote(u.path or "/", safe="/-_.~")
    pairs = sorted(parse_qs(u.query, keep_blank_values=True).items())
    canonical_query = "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, vs in pairs for v in sorted(vs))
    signed = {"host": u.netloc, "x-amz-date": amz_date}
    if session_token:
        signed["x-amz-security-token"] = session_token
    names = sorted(signed)
    canonical = "\n".join([method, canonical_uri, canonical_query, "".join(f"{k}:{signed[k]}\n" for k in names),
                           ";".join(names), hashlib.sha256(body).hexdigest()])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = ("AWS4" + secret_key).encode()
    for part in (day, region, service, "aws4_request"):
        k = hmac.new(k, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    out = {"x-amz-date": amz_date, "Authorization": f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
                                                   f"SignedHeaders={';'.join(names)}, Signature={sig}"}
    if session_token:
        out["x-amz-security-token"] = session_token
    return out


def _bedrock_auth(c: dict, method: str, url: str, body: bytes) -> dict:
    s = json.loads(decrypt(c["secret_enc"]) or "{}")
    if s.get("auth") == "api_key":
        return {"Authorization": f"Bearer {s['api_key']}"}
    return sigv4_headers(method, url, body, meta_of(c).get("region") or "us-east-1", "bedrock",
                         s.get("access_key_id", ""), s.get("secret_access_key", ""), s.get("session_token", ""))


def _bedrock_url(c: dict, path: str, control: bool = False) -> str:
    region = meta_of(c).get("region") or "us-east-1"
    if not control and c.get("base_url"):  # a VPC endpoint for bedrock-runtime
        return _base(c) + path
    return f"https://{'bedrock' if control else 'bedrock-runtime'}.{region}.amazonaws.com{path}"


def _bedrock_context(c: dict, model_id: str) -> int:
    m = model_id.lower()
    if "anthropic" in m:
        return 200_000
    if "amazon.nova" in m:
        return 300_000
    return int(meta_of(c).get("context") or CUSTOM_CONTEXT)


async def _bedrock_models(h: httpx.AsyncClient, c: dict) -> list[dict]:
    manual = [{**m, "context": _bedrock_context(c, m["id"])} for m in _manual_models(c, "AWS Bedrock", 0)]
    try:
        out: list[dict] = []
        url = _bedrock_url(c, "/inference-profiles?maxResults=1000&typeEquals=SYSTEM_DEFINED", control=True)
        r = await h.get(url, headers=_bedrock_auth(c, "GET", url, b""))
        r.raise_for_status()
        for p in r.json().get("inferenceProfileSummaries", []):
            if p.get("status", "ACTIVE") == "ACTIVE":
                out.append({"id": p["inferenceProfileId"], "name": p.get("inferenceProfileName") or p["inferenceProfileId"],
                            "group": "Inference profiles", "context": _bedrock_context(c, p["inferenceProfileId"])})
        url = _bedrock_url(c, "/foundation-models?byOutputModality=TEXT", control=True)
        r = await h.get(url, headers=_bedrock_auth(c, "GET", url, b""))
        r.raise_for_status()
        for m in r.json().get("modelSummaries", []):
            if "ON_DEMAND" in (m.get("inferenceTypesSupported") or []):
                out.append({"id": m["modelId"], "name": m.get("modelName") or m["modelId"],
                            "group": m.get("providerName") or "Bedrock", "context": _bedrock_context(c, m["modelId"])})
    except Exception:
        if manual:
            return manual
        raise
    seen = {m["id"] for m in manual}
    return manual + [m for m in out if m["id"] not in seen]


def _to_converse(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for m in messages:
        blocks = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": str(m["content"])}]
        content: list[dict] = []
        for b in blocks:
            t = b.get("type")
            if t == "text" and b.get("text"):
                content.append({"text": b["text"]})
            elif t == "image":
                src = b.get("source") or {}
                content.append({"image": {"format": src.get("media_type", "image/png").split("/")[-1],
                                          "source": {"bytes": src.get("data", "")}}})
            elif t == "tool_use":
                content.append({"toolUse": {"toolUseId": b["id"], "name": b["name"], "input": b.get("input") or {}}})
            elif t == "tool_result":
                content.append({"toolResult": {"toolUseId": b["tool_use_id"], "content": [{"text": _result_text(b) or "(no output)"}],
                                               "status": "error" if b.get("is_error") else "success"}})
        if not content:
            content = [{"text": "(empty)"}]  # Bedrock rejects empty messages
        if out and out[-1]["role"] == m["role"]:
            out[-1]["content"].extend(content)  # Converse needs strictly alternating roles
        else:
            out.append({"role": m["role"], "content": content})
    return out


async def _bedrock(c, model, system, status, messages, tools, max_tokens, hooks, cache=False) -> Reply:
    mark = [{"cachePoint": {"type": "default"}}] if cache else []
    body: dict[str, Any] = {"messages": _to_converse(messages),
                            "system": [{"text": system}, *mark, *([{"text": status}] if status else [])],
                            "inferenceConfig": {"maxTokens": max_tokens}}
    if mark and body["messages"]:
        body["messages"][-1]["content"] += mark
    if tools:
        body["toolConfig"] = {"tools": [{"toolSpec": {"name": t["name"], "description": t.get("description") or t["name"],
                                                      "inputSchema": {"json": t["input_schema"]}}} for t in tools]}
    url = _bedrock_url(c, f"/model/{quote(model, safe='')}/converse")
    async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=30)) as h:
        for attempt in range(2):
            raw = json.dumps(body).encode()
            r = await h.post(url, content=raw, headers={"content-type": "application/json",
                                                        **_bedrock_auth(c, "POST", url, raw)})
            if r.status_code == 400 and attempt == 0 and "token" in r.text.lower() and max_tokens > 4096:
                body["inferenceConfig"]["maxTokens"] = 4096  # older models cap output well below our default
                continue
            break
        if r.status_code >= 400:
            try:
                msg = r.json().get("message") or r.text
            except Exception:
                msg = r.text
            raise ProviderError(f"AWS Bedrock returned {r.status_code}: {str(msg)[:600]}", r.status_code)
        data = r.json()
    content: list[dict] = []
    text = ""
    for b in (data.get("output") or {}).get("message", {}).get("content", []):
        if "text" in b:
            text += b["text"]
            content.append({"type": "text", "text": b["text"]})
        elif "toolUse" in b:
            tu = b["toolUse"]
            hooks.tool_pending(tu["name"])
            content.append({"type": "tool_use", "id": tu["toolUseId"], "name": tu["name"], "input": tu.get("input") or {}})
    if text:
        hooks.text(text)  # Converse answers in one piece; ConverseStream's binary event stream isn't used
    stop = {"max_tokens": "max_tokens", "model_context_window_exceeded": "model_context_window_exceeded",
            "guardrail_intervened": "refusal", "content_filtered": "refusal"}.get(
        data.get("stopReason") or "", "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn")
    u = data.get("usage") or {}
    read, wrote = int(u.get("cacheReadInputTokens") or 0), int(u.get("cacheWriteInputTokens") or 0)
    return Reply(content, stop, int(u.get("inputTokens") or 0) + read + wrote, int(u.get("outputTokens") or 0), read, wrote)


def _to_responses(messages: list[dict]) -> list[dict]:
    items: list[dict] = []
    for m in messages:
        blocks = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": str(m["content"])}]
        if m["role"] == "assistant":
            text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            if text:
                items.append({"role": "assistant", "content": [{"type": "output_text", "text": text}]})
            for b in blocks:
                if b.get("type") == "tool_use":
                    items.append({"type": "function_call", "call_id": b["id"], "name": b["name"],
                                  "arguments": json.dumps(b.get("input") or {})})
        else:
            for b in blocks:
                if b.get("type") == "tool_result":
                    content = _result_text(b)
                    items.append({"type": "function_call_output", "call_id": b["tool_use_id"],
                                  "output": ("ERROR: " + content) if b.get("is_error") else content})
            text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            parts = [{"type": "input_image", "image_url": _data_url(b)} for b in blocks if b.get("type") == "image"]
            if text:
                parts.append({"type": "input_text", "text": text})
            if parts:
                items.append({"role": "user", "content": parts})
    return items


async def _responses(c, model, system, messages, tools, hooks) -> Reply:
    fn_tools = [{"type": "function", "name": t["name"], "description": t.get("description", ""),
                 "parameters": t["input_schema"], "strict": False} for t in tools]
    body: dict[str, Any] = {"model": model, "instructions": system, "input": _to_responses(messages),
                            "store": False, "stream": True}
    shapes = [{"tools": fn_tools}, {"tools": [{"type": "namespace", "name": "tether",
                                               "description": "Tether tools", "tools": fn_tools}]}] if fn_tools else [{}]
    tok = await chatgpt_access_token(c)
    last_err: Exception | None = None
    for shape in shapes:  # OpenAI's preview notes say function tools may need a namespace; try plain first
        try:
            return await _responses_once(c, {**body, **shape}, tok, hooks)
        except ProviderError as e:
            last_err = e
            if hooks.streamed or "tool" not in str(e).lower():
                raise
    raise last_err or ProviderError("ChatGPT request failed")


async def _responses_once(c, body, tok, hooks) -> Reply:
    text, final = "", None
    async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=30)) as h:
        async with h.stream("POST", f"{_base(c)}/responses", json=body,
                            headers={"Authorization": f"Bearer {tok}"}) as resp:
            await _raise_for(resp, "ChatGPT")
            async for ev in _sse(resp):
                t = ev.get("type", "")
                if t == "response.output_text.delta":
                    hooks.streamed = True
                    text += ev.get("delta", "")
                    hooks.text(ev.get("delta", ""))
                elif t == "response.output_item.added" and (ev.get("item") or {}).get("type") == "function_call":
                    hooks.tool_pending(ev["item"].get("name", ""))
                elif t == "response.completed":
                    final = ev.get("response") or {}
                elif t in ("response.failed", "response.incomplete", "error"):
                    err = (ev.get("response") or {}).get("error") or ev.get("error") or ev
                    code = err.get("code", "") if isinstance(err, dict) else ""
                    if code in ("subscription_sharing_usage_limit_exceeded", "subscription_sharing_usage_unavailable"):
                        raise ProviderError("Your ChatGPT plan's usage limit is reached or unavailable "
                                            "(see https://chatgpt.com/settings/usage).")
                    if t == "response.incomplete":
                        final = ev.get("response") or {}
                        break
                    raise ProviderError(f"ChatGPT: {err.get('message') if isinstance(err, dict) else err}")
    if final is None:
        raise ProviderError("ChatGPT ended the response early.")
    content: list[dict] = []
    out_text = ""
    for item in final.get("output") or []:
        if item.get("type") == "message":
            out_text += "".join(p.get("text", "") for p in item.get("content") or [] if p.get("type") == "output_text")
        elif item.get("type") == "function_call":
            args = _arguments(item.get("arguments"))
            name = item.get("name", "")
            if item.get("namespace"):
                name = name.split(".", 1)[-1]
            content.append({"type": "tool_use", "id": item.get("call_id") or item.get("id"), "name": name, "input": args})
    out_text = out_text or text
    if out_text:
        content.insert(0, {"type": "text", "text": out_text})
    u = final.get("usage") or {}
    stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
    if final.get("status") == "incomplete" or final.get("incomplete_details"):
        stop = "refusal" if (final.get("incomplete_details") or {}).get("reason") == "content_filter" else "max_tokens"
    return Reply(content, stop, int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0),
                 int((u.get("input_tokens_details") or {}).get("cached_tokens") or 0))


# --------------------------------------------------------- Sign in with ChatGPT ----
# OpenAI's open-source flow: OAuth 2.0 + PKCE against auth.openai.com with a loopback redirect URI.
# Tether runs on a server, so the browser lands on http://127.0.0.1:1455/auth/callback, which doesn't
# load; the person pastes that address back into Tether, which finishes the exchange.
CHATGPT_AUTH = "https://auth.openai.com/api/accounts/authorize"
CHATGPT_TOKEN = "https://auth.openai.com/api/accounts/oauth/token"
CHATGPT_REDIRECT = "http://127.0.0.1:1455/auth/callback"
CHATGPT_SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
CHATGPT_RESOURCE = "https://api.openai.com/v1"
_pending_chatgpt: dict[str, dict] = {}


def install_id() -> str:
    v = db.get_setting("install_id")
    if not v:
        v = f"urn:uuid:{uuid.uuid4()}"
        db.set_setting("install_id", v)
    return v


def chatgpt_start(conn_id: int) -> str:
    c = db.one("SELECT * FROM provider_connections WHERE id=?", (conn_id,))
    meta = json.loads(c.get("meta") or "{}")
    verifier = secrets.token_urlsafe(64)
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    for k, v in list(_pending_chatgpt.items()):
        if v["at"] < time.time() - 900:
            _pending_chatgpt.pop(k, None)
    _pending_chatgpt[state] = {"conn": conn_id, "verifier": verifier, "nonce": nonce, "at": time.time()}
    q = {"response_type": "code", "client_id": meta.get("client_id") or "dynamic_agent_client",
         "redirect_uri": CHATGPT_REDIRECT, "scope": CHATGPT_SCOPE, "resource": CHATGPT_RESOURCE,
         "state": state, "nonce": nonce, "code_challenge_method": "S256",
         "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(),
         "ext_agent_host_id": install_id()}
    if not meta.get("client_id"):
        q["agent_name_hint"] = "Tether"
    elif meta.get("email"):
        q["login_hint"] = meta["email"]
    return f"{CHATGPT_AUTH}?{urlencode(q)}"


async def chatgpt_finish(conn_id: int, pasted_url: str) -> dict:
    qs = parse_qs(urlparse(pasted_url.strip()).query)
    get = lambda k: (qs.get(k) or [""])[0]
    if get("error"):
        raise ProviderError(f"ChatGPT sign-in failed: {get('error_description') or get('error')}")
    flow = _pending_chatgpt.pop(get("state"), None)
    if not flow or flow["conn"] != conn_id:
        raise ProviderError("That address doesn't match a sign-in started here. Start the sign-in again.")
    c = db.one("SELECT * FROM provider_connections WHERE id=?", (conn_id,))
    meta = json.loads(c.get("meta") or "{}")
    client_id = get("client_id") or meta.get("client_id")
    if meta.get("client_id") and get("client_id") and get("client_id") != meta["client_id"]:
        raise ProviderError("ChatGPT returned a different client registration. Remove the connection and add it again.")
    if not client_id or not get("code"):
        raise ProviderError("The pasted address has no sign-in code. Copy the whole address from the address bar.")
    tokens = await _token_request({"grant_type": "authorization_code", "client_id": client_id, "code": get("code"),
                                   "code_verifier": flow["verifier"], "redirect_uri": CHATGPT_REDIRECT,
                                   "resource": CHATGPT_RESOURCE})
    if "chatgpt.tokens.use.direct" not in (tokens.get("scope") or ""):
        raise ProviderError("ChatGPT didn't grant plan usage (only Plus and Pro plans are eligible).")
    claims = _jwt_claims(tokens.get("id_token", ""))
    if claims.get("nonce") and claims["nonce"] != flow["nonce"]:
        raise ProviderError("ChatGPT sign-in failed a security check (nonce). Try again.")
    meta.update(client_id=client_id, email=claims.get("email") or meta.get("email") or "")
    _store_tokens(conn_id, meta, tokens)
    return meta


def _jwt_claims(token: str) -> dict:
    # The ID token arrives directly from OpenAI's token endpoint over TLS in exchange for our PKCE verifier,
    # so its claims are used for display (email) and the nonce check only, never for authorization.
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except Exception:
        return {}


async def _token_request(form: dict) -> dict:
    async with httpx.AsyncClient(timeout=30) as h:
        r = await h.post(CHATGPT_TOKEN, data=form, headers={"accept": "application/json"})
    if r.status_code >= 400:
        try:
            d = r.json()
            msg = d.get("error_description") or d.get("error") or r.text[:300]
        except Exception:
            msg = r.text[:300]
        raise ProviderError(f"ChatGPT token request failed ({r.status_code}): {msg}")
    return r.json()


def _store_tokens(conn_id: int, meta: dict, tokens: dict) -> None:
    old = json.loads(decrypt((db.one("SELECT secret_enc FROM provider_connections WHERE id=?", (conn_id,)) or {})
                             .get("secret_enc")) or "{}")
    secret = {"access_token": tokens["access_token"],
              "refresh_token": tokens.get("refresh_token") or old.get("refresh_token"),
              "id_token": tokens.get("id_token") or old.get("id_token"),
              "expires_at": time.time() + int(tokens.get("expires_in") or 3600)}
    db.ex("UPDATE provider_connections SET secret_enc=?, meta=?, updated_at=? WHERE id=?",
          (encrypt(json.dumps(secret)), json.dumps(meta), db.now(), conn_id))


async def chatgpt_access_token(c: dict) -> str:
    c = db.one("SELECT * FROM provider_connections WHERE id=?", (c["id"],)) or c
    secret = json.loads(decrypt(c.get("secret_enc")) or "{}")
    if not secret.get("access_token"):
        raise ProviderError("ChatGPT isn't signed in. Sign in under Settings > Model provider.")
    if secret.get("expires_at", 0) > time.time() + 120:
        return secret["access_token"]
    meta = json.loads(c.get("meta") or "{}")
    if not secret.get("refresh_token"):
        raise ProviderError("The ChatGPT sign-in expired. Sign in again under Settings > Model provider.")
    try:
        tokens = await _token_request({"grant_type": "refresh_token", "client_id": meta.get("client_id"),
                                       "refresh_token": secret["refresh_token"], "resource": CHATGPT_RESOURCE})
    except ProviderError as e:
        raise ProviderError(f"{e}. Sign in to ChatGPT again under Settings > Model provider.")
    _store_tokens(c["id"], meta, tokens)
    return tokens["access_token"]
