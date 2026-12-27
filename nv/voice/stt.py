"""Speech-to-text: faster-whisper (GPU if available, else int8 CPU) with Vosk fallback.

Accuracy features
  - vocabulary prompt: wake word + command words + the user's installed app names (biases Whisper toward them)
  - confidence: mean segment log-prob is returned so the pipeline can ask "say that again?" instead of guessing
  - hallucination filter for silence/noise
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("nv.stt")

_HALLUCINATIONS = re.compile(
    r"^\W*(thank you( for watching)?|thanks for watching|you|bye|okay|so|uh|um|hmm|\.|\[.*\]|\(.*\)|subtitles by.*)\W*$",
    re.I,
)

BASE_PROMPT = ("Envy, Hey Envy. Open Chrome. Close Spotify. Play Blinding Lights on Spotify. Call Mom. "
               "What's the status? Set volume to 40. Take a screenshot. Search the web for STM32.")


@dataclass
class Transcript:
    text: str
    confidence: float = 0.0     # mean avg_logprob (0 = certain, < -1 = shaky)
    ms: float = 0.0


def _add_cuda_dll_dirs() -> None:
    """pip's nvidia-cublas/cudnn wheels ship DLLs that ctranslate2 needs on PATH (Windows)."""
    try:
        import nvidia  # type: ignore
        for base in nvidia.__path__:
            for sub in ("cublas", "cudnn", "cuda_runtime", "cuda_nvrtc"):
                d = os.path.join(base, sub, "bin")
                if os.path.isdir(d):
                    os.add_dll_directory(d)
                    os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    except Exception:  # noqa: BLE001
        pass


class STT:
    engine = "base"
    device = "cpu"

    def transcribe(self, audio_f32: np.ndarray) -> str:
        return self.transcribe_ex(audio_f32).text

    def transcribe_ex(self, audio_f32: np.ndarray, beam_size: int | None = None) -> Transcript:
        raise NotImplementedError

    def set_vocabulary(self, words: list[str]) -> None:
        pass


class WhisperSTT(STT):
    engine = "faster-whisper"

    def __init__(self, model: str = "base.en", device: str = "auto", compute_type: str = "auto",
                 threads: int = 6, prompt: str = BASE_PROMPT, beam_size: int = 1):
        from faster_whisper import WhisperModel

        t = time.perf_counter()
        self.prompt = prompt
        self.beam_size = beam_size
        self.model = None
        if device in ("auto", "cuda"):
            _add_cuda_dll_dirs()
            try:
                self.model = WhisperModel(model, device="cuda",
                                          compute_type="int8_float16" if compute_type == "auto" else compute_type)
                self.device = "cuda"
                self.transcribe_ex(np.zeros(16000, np.float32))  # proves the CUDA libs actually load
            except Exception as e:  # noqa: BLE001
                log.warning("whisper on GPU unavailable (%s) — using CPU", str(e)[:160])
                self.model = None
        if self.model is None:
            cpu_model = model if device != "auto" else os.environ.get("NV_WHISPER_CPU_MODEL", "base.en")
            self.model = WhisperModel(cpu_model, device="cpu",
                                      compute_type="int8" if compute_type in ("auto", "int8_float16") else compute_type,
                                      cpu_threads=threads)
            self.device = "cpu"
            model = cpu_model
        self.name = model
        self.transcribe_ex(np.zeros(16000, np.float32))  # warm up
        log.info("whisper %s on %s loaded in %.1fs", model, self.device, time.perf_counter() - t)

    def set_vocabulary(self, words: list[str]) -> None:
        extra = ", ".join(dict.fromkeys(w for w in words if w and len(w) < 30))[:700]
        self.prompt = BASE_PROMPT + (" Names and apps: " + extra + "." if extra else "")

    _lock = threading.Lock()

    def transcribe_ex(self, audio_f32: np.ndarray, beam_size: int | None = None) -> Transcript:
        if len(audio_f32) < 16000 * 0.3:
            return Transcript("")
        with self._lock:
            return self._transcribe(audio_f32[: 16000 * 20], beam_size or self.beam_size)

    def _transcribe(self, audio_f32: np.ndarray, beam_size: int) -> Transcript:
        t = time.perf_counter()
        segs, _ = self.model.transcribe(audio_f32, language="en", beam_size=beam_size, max_new_tokens=96,
                                        condition_on_previous_text=False, without_timestamps=True,
                                        initial_prompt=self.prompt, no_speech_threshold=0.6, log_prob_threshold=-1.0,
                                        vad_filter=False,
                                        # idle / wake-word checks (beam 1): one greedy pass — the temperature fallback
                                        # re-decodes noisy audio up to 5x (3 s+) just to produce a hallucination
                                        temperature=0.0 if beam_size == 1 else [0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
        segs = [s for s in segs if s.no_speech_prob < 0.7]
        text = " ".join(s.text for s in segs).strip()
        conf = float(np.mean([s.avg_logprob for s in segs])) if segs else -9.0
        words = text.lower().split()
        if _HALLUCINATIONS.match(text) or re.search(r"(\w)\1{7,}", text) or (len(words) > 6 and len(set(words)) <= 2):
            text = ""   # fan / hiss noise decoded as "SSSS…" or "A.S, A.S, A.S…"
        return Transcript(text, conf, (time.perf_counter() - t) * 1000)


class VoskSTT(STT):
    engine = "vosk"

    def __init__(self, model_path: str):
        from vosk import KaldiRecognizer, Model, SetLogLevel

        SetLogLevel(-1)
        self.model = Model(model_path)
        self._rec_cls = KaldiRecognizer

    def transcribe_ex(self, audio_f32: np.ndarray, beam_size: int | None = None) -> Transcript:
        rec = self._rec_cls(self.model, 16000)
        rec.AcceptWaveform((np.clip(audio_f32, -1, 1) * 32767).astype(np.int16).tobytes())
        return Transcript(json.loads(rec.FinalResult()).get("text", ""), -0.5)


def create_stt(cfg: dict) -> STT:
    from ..config import resolve_path

    if cfg.get("stt_engine", "faster-whisper") == "faster-whisper":
        try:
            return WhisperSTT(cfg.get("whisper_model", "small.en"), cfg.get("whisper_device", "auto"),
                              cfg.get("whisper_compute_type", "auto"), cfg.get("whisper_threads", 6),
                              beam_size=cfg.get("whisper_beam_size", 1))
        except Exception as e:  # noqa: BLE001
            log.error("faster-whisper failed (%s) — falling back to Vosk", e)
    path = resolve_path(cfg.get("vosk_model_path", "models/vosk-model-small-en-us-0.15"))
    if not path.exists():
        raise RuntimeError(f"No STT available: Vosk model missing at {path}.")
    return VoskSTT(str(path))
