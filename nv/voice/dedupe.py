"""Cross-device voice hygiene.

1. Dedupe: when the laptop mic and the phone mic both hear the same "Hey Envy …", answer only once.
2. Echo filter: a mic hearing N-V's own reply (from the laptop speakers or the phone) must not treat it as a command.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque

from rapidfuzz import fuzz

_WORD = re.compile(r"[a-z0-9']+")


class VoiceDedupe:
    def __init__(self, window_s: float = 4.0, echo_window_s: float = 15.0):
        self.window_s = window_s
        self.echo_window_s = echo_window_s
        self._last: tuple[str, str, float] | None = None   # (normalised text, device, time)
        self._spoken: deque[tuple[str, float]] = deque(maxlen=8)
        self._lock = threading.Lock()

    @staticmethod
    def _norm(text: str) -> str:
        return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()

    def claim(self, text: str, device: str) -> bool:
        """True if this device should handle the utterance; False if another device just handled the same words."""
        n = self._norm(text)
        now = time.time()
        with self._lock:
            if self._last and self._last[1] != device and now - self._last[2] < self.window_s \
                    and fuzz.ratio(n, self._last[0]) >= 75:
                return False
            self._last = (n, device, now)
            return True

    # ------------------------------------------------------------------ echo
    def spoken(self, text: str) -> None:
        """Remember something N-V just said out loud (any device)."""
        with self._lock:
            self._spoken.append((self._norm(text), time.time()))

    def is_echo(self, heard: str) -> bool:
        """Does this transcript look like N-V's own recent speech picked up by a microphone?"""
        h = self._norm(heard)
        hw = _WORD.findall(h)
        if len(hw) < 3:
            return False
        now = time.time()
        with self._lock:
            recent = [s for s, t in self._spoken if now - t < self.echo_window_s]
        for s in recent:
            sw = set(_WORD.findall(s))
            overlap = sum(w in sw for w in hw) / len(hw)
            if overlap >= 0.6 or fuzz.partial_ratio(h, s) >= 85:
                return True
        return False
