from __future__ import annotations

import sys
from pathlib import Path
from typing import AsyncIterator

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nv.ai.base import ChatChunk, LLMProvider, ToolCall  # noqa: E402
from nv.config import Settings  # noqa: E402
from nv.core.events import EventBus  # noqa: E402


class FakeProvider(LLMProvider):
    """Scripted LLM: each entry is either a str (text reply) or a list of (tool, args)."""
    name = "fake"

    def __init__(self, script: list):
        self.script = list(script)
        self.calls: list[list[dict]] = []

    async def chat(self, messages, tools=None, **opts) -> AsyncIterator[ChatChunk]:
        self.calls.append(messages)
        step = self.script.pop(0) if self.script else "ok."
        if isinstance(step, str):
            for word in step.split(" "):
                yield ChatChunk(content=word + " ")
            yield ChatChunk(done=True)
        else:
            yield ChatChunk(tool_calls=[ToolCall(n, a) for n, a in step], done=True)


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings(override_path=tmp_path / "override.yaml")
    s.set("assistant.boss_probability", 0.0, persist=False)
    return s


@pytest.fixture
def bus() -> EventBus:
    return EventBus()


def pytest_configure(config):
    config.addinivalue_line("markers", "live: needs Ollama running with the configured model")
    config.addinivalue_line("markers", "desktop: performs real actions on this Windows desktop")
