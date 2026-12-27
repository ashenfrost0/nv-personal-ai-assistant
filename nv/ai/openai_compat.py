"""OPTIONAL OpenAI-compatible provider (OpenAI, Gemini's OpenAI endpoint, LM Studio, etc.).

Never used unless brain.provider is set to 'openai' or 'gemini' AND a key exists in .env.
"""
from __future__ import annotations

import json
import os
from typing import AsyncIterator

import httpx

from .base import ChatChunk, LLMProvider, ProviderError, ToolCall

GEMINI_OPENAI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


class OpenAICompatProvider(LLMProvider):
    def __init__(self, name: str, base_url: str, api_key: str, model: str, temperature: float = 0.3):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self._client = httpx.AsyncClient(timeout=60, headers={"Authorization": f"Bearer {api_key}"})

    @classmethod
    def from_env(cls, kind: str) -> "OpenAICompatProvider":
        if kind == "openai":
            key = os.getenv("OPENAI_API_KEY")
            if not key:
                raise ProviderError("OPENAI_API_KEY not set in .env")
            return cls("openai", os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"), key,
                       os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
        if kind == "gemini":
            key = os.getenv("GEMINI_API_KEY")
            if not key:
                raise ProviderError("GEMINI_API_KEY not set in .env")
            return cls("gemini", GEMINI_OPENAI_URL, key, os.getenv("GEMINI_MODEL", "gemini-2.0-flash"))
        raise ProviderError(f"unknown provider {kind}")

    async def chat(self, messages: list[dict], tools: list[dict] | None = None, **opts) -> AsyncIterator[ChatChunk]:
        msgs = []
        for i, m in enumerate(messages):
            if m["role"] == "assistant" and m.get("tool_calls"):
                msgs.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": [
                    {"id": c.get("id") or f"call_{i}_{j}", "type": "function",
                     "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                    for j, c in enumerate(m["tool_calls"])]})
            elif m["role"] == "tool":
                msgs.append({"role": "tool", "tool_call_id": m.get("tool_call_id") or f"call_{i-1}_0",
                             "content": m["content"]})
            else:
                msgs.append({"role": m["role"], "content": m.get("content", "")})
        payload = {"model": self.model, "messages": msgs, "stream": True, "temperature": self.temperature}
        if tools:
            payload["tools"] = tools
        partial: dict[int, dict] = {}
        async with self._client.stream("POST", f"{self.base_url}/chat/completions", json=payload) as resp:
            if resp.status_code != 200:
                raise ProviderError(f"{self.name} HTTP {resp.status_code}: {(await resp.aread())[:300]!r}")
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                obj = json.loads(data)
                delta = (obj.get("choices") or [{}])[0].get("delta", {})
                for tc in delta.get("tool_calls") or []:
                    p = partial.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                    p["id"] = tc.get("id") or p["id"]
                    fn = tc.get("function", {})
                    p["name"] += fn.get("name") or ""
                    p["args"] += fn.get("arguments") or ""
                if delta.get("content"):
                    yield ChatChunk(content=delta["content"])
        calls = []
        for p in partial.values():
            try:
                args = json.loads(p["args"] or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(p["name"], args, p["id"]))
        yield ChatChunk(tool_calls=calls, done=True)

    async def aclose(self) -> None:
        await self._client.aclose()
