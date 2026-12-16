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

Claude.ai (Pro/Max) subscriptions are deliberately not supported: Anthropic does not allow third-party
apps to offer Claude.ai sign-in or to route requests through consumer plan credentials.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlparse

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
}
FALLBACK_CONTEXT = 128_000
_NO_STREAM: set[tuple[str, str]] = set()  # (kind, model) whose streaming failed once


class ProviderError(RuntimeError):
    pass


@dataclass
class Reply:
    content: list[dict]
    stop_reason: str | None
    input_tokens: int = 0
    output_tokens: int = 0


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
            "allowed": [k for k in allowed if k in KINDS]}


def conn_out(c: dict) -> dict:
    meta = json.loads(c.get("meta") or "{}")
    return {"id": c["id"], "kind": c["kind"], "label": c["label"] or KINDS[c["kind"]]["label"],
            "kind_label": KINDS[c["kind"]]["label"], "base_url": c.get("base_url") or "",
            "shared": c["owner_id"] is None, "has_secret": bool(c.get("secret_enc")),
            "account": meta.get("email") or "", "signed_in": bool(c.get("secret_enc")) or c["kind"] != "chatgpt",
            "updated_at": c.get("updated_at")}


def usable_connections(user_id: int) -> list[dict]:
    """The connections this person's chats may use under the current policy."""
    p = policy()
    if p["mode"] == "personal":
        rows = db.q("SELECT * FROM provider_connections WHERE owner_id=? ORDER BY id", (user_id,))
        rows = [r for r in rows if r["kind"] in p["allowed"]]
    else:
        rows = db.q("SELECT * FROM provider_connections WHERE owner_id IS NULL ORDER BY id")
        rows = [r for r in rows if not KINDS[r["kind"]].get("personal_only")]
    return [r for r in rows if r.get("secret_enc")]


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


def context_window(c: dict, model: str) -> int:
    for m in (_model_cache.get(c["id"]) or (0, []))[1]:
        if m["id"] == model:
            return m["context"]
    return FALLBACK_CONTEXT


def forget(conn_id: int) -> None:
    _model_cache.pop(conn_id, None)


# ----------------------------------------------------------------- completions ----
async def complete(c: dict, model: str, system: str, messages: list[dict], tools: list[dict],
                   max_tokens: int, hooks: Hooks) -> Reply:
    api = KINDS[c["kind"]]["api"]
    if api == "anthropic":
        return await _anthropic(c, model, system, messages, tools, max_tokens, hooks)
    tools = [t for t in tools if "input_schema" in t]  # server tools (web search) are Anthropic-only
    if api == "chat":
        return await _chat(c, model, system, messages, tools, max_tokens, hooks)
    return await _responses(c, model, system, messages, tools, hooks)


async def _anthropic(c, model, system, messages, tools, max_tokens, hooks) -> Reply:
    base = f"{_base(c)}/anthropic" if c["kind"] == "hatz" else _base(c)
    client = AsyncAnthropic(api_key=decrypt(c["secret_enc"]), base_url=base, max_retries=2, timeout=600)
    kwargs = dict(model=model, max_tokens=max_tokens, system=system, messages=messages, tools=tools)
    key = (c["kind"], model)
    try:
        if key in _NO_STREAM:
            raise _SkipStream()
        async with client.messages.stream(**kwargs) as stream:
            async for ev in stream:
                if ev.type == "text":
                    hooks.streamed = True
                    hooks.text(ev.text)
                elif ev.type == "content_block_start" and getattr(ev.content_block, "type", "") == "tool_use":
                    hooks.tool_pending(ev.content_block.name)
            msg = await stream.get_final_message()
    except Exception as e:
        if hooks.streamed:
            raise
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
    return Reply([b.model_dump(mode="json", exclude_none=True) for b in msg.content], msg.stop_reason,
                 getattr(u, "input_tokens", 0) or 0, getattr(u, "output_tokens", 0) or 0)


class _SkipStream(Exception):
    pass


def _result_text(b: dict) -> str:
    c = b.get("content")
    if isinstance(c, list):
        return "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
    return str(c or "")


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
            if text:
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
        raise ProviderError(f"{what} returned {resp.status_code}: {body}")


async def _chat(c, model, system, messages, tools, max_tokens, hooks) -> Reply:
    body: dict[str, Any] = {"model": model, "messages": _to_chat(system, messages), "stream": True,
                            "stream_options": {"include_usage": True}}
    body["max_completion_tokens" if c["kind"] == "openai" else "max_tokens"] = max_tokens
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                           "parameters": t["input_schema"]}} for t in tools]
    headers = {"Authorization": f"Bearer {decrypt(c['secret_enc'])}"}
    if c["kind"] == "openrouter":
        headers.update({"X-Title": "Tether", "HTTP-Referer": "https://github.com/dalt0n0/tether"})
    text, calls, finish, usage = "", {}, None, {}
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
                        slot = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                            hooks.tool_pending(slot["name"])
                        slot["args"] += fn.get("arguments") or ""
                    finish = ch.get("finish_reason") or finish
    content: list[dict] = [{"type": "text", "text": text}] if text else []
    for i in sorted(calls):
        s = calls[i]
        try:
            args = json.loads(s["args"] or "{}")
        except json.JSONDecodeError:
            args = {"_unparsed": s["args"]}
        content.append({"type": "tool_use", "id": s["id"] or f"call_{secrets.token_hex(6)}", "name": s["name"],
                        "input": args if isinstance(args, dict) else {"value": args}})
    stop = "tool_use" if calls else ("max_tokens" if finish == "length" else "end_turn")
    return Reply(content, stop, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0))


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
            if text:
                items.append({"role": "user", "content": [{"type": "input_text", "text": text}]})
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
            try:
                args = json.loads(item.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"_unparsed": item.get("arguments")}
            name = item.get("name", "")
            if item.get("namespace"):
                name = name.split(".", 1)[-1]
            content.append({"type": "tool_use", "id": item.get("call_id") or item.get("id"), "name": name, "input": args})
    out_text = out_text or text
    if out_text:
        content.insert(0, {"type": "text", "text": out_text})
    u = final.get("usage") or {}
    stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
    return Reply(content, stop, int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0))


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
