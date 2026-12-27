"""Ollama provider (local, default). Uses /api/chat with native tool calling and streaming."""
from __future__ import annotations

import json
import logging
from typing import AsyncIterator

import httpx

from .base import ChatChunk, LLMProvider, ProviderError, ToolCall

log = logging.getLogger("nv.ai.ollama")


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, model: str, url: str = "http://127.0.0.1:11434", temperature: float = 0.3,
                 num_ctx: int = 6144, keep_alive: str = "30m", timeout: float = 120,
                 embedding_model: str | None = None, fallback_model: str | None = None, num_gpu: int | None = None):
        self.model = model
        self.fallback_model = fallback_model
        self.url = url.rstrip("/")
        self.temperature = temperature
        self.num_ctx = num_ctx
        self.keep_alive = keep_alive
        self.embedding_model = embedding_model
        self.num_gpu = num_gpu  # 99 = force all layers to GPU; None = let Ollama decide
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5))

    async def installed_models(self) -> list[str]:
        r = await self._client.get(f"{self.url}/api/tags")
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]

    async def health(self) -> tuple[bool, str]:
        try:
            models = await self.installed_models()
        except Exception as e:  # noqa: BLE001
            return False, f"Ollama not reachable at {self.url} ({e.__class__.__name__}). Start it with: ollama serve"
        if self.model not in models:
            if self.fallback_model and self.fallback_model in models:
                log.warning("model %s missing, falling back to %s", self.model, self.fallback_model)
                self.model = self.fallback_model
                return True, f"using fallback model {self.model}"
            return False, f"Model {self.model} not installed. Run: ollama pull {self.model}"
        return True, f"ollama ok, model {self.model}"

    async def warmup(self) -> None:
        """Load the model into VRAM so the first real request is fast."""
        try:
            r = await self._client.post(f"{self.url}/api/generate", json={
                "model": self.model, "prompt": "", "keep_alive": self.keep_alive, "options": self._options()})
            if r.status_code != 200 and self.num_gpu is not None:
                log.warning("full GPU load failed (%s) — letting Ollama split CPU/GPU", r.text[:200])
                self.num_gpu = None
        except Exception as e:  # noqa: BLE001
            log.warning("warmup failed: %s", e)

    def _options(self, temperature: float | None = None, model: str | None = None) -> dict:
        o = {"temperature": self.temperature if temperature is None else temperature, "num_ctx": self.num_ctx}
        if self.num_gpu is not None and (model is None or model == self.model):
            o["num_gpu"] = self.num_gpu
        return o

    async def chat(self, messages: list[dict], tools: list[dict] | None = None, **opts) -> AsyncIterator[ChatChunk]:
        payload: dict = {
            "model": opts.get("model", self.model),
            "messages": [_to_ollama_msg(m) for m in messages],
            "stream": True,
            "keep_alive": self.keep_alive,
            "options": self._options(opts.get("temperature"), opts.get("model", self.model)),
        }
        if tools:
            payload["tools"] = tools
        if "think" in opts:
            payload["think"] = opts["think"]
        try:
            async with self._client.stream("POST", f"{self.url}/api/chat", json=payload) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode(errors="replace")
                    if self.num_gpu is not None and ("memory" in body.lower() or "alloc" in body.lower()):
                        log.warning("GPU OOM with num_gpu=%s, retrying with automatic offload", self.num_gpu)
                        self.num_gpu = None
                        async for c in self.chat(messages, tools, **opts):
                            yield c
                        return
                    raise ProviderError(f"Ollama HTTP {resp.status_code}: {body[:300]}")
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    obj = json.loads(line)
                    if "error" in obj:
                        raise ProviderError(obj["error"])
                    msg = obj.get("message", {}) or {}
                    calls = [
                        ToolCall(name=tc["function"]["name"], arguments=_args(tc["function"].get("arguments")),
                                 id=tc.get("id", ""))
                        for tc in msg.get("tool_calls", []) or []
                    ]
                    stats = {}
                    if obj.get("done"):
                        stats = {k: obj.get(k) for k in ("total_duration", "load_duration", "prompt_eval_count",
                                                          "prompt_eval_duration", "eval_count", "eval_duration")}
                    yield ChatChunk(content=msg.get("content", "") or "", tool_calls=calls,
                                    done=bool(obj.get("done")), stats=stats)
        except httpx.ConnectError as e:
            raise ProviderError(f"Can't reach Ollama at {self.url}. Is it running?") from e
        except httpx.ReadTimeout as e:
            raise ProviderError("Ollama timed out") from e

    async def embed(self, texts: list[str]) -> list[list[float]] | None:
        if not self.embedding_model:
            return None
        try:
            # num_gpu=0: the embedding model runs on CPU (~40 ms) so it never evicts the chat model from VRAM
            r = await self._client.post(f"{self.url}/api/embed", json={"model": self.embedding_model, "input": texts,
                                                                        "keep_alive": self.keep_alive,
                                                                        "options": {"num_gpu": 0}}, timeout=30)
            r.raise_for_status()
            return r.json().get("embeddings")
        except Exception as e:  # noqa: BLE001
            log.warning("embedding failed: %s", e)
            return None

    async def generate_with_images(self, prompt: str, images_b64: list[str], model: str) -> str:
        r = await self._client.post(f"{self.url}/api/generate", json={
            "model": model, "prompt": prompt, "images": images_b64, "stream": False,
            "keep_alive": "5m", "options": {"temperature": 0.2}}, timeout=180)
        r.raise_for_status()
        return r.json().get("response", "").strip()

    async def aclose(self) -> None:
        await self._client.aclose()


def _args(a) -> dict:
    if isinstance(a, dict):
        return a
    if isinstance(a, str):
        try:
            return json.loads(a)
        except json.JSONDecodeError:
            return {}
    return {}


def _to_ollama_msg(m: dict) -> dict:
    out = {"role": m["role"], "content": m.get("content") or ""}
    if m.get("tool_calls"):
        out["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in m["tool_calls"]]
    if m["role"] == "tool" and m.get("name"):
        out["tool_name"] = m["name"]
    if m.get("images"):
        out["images"] = m["images"]
    return out
