"""Dictation mode: speak → clean text typed into the focused app (any app).

Cleanup (local LLM, only when needed): removes fillers (um, uh, like, you know), applies self-corrections
("meet at 2... no, 3pm" → "Meet at 3pm."), fixes punctuation/capitalisation. Spoken commands while dictating:
"new line", "new paragraph", "delete that"/"scratch that", "stop dictation".
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger("nv.dictation")

STOP = re.compile(r"^\W*(stop|end|finish|exit|cancel|quit)( the)? (dictation|dictating|typing)\W*$|^\W*(that'?s all|done dictating|i'?m done)\W*$", re.I)
NEWLINE = re.compile(r"^\W*new ?line\W*$", re.I)
NEWPARA = re.compile(r"^\W*new paragraph\W*$", re.I)
UNDO = re.compile(r"^\W*(delete|scratch|undo|remove) (that|this|it|the last (bit|sentence|line))\W*$", re.I)
NEEDS_CLEANUP = re.compile(r"\b(um+|uh+|erm|hmm|you know|i mean|no wait|wait no|sorry|actually|scratch that|rather|"
                           r"make that|i meant|or rather)\b|\blike,|\bno,|\.\.\.", re.I)

CLEAN_PROMPT = ("You clean up dictated text. Remove filler words (um, uh, like, you know, I mean). When the speaker "
                "corrects themselves (\"at 2... no, 3pm\", \"Monday, sorry, Tuesday\"), keep ONLY the corrected version. "
                "Fix punctuation and capitalisation. Do not add, answer, explain or translate anything. "
                "Output only the cleaned text.")


class Dictation:
    def __init__(self, provider):
        self.provider = provider
        self.active = False
        self.history: list[str] = []      # typed chunks (for "delete that")

    async def clean(self, text: str) -> str:
        text = text.strip()
        if not NEEDS_CLEANUP.search(text):
            return text
        out = ""
        try:
            async for ch in self.provider.chat([{"role": "system", "content": CLEAN_PROMPT},
                                                {"role": "user", "content": text}], None, temperature=0.0):
                out += ch.content
        except Exception as e:  # noqa: BLE001
            log.warning("cleanup failed: %s", e)
            return text
        out = out.strip().strip('"')
        # guard against the model answering instead of cleaning
        return out if 0 < len(out) <= len(text) * 1.3 + 10 else text

    async def handle(self, text: str, type_text, press_key) -> str:
        """Returns 'stop' when dictation ends, else ''."""
        t = text.strip()
        if STOP.match(t):
            self.active = False
            return "stop"
        if NEWLINE.match(t):
            press_key("enter")
            self.history.append("\n")
            return ""
        if NEWPARA.match(t):
            press_key("enter")
            press_key("enter")
            self.history.append("\n\n")
            return ""
        if UNDO.match(t):
            if self.history:
                last = self.history.pop()
                for _ in range(len(last)):
                    press_key("backspace")
            return ""
        cleaned = await self.clean(t)
        if not cleaned:
            return ""
        prev = "".join(self.history).rstrip()
        if not prev or prev[-1] in ".!?\n":
            cleaned = cleaned[0].upper() + cleaned[1:]      # new sentence → capital letter
        chunk = cleaned + " "
        type_text(chunk)
        self.history.append(chunk)
        log.info("dictated %r → %r", t, cleaned)
        return ""
