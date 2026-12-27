"""Piper TTS with a sentence queue, low-latency playback and instant interruption (barge-in)."""
from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Callable

import numpy as np

log = logging.getLogger("nv.tts")


class PiperTTS:
    def __init__(self, model_path: str, length_scale: float = 0.95, sentence_silence: float = 0.12,
                 volume: float = 1.0, output_device=None):
        from piper import PiperVoice, SynthesisConfig

        t = time.perf_counter()
        self.voice = PiperVoice.load(model_path)
        self.sr = self.voice.config.sample_rate
        self.cfg = SynthesisConfig(length_scale=length_scale, volume=volume)
        self.silence = np.zeros(int(self.sr * sentence_silence), np.int16)
        self.output_device = output_device
        self._q: queue.Queue[str | None] = queue.Queue()
        self._stop = threading.Event()
        self._speaking = threading.Event()
        self._generation = 0
        self.on_state: Callable[[bool], None] | None = None
        self.on_level: Callable[[float], None] | None = None
        self.synthesize("Ready.")  # warm up (first synth is ~1 s slower)
        log.info("piper loaded in %.1fs (%d Hz)", time.perf_counter() - t, self.sr)
        self._thread = threading.Thread(target=self._worker, name="tts", daemon=True)
        self._thread.start()

    # ---------------------------------------------------------------- API
    def synthesize(self, text: str) -> np.ndarray:
        chunks = [c.audio_int16_array for c in self.voice.synthesize(text, self.cfg)]
        return np.concatenate(chunks) if chunks else np.zeros(0, np.int16)

    def say(self, sentence: str) -> None:
        """Queue a sentence. Returns immediately."""
        if sentence.strip():
            self._q.put(sentence.strip())

    def end_utterance(self) -> None:
        self._q.put(None)

    def stop(self) -> None:
        """Interrupt current speech and drop everything queued."""
        self._generation += 1
        self._stop.set()
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass
        self._set_speaking(False)

    @property
    def speaking(self) -> bool:
        return self._speaking.is_set() or not self._q.empty()

    def wait_done(self, timeout: float = 30) -> None:
        end = time.time() + timeout
        while self.speaking and time.time() < end:
            time.sleep(0.05)

    # ---------------------------------------------------------------- worker
    def _set_speaking(self, on: bool) -> None:
        if on == self._speaking.is_set():
            return
        (self._speaking.set if on else self._speaking.clear)()
        if self.on_state:
            try:
                self.on_state(on)
            except Exception:  # noqa: BLE001
                log.exception("on_state")

    def _open_out(self):
        import sounddevice as sd

        out = sd.OutputStream(samplerate=self.sr, channels=1, dtype="int16", device=self.output_device,
                              blocksize=1024, latency="low")
        out.start()
        return out

    def _worker(self) -> None:
        out = None  # kept open between sentences: avoids a ~100-200 ms device open per sentence
        last_used = 0.0
        while True:
            if out is not None and time.time() - last_used > 20:
                out.close()  # release the audio device when idle
                out = None
            try:
                item = self._q.get(timeout=5)
            except queue.Empty:
                continue
            if item is None:
                if self._q.empty():
                    self._set_speaking(False)
                continue
            gen = self._generation
            self._stop.clear()
            self._set_speaking(True)
            try:
                audio = self.synthesize(item)
            except Exception:  # noqa: BLE001
                log.exception("synthesis failed for %r", item)
                continue
            if gen != self._generation:
                continue
            audio = np.concatenate([audio, self.silence])
            try:
                if out is None:
                    out = self._open_out()
                step = 1024
                for i in range(0, len(audio), step):
                    if self._stop.is_set() or gen != self._generation:
                        break
                    block = audio[i:i + step]
                    out.write(block)
                    if self.on_level:
                        self.on_level(float(np.sqrt(np.mean((block.astype(np.float32) / 32768) ** 2))) * 4)
                last_used = time.time()
            except Exception:  # noqa: BLE001
                log.exception("playback failed")
                try:
                    out.close()
                except Exception:  # noqa: BLE001
                    pass
                out = None
            if self._q.empty() or self._stop.is_set():
                self._set_speaking(False)
