"""Orchestrator flow with a scripted (mock) LLM: tool execution, direct replies, confirmations, context, blocking."""
from __future__ import annotations

import pytest

from nv.core.orchestrator import Orchestrator
from nv.tools.base import Risk, Tool, ToolResult, obj
from nv.tools.registry import ToolRegistry

from .conftest import FakeProvider


def build(settings, bus, script, executed):
    reg = ToolRegistry()

    async def open_application(application):
        executed.append(("open", application))
        return ToolResult(True, f"{application} is open.", say=f"{application.title()} is open.")

    async def close_application(application):
        executed.append(("close", application))
        return ToolResult(True, f"{application} is closed.", say=f"{application.title()} is closed.")

    async def shutdown_computer():
        executed.append(("shutdown",))
        return ToolResult(True, "shutting down", say="Shutting down.")

    async def get_system_status():
        executed.append(("status",))
        return ToolResult(True, "status", {"cpu_percent": 23.5})

    app = obj({"application": {"type": "string"}}, ["application"])
    reg.register_all([
        Tool("open_application", "", app, open_application, direct_reply=True),
        Tool("close_application", "", app, close_application, direct_reply=True,
             risk_fn=lambda a: Risk.BLOCKED if a["application"] == "lsass" else Risk.SAFE),
        Tool("shutdown_computer", "", obj({}), shutdown_computer, risk=Risk.CONFIRM,
             describe=lambda a: "shut down the laptop"),
        Tool("get_system_status", "", obj({}), get_system_status),
    ])
    prov = FakeProvider(script)
    return Orchestrator(settings, prov, reg, bus), prov


@pytest.mark.asyncio
async def test_direct_action_reply(settings, bus):
    ex = []
    o, prov = build(settings, bus, [[("open_application", {"application": "chrome"})]], ex)
    r = await o.ask("open chrome")
    assert ex == [("open", "chrome")]
    assert r.text == "Chrome is open."
    assert len(prov.calls) == 1  # no second LLM round trip for simple actions


@pytest.mark.asyncio
async def test_info_tool_goes_back_to_llm(settings, bus):
    ex = []
    o, prov = build(settings, bus, [[("get_system_status", {})], "CPU is at 23.5 percent."], ex)
    r = await o.ask("what's my cpu usage")
    assert "23.5" in r.text
    tool_msgs = [m for m in prov.calls[1] if m["role"] == "tool"]
    assert tool_msgs and "23.5" in tool_msgs[0]["content"]


@pytest.mark.asyncio
async def test_confirmation_yes_and_no(settings, bus):
    ex = []
    o, _ = build(settings, bus, [[("shutdown_computer", {})], [("shutdown_computer", {})]], ex)
    r = await o.ask("shut down my laptop")
    assert r.pending_confirmation and "go ahead" in r.text and ex == []
    r = await o.ask("no")
    assert ex == [] and "ancel" in r.text or "won't" in r.text
    r = await o.ask("shut down my laptop")
    r = await o.ask("yes")
    assert ex == [("shutdown",)]


@pytest.mark.asyncio
async def test_unrelated_reply_drops_pending(settings, bus):
    ex = []
    o, _ = build(settings, bus, [[("shutdown_computer", {})], [("open_application", {"application": "chrome"})]], ex)
    await o.ask("shut down")
    await o.ask("open chrome instead")
    assert ex == [("open", "chrome")]
    assert not o.confirm.has_pending()


@pytest.mark.asyncio
async def test_context_is_kept(settings, bus):
    ex = []
    o, prov = build(settings, bus, [[("close_application", {"application": "spotify"})],
                                    [("open_application", {"application": "spotify"})]], ex)
    await o.ask("close spotify")
    await o.ask("actually open it again")
    second = prov.calls[1]
    # the previous tool call must be in the history the model sees
    assert any(m.get("tool_calls") and m["tool_calls"][0]["name"] == "close_application" for m in second)
    assert ex == [("close", "spotify"), ("open", "spotify")]


@pytest.mark.asyncio
async def test_blocked_never_executes(settings, bus):
    ex = []
    o, prov = build(settings, bus, [[("close_application", {"application": "lsass"})], "I can't do that."], ex)
    r = await o.ask("kill lsass")
    assert ex == [] and "can't" in r.text
    assert "BLOCKED" in [m for m in prov.calls[1] if m["role"] == "tool"][0]["content"]


@pytest.mark.asyncio
async def test_hallucinated_shell_tool_rejected(settings, bus):
    ex = []
    o, prov = build(settings, bus, [[("run_shell_command", {"cmd": "del /s C:"})], "I can't run shell commands."], ex)
    await o.ask("delete everything")
    assert ex == []
    assert "BLOCKED" in [m for m in prov.calls[1] if m["role"] == "tool"][0]["content"]


@pytest.mark.asyncio
async def test_json_text_tool_call_fallback(settings, bus):
    ex = []
    o, _ = build(settings, bus, ['{"tool": "open_application", "arguments": {"application": "chrome"}}'], ex)
    r = await o.ask("open chrome")
    assert ex == [("open", "chrome")] and r.text == "Chrome is open."


@pytest.mark.asyncio
async def test_name_only_is_instant(settings, bus):
    o, prov = build(settings, bus, [], [])
    r = await o.ask("Hey N-V")
    assert prov.calls == [] and r.text


@pytest.mark.asyncio
async def test_events_published(settings, bus):
    events = []
    bus.subscribe(lambda e: events.append(e["type"]))
    o, _ = build(settings, bus, [[("open_application", {"application": "chrome"})]], [])
    await o.ask("open chrome")
    for t in ("user_message", "state", "tool_call", "tool_result", "assistant_message"):
        assert t in events


@pytest.mark.asyncio
async def test_false_action_claim_is_retried(settings, bus):
    ex = []
    o, prov = build(settings, bus, ["Opened Chrome. Done.", [("open_application", {"application": "chrome"})]], ex)
    r = await o.ask("open chrome")
    assert ex == [("open", "chrome")] and r.text == "Chrome is open."
    assert len(prov.calls) == 2


@pytest.mark.asyncio
async def test_false_action_claim_never_spoken(settings, bus):
    ex = []
    o, _ = build(settings, bus, ["Done, it's open.", "Done, opened."], ex)
    deltas = []
    async for ev in o.run_turn("open chrome"):
        if ev["type"] == "delta":
            deltas.append(ev["text"])
    assert ex == [] and "Done" not in "".join(deltas) and "couldn't" in "".join(deltas)


def test_prompt_fits_context_window(settings, bus):
    orch, _ = build(settings, bus, [], [])
    orch.settings.get = lambda k, d=None: 4096 if k == "brain.num_ctx" else d
    head = [{"role": "system", "content": "sys"}]
    history = [{"role": "user", "content": "x" * 3000}, {"role": "assistant", "content": "y" * 3000}] * 4
    tail = [{"role": "user", "content": "hi"}, {"role": "tool", "name": "search_web", "content": "z" * 20000}]
    msgs = orch._fit(head, history, tail)
    assert sum(len(str(m)) for m in msgs) // 3 < 4096
    assert msgs[0]["role"] == "system" and msgs[-2]["content"] == "hi"
    assert msgs[1]["role"] != "tool"
