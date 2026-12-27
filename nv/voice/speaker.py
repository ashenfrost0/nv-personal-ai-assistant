"""Speaker verification — N-V only obeys the owner's voice (local, sherpa-onnx CAM++ speaker embeddings).

Enrollment stores several embeddings (laptop mic and phone mic sound different, so we keep each sample instead of a
single average). Verification = best cosine similarity against the stored samples.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import numpy as np

from ..config import DATA_DIR, MODELS_DIR

log = logging.getLogger("nv.speaker")
PROFILE = DATA_DIR / "voice_profile.npz"

ENROLL_PHRASES = [
    "Hey Envy, what's the weather like today?",
    "Open Chrome and search for STM32 motor control.",
    "Envy, play some music on Spotify.",
    "Remind me to call my friend in the evening.",
    "What's the status of my laptop and phone?",
]


class SpeakerID:
    def __init__(self, model: Path | None = None, threshold: float = 0.45):
        import sherpa_onnx

        model = model or MODELS_DIR / "speaker" / "campplus_en.onnx"
        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=2, provider="cpu")
        self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self.threshold = threshold
        self._lock = threading.Lock()
        self.samples = np.zeros((0, self.extractor.dim), np.float32)
        if PROFILE.exists():
            try:
                self.samples = np.load(PROFILE)["samples"].astype(np.float32)
            except Exception as e:  # noqa: BLE001
                log.warning("voice profile unreadable: %s", e)
        log.info("speaker ID ready (%d enrolled samples, threshold %.2f)", len(self.samples), threshold)

    @property
    def enrolled(self) -> bool:
        return len(self.samples) >= 3

    def embed(self, audio_f32: np.ndarray) -> np.ndarray:
        with self._lock:
            s = self.extractor.create_stream()
            s.accept_waveform(sample_rate=16000, waveform=audio_f32.astype(np.float32))
            s.input_finished()
            v = np.asarray(self.extractor.compute(s), np.float32)
        return v / (np.linalg.norm(v) + 1e-9)

    def score(self, audio_f32: np.ndarray) -> float:
        if not self.enrolled or len(audio_f32) < 16000 * 0.8:
            return 1.0       # not enrolled, or too short to judge → don't block
        v = self.embed(audio_f32)
        return float(np.max(self.samples @ v))

    def verify(self, audio_f32: np.ndarray) -> tuple[bool, float]:
        t = time.perf_counter()
        s = self.score(audio_f32)
        ok = s >= self.threshold
        log.info("speaker check %.2f (%s, %.0fms)", s, "owner" if ok else "NOT owner", (time.perf_counter() - t) * 1000)
        return ok, s

    def add_sample(self, audio_f32: np.ndarray) -> int:
        v = self.embed(audio_f32)
        self.samples = np.vstack([self.samples, v[None, :]])[-40:]
        np.savez(PROFILE, samples=self.samples)
        return len(self.samples)

    def reset(self) -> None:
        self.samples = np.zeros((0, self.extractor.dim), np.float32)
        PROFILE.unlink(missing_ok=True)
