from __future__ import annotations

from ..config import Settings
from .base import LLMProvider, ProviderError


def create_provider(settings: Settings) -> LLMProvider:
    """Build the configured provider. Ollama is the default and needs no keys."""
    b = settings.section("brain")
    kind = b.get("provider", "ollama")
    if kind in ("openai", "gemini"):
        from .openai_compat import OpenAICompatProvider
        return OpenAICompatProvider.from_env(kind)
    from .ollama import OllamaProvider
    return OllamaProvider(
        model=b["model"], url=b.get("ollama_url", "http://127.0.0.1:11434"),
        temperature=b.get("temperature", 0.3), num_ctx=b.get("num_ctx", 6144),
        keep_alive=b.get("keep_alive", "30m"), timeout=b.get("request_timeout", 120),
        embedding_model=settings.get("memory.embedding_model") if settings.get("memory.embeddings") else None,
        fallback_model=b.get("fallback_model"), num_gpu=b.get("num_gpu"),
    )


__all__ = ["create_provider", "LLMProvider", "ProviderError"]
