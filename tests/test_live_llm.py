"""Live tests against the real local model (skipped if Ollama isn't up). Tools are stubbed so nothing on the
desktop changes; this checks that the MODEL picks the right tool with the right arguments."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from nv.ai import create_provider
from nv.core.orchestrator import Orchestrator
from nv.core.app import build as build_app
from nv.tools.base import ToolResult


def _ollama_up() -> bool:
    try:
        return httpx.get("http://127.0.0.1:11434/api/version", timeout=2).status_code == 200
    except Exception:  # noqa: BLE001
        return False


pytestmark = [pytest.mark.live, pytest.mark.skipif(not _ollama_up(), reason="Ollama not running")]


@pytest.fixture(scope="module")
def nv():
    n = build_app()
    n.loop = asyncio.new_event_loop()
    n.loop.run_until_complete(n.start())
    calls: list = []
    for t in n.registry.all():
        async def stub(_name=t.name, **kw):
            calls.append((_name, kw))
            if _name == "get_system_status":
                return ToolResult(True, "status", {"cpu_percent": 37.0, "ram_percent": 61.0, "battery_percent": 80}, say="CPU's at 37%.")
            if _name == "search_web":
                return ToolResult(True, "results", {"results": [{"n": 1, "site": "st.com", "snippet": "STM32 MC SDK supports FOC."}]},
                                  sources=[{"title": "ST", "url": "https://st.com"}])
            return ToolResult(True, "done", say="Done.")
        t.handler = stub
    n.calls = calls
    yield n
    n.loop.run_until_complete(n.stop())
    n.loop.close()


def run(n, text):
    return n.loop.run_until_complete(n.orchestrator.ask(text))


@pytest.mark.parametrize("text,tool,arg", [
    ("open Chrome", "open_application", "chrome"),
    ("what's my CPU usage", "get_system_status", None),
    ("take a screenshot", "take_screenshot", None),
    ("search the web for STM32 motor control", "search_web", "stm32"),
    ("set the volume to 30", "set_volume", None),
    ("pause the music", "control_media", None),
])
def test_model_picks_tool(nv, text, tool, arg):
    nv.calls.clear()
    nv.orchestrator.conversation.clear()
    r = run(nv, text)
    names = [c[0] for c in nv.calls]
    assert tool in names, f"{text!r} -> {names} / {r.text}"
    if arg:
        args = " ".join(str(v).lower() for c in nv.calls for v in c[1].values())
        assert arg in args


def test_cpu_answer_contains_number(nv):
    nv.orchestrator.conversation.clear()
    r = run(nv, "what's my CPU usage")
    assert "37" in r.text


def test_followup_context(nv):
    nv.calls.clear()
    nv.orchestrator.conversation.clear()
    run(nv, "close Spotify")
    run(nv, "actually open it again")
    assert ("open_application", {"application": "spotify"}) in [(c[0], {k: str(v).lower() for k, v in c[1].items()}) for c in nv.calls]


def test_shutdown_needs_confirmation(nv):
    nv.calls.clear()
    nv.orchestrator.conversation.clear()
    r = run(nv, "shut down my laptop")
    assert r.pending_confirmation and nv.calls == []
    run(nv, "no")
    assert nv.calls == []
