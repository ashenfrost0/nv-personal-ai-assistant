"""Wake word detection.

1) openWakeWord (local ONNX, low CPU). Until a custom "hey_envy" model is trained (docs/WAKEWORD.md) the pretrained
   "hey_jarvis" model is used as a stand-in.
2) Transcript wake: any speech segment whose transcript starts with "N-V"/"Hey N-V" (also catches "N-V, open
   Chrome" in one breath). Whisper only runs when the VAD hears speech, so idle CPU stays low.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import numpy as np

log = logging.getLogger("nv.wake")

# Whisper renderings of "N-V" ("Envy"): envy, NV, N.V., N-V, envie...
_WAKE_RE = re.compile(
    # bare name (accent spellings Whisper produces), or "hey …" + a looser sound-alike (navy, MV, in-v)
    r"^\W*(?:(?:(?:hey|hi|hay|hai|yay|okay|ok|yo)[\s,.-]*)?(?:envy|envie|envi|envee|anvy|invy|anbi|enbi|anvi|nv|n\.\s?v\.?|n-v|n v|nb|and v|"
    r"a[\s.-]?n[\s.-]?v|en[\s-]v|(?:a |k )?and [bv](?=\s*[,.!?]|\s*$))|(?:hey|hi|hay|hai|yay|okay|ok)[\s,.-]*(?:navy|mv|m-v|in[\s-]?v|nvy|anbi|anbe|enbi|enby|anvi|anvee|ambi|embi|nvee|nbe))(?![a-z])[\s,.!?-]*",
    re.I,
)


_ADDRESSED = re.compile(
    r"^\W*(please |hey |ok |okay )?(what|what's|whats|how|why|when|where|who|which|is|are|can you|could you|would you|"
    r"will you|do you|did you|tell me|show me|give me|find|search|google|look up|open|close|launch|start|play|pause|"
    r"resume|stop|skip|next|previous|mute|unmute|set|turn|lower|raise|increase|decrease|take|lock|shut|restart|"
    r"remind|remember|forget|call|text|send|copy|paste|type|press|explain|calculate|convert|check|read|write|create|"
    r"make|move|rename|delete|switch|go to|navigate|translate|details?|info|information|define|meaning|news|"
    r"weather|status|any|who's|where's|when's|how's|can i|should i|let's|let me|i want|i need|show)\b",
    re.I,
)


def addressed_to_assistant(text: str) -> bool:
    """Always-listen filter: does this utterance sound like a request/question for the assistant (not chatter/TV)?"""
    t = text.strip()
    words = t.split()
    if len(words) < 2 or len(words) > 28:
        return False
    return bool(_ADDRESSED.match(t))


def strip_wake(text: str) -> tuple[bool, str]:
    """(woke, remainder). 'Hey N-V, open Chrome.' → (True, 'open Chrome.')"""
    m = _WAKE_RE.match(text.strip())
    if not m:
        return False, text
    return True, text[m.end():].strip()


class WakeWordDetector:
    FRAME = 1280  # 80 ms at 16 kHz — openWakeWord's native frame

    def __init__(self, model_names: list[str], custom_model: str | None = None, threshold: float = 0.5):
        from openwakeword.model import Model

        import openwakeword

        base = Path(os.path.dirname(openwakeword.__file__)) / "resources" / "models"
        paths: list[str] = []
        if custom_model and Path(custom_model).exists():
            paths.append(str(custom_model))
            log.info("using custom wake word model %s", custom_model)
        for n in model_names:
            p = base / f"{n}_v0.1.onnx"
            if not p.exists():
                import openwakeword.utils as u
                u.download_models(model_names=[n])
            if p.exists():
                paths.append(str(p))
        if not paths:
            raise RuntimeError("no wake word models available")
        self.model = Model(wakeword_models=paths, inference_framework="onnx")
        self.threshold = threshold
        self.names = list(self.model.models.keys())

    def process(self, frame_int16: np.ndarray) -> str | None:
        scores = self.model.predict(frame_int16)
        for name, score in scores.items():
            if score >= self.threshold:
                self.model.reset()
                return name
        return None

    def reset(self) -> None:
        self.model.reset()
