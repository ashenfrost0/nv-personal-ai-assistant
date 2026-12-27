"""Confirmation flow for CONFIRM-risk tools.

A pending action is held until the user says yes/no (voice or text) or presses a UI button.
Yes/no detection is deterministic (regex), never left to the LLM.
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field

from .registry import ValidatedCall

_YES = re.compile(
    r"^\s*(yes|yeah|yep|yup|ya|sure|ok(ay)?|confirm(ed)?|do it|go ahead|go for it|proceed|affirmative|"
    r"please do|yes please|absolutely|of course|correct|right|send it|delete it|shut it down|restart it|"
    r"haan|ha|haa|kar do)\b[\s\w,.!']*$",
    re.I,
)
_NO = re.compile(
    r"^\s*(no|nope|nah|cancel|stop|don'?t|do not|never ?mind|abort|negative|wait|hold on|not now|leave it|"
    r"nahi|mat)\b",
    re.I,
)


def classify_reply(text: str) -> str | None:
    """Return 'yes', 'no' or None (unrelated utterance)."""
    t = text.strip().strip(".!").lower()
    from ..voice.wake import strip_wake

    woke, rest = strip_wake(t)
    if woke and rest:
        t = rest.strip().strip(".!")
    if _NO.match(t):
        return "no"
    if _YES.match(t) and len(t.split()) <= 6:
        return "yes"
    return None


@dataclass
class PendingAction:
    calls: list[ValidatedCall]
    prompt: str
    origin: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    created: float = field(default_factory=time.time)

    def expired(self, timeout_s: float) -> bool:
        return time.time() - self.created > timeout_s


class ConfirmationManager:
    def __init__(self, timeout_s: float = 60):
        self.timeout_s = timeout_s
        self.pending: PendingAction | None = None

    def request(self, calls: list[ValidatedCall], prompt: str, origin: str) -> PendingAction:
        self.pending = PendingAction(calls, prompt, origin)
        return self.pending

    def take(self) -> PendingAction | None:
        p = self.pending
        self.pending = None
        if p and p.expired(self.timeout_s):
            return None
        return p

    def has_pending(self) -> bool:
        if self.pending and self.pending.expired(self.timeout_s):
            self.pending = None
        return self.pending is not None
