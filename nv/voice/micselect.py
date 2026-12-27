"""Pick a microphone that actually delivers audio.

Some laptops (Intel Smart Sound DMIC arrays) can output digital silence on the normal Windows capture path — e.g. when a
hardware mic-mute key is on, or the DSP is stuck — while the raw array (WDM-KS) still works. We probe the default device
first and fall back to the raw array, downmixing/resampling to 16 kHz mono.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("nv.mic")


@dataclass
class MicChoice:
    device: int | None
    samplerate: int
    channels: int
    use_channels: list[int]
    label: str


def _probe(dev: int | None, sr: int, ch: int, seconds: float = 0.8) -> np.ndarray | None:
    import sounddevice as sd

    try:
        a = sd.rec(int(seconds * sr), samplerate=sr, channels=ch, dtype="int16", device=dev, blocking=True)
        return a
    except Exception as e:  # noqa: BLE001
        log.debug("probe %s failed: %s", dev, e)
        return None


def choose_mic(preferred: int | str | None = None) -> MicChoice:
    import sounddevice as sd

    if preferred is None:
        # NOTE: Intel Smart Sound mics output pure digital silence when nobody speaks (noise suppression), so a quiet
        # probe does NOT mean the mic is broken. Only probe/fall back when explicitly configured as "auto".
        return MicChoice(None, 16000, 1, [0], "default")
    if preferred != "auto":
        info = sd.query_devices(preferred)
        return MicChoice(int(info["index"]), 16000, 1, [0], info["name"])
    a = _probe(None, 16000, 1)
    if a is not None and float(a.std()) > 3:
        return MicChoice(None, 16000, 1, [0], "default")
    log.warning("default microphone delivers silence (std=%.1f) — looking for a raw mic array",
                float(a.std()) if a is not None else -1)
    best: tuple[float, MicChoice] | None = None
    for i, info in enumerate(sd.query_devices()):
        if info["max_input_channels"] < 1 or "stereo mix" in info["name"].lower():
            continue
        api = sd.query_hostapis(info["hostapi"])["name"]
        if "WDM-KS" not in api and "WASAPI" not in api:
            continue
        sr = int(info["default_samplerate"])
        ch = int(info["max_input_channels"])
        x = _probe(i, sr, ch)
        if x is None:
            continue
        live = [c for c in range(ch) if 3 < float(x[:, c].std()) < 8000]
        if not live:
            continue
        score = float(np.mean([x[:, c].std() for c in live]))
        choice = MicChoice(i, sr, ch, live[:2], f"{info['name']} ({api})")
        if best is None or score > best[0]:
            best = (score, choice)
    if best:
        log.warning("using raw microphone %s channels %s @ %d Hz", best[1].label, best[1].use_channels, best[1].samplerate)
        return best[1]
    log.error("no working microphone found")
    return MicChoice(None, 16000, 1, [0], "default (silent)")


def to_16k_mono(block: np.ndarray, choice: MicChoice) -> np.ndarray:
    x = block[:, choice.use_channels].astype(np.float32).mean(axis=1)
    if choice.samplerate != 16000:
        n = int(round(len(x) * 16000 / choice.samplerate))
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return np.clip(x, -32768, 32767).astype(np.int16)
