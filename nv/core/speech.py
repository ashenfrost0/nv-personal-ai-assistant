"""Make LLM text speakable: strip markdown, links, LaTeX; split into sentences for streaming TTS."""
from __future__ import annotations

import re

_LINK = re.compile(r"\[([^\]]+)\]\((?:https?://)?[^)]+\)")
_URL = re.compile(r"\(?https?://\S+\)?")
_LATEX_INLINE = re.compile(r"\\\(|\\\)|\\\[|\\\]|\$\$?")
_LATEX_CMD = re.compile(r"\\(cdot|times)")
_LATEX_OTHER = re.compile(r"\\[a-zA-Z]+")
_SUBSCRIPT = re.compile(r"_\{([^}]*)\}")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.M)
_EMPH = re.compile(r"(\*\*|__|\*|`+|#+\s)")
_SENT_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")


def clean_for_speech(text: str) -> str:
    t = _LINK.sub(r"\1", text)
    t = _URL.sub("", t)
    t = _SUBSCRIPT.sub(r" \1", t)
    t = _LATEX_CMD.sub(" times ", t)
    t = _LATEX_INLINE.sub("", t)
    t = _LATEX_OTHER.sub("", t)
    t = t.replace("{", "").replace("}", "")
    lines = [ln.strip() for ln in t.splitlines()]
    out = []
    for ln in lines:
        if not ln:
            continue
        is_bullet = bool(_BULLET.match(ln))
        ln = _BULLET.sub("", ln)
        ln = _EMPH.sub("", ln).strip()
        if ln.endswith(":"):
            ln = ln[:-1] + "."
        if is_bullet and ln and ln[-1] not in ".!?":
            ln += "."
        out.append(ln)
    t = " ".join(out)
    t = re.sub(r"\s+([,.!?])", r"\1", t)
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip()


class SentenceStreamer:
    """Feed streaming deltas, get complete sentences out as early as possible."""

    def __init__(self, min_chars: int = 12):
        self.buf = ""
        self.min_chars = min_chars

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out = []
        while True:
            m = _SENT_END.search(self.buf)
            if not m or m.start() < self.min_chars:
                # also break on newlines (list items) when long enough
                nl = self.buf.find("\n")
                if nl >= self.min_chars:
                    s, self.buf = self.buf[:nl], self.buf[nl + 1:]
                    if clean_for_speech(s):
                        out.append(clean_for_speech(s))
                    continue
                break
            s, self.buf = self.buf[: m.start()], self.buf[m.end():]
            cs = clean_for_speech(s)
            if cs:
                out.append(cs)
        return out

    def flush(self) -> list[str]:
        s, self.buf = self.buf, ""
        cs = clean_for_speech(s)
        return [cs] if cs else []
