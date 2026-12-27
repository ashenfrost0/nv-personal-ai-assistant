"""LLM provider interface. Ollama is the default; cloud providers are optional add-ons."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import AsyncIterator


@dataclass
class ToolCall:
    name: str
    arguments: dict
    id: str = ""


@dataclass
class ChatChunk:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    done: bool = False
    stats: dict = field(default_factory=dict)


class LLMProvider(ABC):
    name: str = "base"

    @abstractmethod
    def chat(self, messages: list[dict], tools: list[dict] | None = None, **opts) -> AsyncIterator[ChatChunk]:
        """Stream a chat completion. Yields content deltas; tool calls arrive in one or more chunks."""

    async def health(self) -> tuple[bool, str]:
        return True, "ok"

    async def warmup(self) -> None:
        pass

    async def embed(self, texts: list[str]) -> list[list[float]] | None:
        return None

    async def aclose(self) -> None:
        pass


class ProviderError(Exception):
    pass
