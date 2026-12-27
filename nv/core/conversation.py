"""Conversation state: rolling message history incl. tool calls, so follow-ups like
"actually open it again" resolve against what just happened."""
from __future__ import annotations

import json
import time
from collections import deque
from dataclasses import dataclass, field


@dataclass
class Turn:
    user: str
    reply: str = ""
    origin: str = "laptop"
    tools: list[dict] = field(default_factory=list)  # [{name, args, ok, message}]
    ts: float = field(default_factory=time.time)


class Conversation:
    def __init__(self, max_messages: int = 16):
        self.max_messages = max_messages
        self.messages: deque[dict] = deque(maxlen=200)
        self.turns: deque[Turn] = deque(maxlen=50)

    def add(self, msg: dict) -> None:
        self.messages.append(msg)

    def window(self) -> list[dict]:
        """Last N messages, never starting on an orphan tool result."""
        msgs = list(self.messages)[-self.max_messages:]
        while msgs and msgs[0]["role"] in ("tool",):
            msgs.pop(0)
        if msgs and msgs[0]["role"] == "assistant" and msgs[0].get("tool_calls"):
            msgs.pop(0)
            while msgs and msgs[0]["role"] == "tool":
                msgs.pop(0)
        return msgs

    def last_turn(self) -> Turn | None:
        return self.turns[-1] if self.turns else None

    def last_topic_text(self) -> str:
        """The last substantive exchange (for 'remember this')."""
        for t in reversed(self.turns):
            if t.user and not t.user.lower().startswith("remember"):
                return f"User said: {t.user}\nN-V replied: {t.reply}"
        return ""

    def clear(self) -> None:
        self.messages.clear()
        self.turns.clear()

    def dump(self) -> str:
        return json.dumps(list(self.messages), indent=1, default=str)
