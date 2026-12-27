"""Memory engine: remember/update/search/forget, time-aware recall, sensitive guard, context injection."""
import asyncio
import time
from datetime import datetime, timedelta

import pytest

from nv.memory.store import MemoryStore, is_sensitive, parse_when, redact
from nv.memory.tools import build_tools, subject_of
from nv.tools.base import Risk
from nv.tools.registry import ToolRegistry


@pytest.fixture
def store(tmp_path):
    return MemoryStore(tmp_path / "m.db", embedder=None)


def run(coro):
    return asyncio.run(coro)


def test_remember_update_list_delete(store):
    r1 = run(store.remember("my laptop is called Beast", subject=subject_of("my laptop is called Beast")))
    r2 = run(store.remember("my laptop is called Titan", subject=subject_of("my laptop is called Titan")))
    assert r1["id"] == r2["id"] and r2["updated"]          # same subject → updated, not duplicated
    items = run(store.list())
    assert len(items) == 1 and "Titan" in items[0]["text"]
    assert run(store.delete(items[0]["id"])) and run(store.list()) == []


def test_keyword_search_and_context(store):
    run(store.remember("my laptop is called Beast", subject="laptop"))
    run(store.remember("I prefer dark mode everywhere", kind="preference"))
    hits = run(store.search("what is my laptop called", include_log=False))
    assert hits and "Beast" in hits[0]["text"]
    ctx = run(store.context_for("what's my laptop called?"))
    assert "Beast" in ctx


def test_time_aware_conversation_recall(store):
    run(store.log_turn("my EEE project is a buck converter with an STM32", "Nice, sounds fun."))
    # move that turn to yesterday
    yday = (datetime.now() - timedelta(days=1)).replace(hour=15).timestamp()
    store._exec("UPDATE conversation_log SET ts=?", (yday,))
    run(store.log_turn("open chrome please", "Chrome is open."))
    hits = run(store.search("project", when="yesterday"))
    assert hits and "buck converter" in hits[0]["text"]
    assert not run(store.search("chrome", when="yesterday"))


def test_parse_when():
    s, e = parse_when("yesterday")
    assert e - s == 86400
    assert parse_when("3 days ago") and parse_when("last week") and parse_when("2026-09-30")
    assert parse_when("someday") is None


def test_sensitive_guard(store):
    assert is_sensitive("my bank password is hunter2") and is_sensitive("card 4111 1111 1111 1111")
    assert not is_sensitive("my laptop is called Beast")
    assert "[number]" in redact("my card is 4111 1111 1111 1111")
    reg = ToolRegistry()
    reg.register_all(build_tools(store, lambda: "User said: my EEE project uses STM32\nN-V replied: cool"))
    assert reg.validate("remember", {"text": "my email password is abc123"}).risk is Risk.CONFIRM
    assert reg.validate("remember", {"text": "my laptop is called Beast"}).risk is Risk.SAFE
    assert reg.validate("forget", {"what": "laptop"}).risk is Risk.CONFIRM
    # "remember this" stores the last topic
    v = reg.validate("remember", {"text": "this"})
    r = run(v.tool.handler(**v.args))
    assert r.ok and "STM32" in run(store.list())[0]["text"]
