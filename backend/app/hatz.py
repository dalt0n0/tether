"""Hatz AI client.

Chat goes through Hatz's Anthropic-compatible route (POST {base}/anthropic/v1/messages), which
accepts any model enabled for the tenant and supports client-executed tools (tool_use/tool_result).
The model list comes from the native route GET {base}/chat/models.
"""
from __future__ import annotations

import time

import httpx
from anthropic import AsyncAnthropic

from . import db
from .security import decrypt
from .settings import settings

_FALLBACK_CONTEXT = 128_000


class HatzClient:
    def __init__(self) -> None:
        self._client: AsyncAnthropic | None = None
        self._key: str | None = None
        self._models: list[dict] = []
        self._models_at = 0.0

    @property
    def api_key(self) -> str:
        return decrypt(db.get_setting("hatz_api_key_override")) or settings.hatz_api_key

    @property
    def anthropic(self) -> AsyncAnthropic:
        key = self.api_key
        if not key:
            raise RuntimeError("No Hatz API key: set HATZ_API_KEY or add one under Settings.")
        if self._client is None or key != self._key:
            self._client = AsyncAnthropic(api_key=key, base_url=f"{settings.hatz_base_url}/anthropic",
                                          max_retries=2, timeout=600)
            self._key = key
        return self._client

    async def list_models(self, refresh: bool = False) -> list[dict]:
        if self._models and not refresh and time.time() - self._models_at < 600:
            return self._models
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(f"{settings.hatz_base_url}/chat/models", headers={"X-API-Key": self.api_key})
            r.raise_for_status()
            data = r.json().get("data", [])
        self._models = sorted(data, key=lambda m: (m.get("developer") or "", m.get("display_name") or m.get("name")))
        self._models_at = time.time()
        return self._models

    def context_window(self, model: str) -> int:
        for m in self._models:
            if m.get("name") == model and m.get("max_tokens"):
                return int(m["max_tokens"])
        return _FALLBACK_CONTEXT


hatz = HatzClient()
