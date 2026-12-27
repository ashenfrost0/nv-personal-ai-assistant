"""Memory tools: remember / recall / list_memories / forget."""
from __future__ import annotations

import re
from typing import Callable

from ..tools.base import Risk, Tool, ToolResult, obj
from .store import MemoryStore, is_sensitive

_SUBJECT = re.compile(r"^(?:that )?(?:my|the|our)\s+(?P<s>[\w' -]{2,40}?)\s+(?:is|are|was|were|has|have|lives|works)\b", re.I)
_THIS = re.compile(r"^\W*(this|that|it|what (i|we) (just )?(said|discussed|talked about))?\W*$", re.I)


def subject_of(text: str) -> str | None:
    m = _SUBJECT.match(text.strip())
    return m["s"].lower().strip() if m else None


def build_tools(store: MemoryStore, last_topic: Callable[[], str]) -> list[Tool]:
    async def remember(text: str = "", kind: str = "fact") -> ToolResult:
        if not text or _THIS.match(text):
            topic = last_topic()
            if not topic:
                return ToolResult(False, "There's nothing recent to remember yet.")
            text, kind = topic, "note"
        text = re.sub(r"^(that|to remember that)\s+", "", text.strip(), flags=re.I)
        r = await store.remember(text, kind, subject_of(text))
        return ToolResult(True, f"{'updated' if r['updated'] else 'saved'} memory #{r['id']}: {text}", {"id": r["id"]},
                          say="Got it, I'll remember that." if not r["updated"] else "Updated. I'll remember that.")

    async def recall(query: str, when: str | None = None) -> ToolResult:
        hits = await store.search(query, when=when, limit=6)
        if not hits:
            return ToolResult(True, f"No memories or past conversation found for '{query}'"
                              + (f" {when}" if when else "") + ". Say you don't remember.")
        return ToolResult(True, f"{len(hits)} memories found. Answer from them.",
                          {"memories": [{"text": h["text"], "when": h["created_human"], "type": h["source"]} for h in hits]})

    async def list_memories(query: str | None = None) -> ToolResult:
        items = await store.list(query, limit=30)
        if not items:
            return ToolResult(True, "no memories saved", say="I don't have any memories saved yet.")
        return ToolResult(True, f"{len(items)} memories", {"memories": [i["text"] for i in items[:15]]})

    async def forget(what: str) -> ToolResult:
        gone = await store.forget(what)
        if not gone:
            return ToolResult(False, f"I don't have anything saved about {what}.")
        return ToolResult(True, f"deleted: {[g['text'] for g in gone]}", say="Forgotten.")

    return [
        Tool("remember", "Save something to long-term memory when the user asks you to remember it. "
             "text='' means 'remember this' (the last thing discussed).",
             obj({"text": {"type": "string"}, "kind": {"type": "string", "enum": ["fact", "preference", "note", "event"]}}),
             remember, category="memory", direct_reply=True,
             risk_fn=lambda a: Risk.CONFIRM if is_sensitive(a.get("text", "")) else Risk.SAFE,
             describe=lambda a: f"save something sensitive to memory (\"{a.get('text')}\")"),
        Tool("recall", "Search long-term memory AND past conversations. Use for 'what did I tell you about X', "
             "'what's my …', 'do you remember …'. when = today | yesterday | last week | 3 days ago | YYYY-MM-DD.",
             obj({"query": {"type": "string"}, "when": {"type": "string"}}, ["query"]), recall, category="memory"),
        Tool("list_memories", "List what you remember about the user.", obj({"query": {"type": "string"}}),
             list_memories, category="memory"),
        Tool("forget", "Delete a memory the user asks you to forget.", obj({"what": {"type": "string"}}, ["what"]),
             forget, risk=Risk.CONFIRM, category="memory", direct_reply=True,
             describe=lambda a: f"forget everything about {a.get('what')}"),
    ]
