"""Voice loop.

mic (16 kHz, 80 ms frames) → Silero VAD (+ openWakeWord) → segment capture → faster-whisper
→ wake check ("Hey N-V, …") → orchestrator (streaming) → sentence-by-sentence Piper TTS.

Modes
  idle       : low CPU. openWakeWord on every frame; VAD gates speech segments for transcript wake.
  capture    : recording a segment that may or may not be addressed to N-V (needs the wake word in the transcript).
  listening  : N-V is explicitly listening (after wake word / mic button / hotkey / follow-up) — no wake word needed.
  busy       : thinking or speaking. Speech here = barge-in (stops TTS, starts listening).
"""
from __future__ import annotations

import asyncio
import collections
import logging
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from ..core.speech import SentenceStreamer
from .wake import addressed_to_assistant, strip_wake

log = logging.getLogger("nv.voice")
_CONFUSED = re.compile(r"\b(don'?t understand|didn'?t (catch|get) that|could you clarify|not sure what you mean)\b", re.I)

FRAME = 1280          # 80 ms


def needs_wake_only(text: str) -> bool:
    """'Envy' / 'Hey Envy' alone — never worth a repeat prompt."""
    woke, rest = strip_wake(text)
    return woke and not rest
FRAME_S = FRAME / 16000


@dataclass
class VoiceMetrics:
    last: dict = field(default_factory=dict)
    history: list = field(default_factory=lambda: collections.deque(maxlen=50))  # type: ignore[assignment]


class VoiceService:
    def __init__(self, nv, loop: asyncio.AbstractEventLoop, stt=None, tts=None, vad=None, wake=None,
                 use_mic: bool = True):
        self.nv = nv
        self.loop = loop
        self.bus = nv.bus
        cfg = nv.settings.section("voice")
        wcfg = nv.settings.section("wakeword")
        self.cfg, self.wcfg = cfg, wcfg
        self.silence_frames = max(3, int(cfg.get("silence_ms", 700) / 1000 / FRAME_S))
        self.max_frames = int(cfg.get("max_utterance_s", 15) / FRAME_S)
        self.capture_max_frames = int(cfg.get("max_wake_segment_s", 8) / FRAME_S)
        self.listen_timeout_frames = int(cfg.get("listen_timeout_s", 6) / FRAME_S)
        self.vad_threshold = cfg.get("vad_threshold", 0.5)
        self.barge_in = cfg.get("barge_in", True)
        self.transcript_wake = wcfg.get("transcript_wake", True)
        self.always_listen = cfg.get("always_listen", True)       # no wake word needed for clear requests
        self.followup_s = cfg.get("followup_s", 8)                # conversation window after each reply
        self.use_mic = use_mic

        from ..config import resolve_path
        if stt is None:
            from .stt import create_stt
            stt = create_stt(cfg)
        if vad is None:
            from .vad import SileroVAD
            vad = SileroVAD(self.vad_threshold)
        if wake is None and wcfg.get("enabled", True):
            try:
                from .wake import WakeWordDetector
                wake = WakeWordDetector(wcfg.get("models", ["hey_jarvis"]),
                                        str(resolve_path(wcfg.get("custom_model_path", ""))),
                                        wcfg.get("threshold", 0.5))
            except Exception as e:  # noqa: BLE001
                log.error("openWakeWord unavailable (%s) — transcript wake only", e)
        if tts is None:
            from ..tts.piper_tts import PiperTTS
            t = nv.settings.section("tts")
            tts = PiperTTS(str(resolve_path(t["voice_model"])), t.get("length_scale", 0.95),
                           t.get("sentence_silence", 0.12), t.get("volume", 1.0))
        self.stt, self.tts, self.vad, self.wake = stt, tts, vad, wake
        self._app_vocab: list[str] = []
        try:
            idx = nv.services.get("app_index")
            if idx is not None:
                idx.ensure()
                self._app_vocab = [e.name for e in idx.entries if len(e.name.split()) <= 3
                                   and not e.name.lower().startswith(("microsoft ", "windows "))][:45]
        except Exception as e:  # noqa: BLE001
            log.debug("vocabulary failed: %s", e)
        self.refresh_vocabulary([])
        self.min_confidence = cfg.get("min_confidence", -0.85)
        self.tts.on_state = self._on_tts_state
        self.tts.on_level = lambda lv: self.bus.publish("audio_level", level=round(lv, 3), source="tts")

        self.frames: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=200)
        self.mode = "idle"
        self.muted = False
        self._busy = False
        self._turn_id = 0
        self._interrupted_turn = -1
        self._running = False
        self._stream = None
        self._hotkey = None
        self._thread: threading.Thread | None = None
        self.metrics = VoiceMetrics()
        self.on_transcript: Callable[[str], None] | None = None
        self._followup: str | None = None   # None = explicit listen, "open"/"question" = automatic follow-up window
        self._explicit = False
        self._t_speech_end = 0.0
        self._first_audio_pending = False

    # ------------------------------------------------------------------ lifecycle
    def mic_problem(self) -> str | None:
        """Detect a muted/silent Windows microphone (the #1 reason wake words 'don't work')."""
        try:
            from ..computer.com import mic_state

            st = mic_state()
            if st is None:
                return "I can't find a microphone."
            if st["muted"]:
                return "Your microphone is muted in Windows, so I can't hear you."
            if st["level"] < 5:
                return "Your microphone level is at zero, so I can't hear you."
        except Exception as e:  # noqa: BLE001
            log.warning("mic check failed: %s", e)
        return None

    def start(self) -> None:
        self._running = True
        if self.use_mic:
            problem = self.mic_problem()
            if problem:
                log.warning(problem)
                self.bus.publish("warning", text=problem, kind="mic")
                self.speak(problem + f" Unmute it and say Hey Envy, {self.nish.orchestrator.title}.")
        self._thread = threading.Thread(target=self._loop, name="voice", daemon=True)
        self._thread.start()
        if self.use_mic:
            self._open_mic()
            self._start_hotkey()
        self._publish_state("idle")
        log.info("voice ready (wake=%s, transcript_wake=%s, stt=%s)",
                 getattr(self.wake, "names", None), self.transcript_wake, self.stt.engine)

    def stop(self) -> None:
        self._running = False
        self.frames.put(None)
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
        if self._hotkey is not None:
            self._hotkey.stop()
        self.tts.stop()

    def _open_mic(self) -> None:
        import sounddevice as sd

        from .micselect import choose_mic, to_16k_mono

        choice = choose_mic(self.cfg.get("input_device"))
        self.mic_label = choice.label
        self.bus.publish("mic", label=choice.label)
        residual = np.zeros(0, np.int16)

        def cb(indata, frames, t, status):
            nonlocal residual
            if self.muted:
                return
            if choice.device is None and choice.samplerate == 16000:
                x = indata[:, 0].copy()
            else:
                x = to_16k_mono(indata, choice)
            residual = np.concatenate([residual, x])
            while len(residual) >= FRAME:
                try:
                    self.frames.put_nowait(residual[:FRAME])
                except queue.Full:
                    pass
                residual = residual[FRAME:]

        self._stream = sd.InputStream(samplerate=choice.samplerate, channels=choice.channels, dtype="int16",
                                      blocksize=int(FRAME * choice.samplerate / 16000), device=choice.device,
                                      callback=cb)
        self._stream.start()
        log.info("microphone: %s", choice.label)

    def _start_hotkey(self) -> None:
        combo = self.cfg.get("push_to_talk_hotkey", "ctrl+alt+n")
        try:
            from pynput import keyboard

            fmt = "+".join(f"<{p}>" if len(p) > 1 else p for p in combo.lower().split("+"))
            snip = self.cfg.get("screen_select_hotkey", "ctrl+alt+s")
            snip_fmt = "+".join(f"<{p}>" if len(p) > 1 else p for p in snip.lower().split("+"))
            self._hotkey = keyboard.GlobalHotKeys({fmt: self.trigger_listen, snip_fmt: self._circle_and_ask})
            self._hotkey.start()
            log.info("push-to-talk hotkey %s", combo)
        except Exception as e:  # noqa: BLE001
            log.error("hotkey failed: %s", e)

    # ------------------------------------------------------------------ external triggers
    def trigger_listen(self) -> None:
        """Mic button / hotkey: interrupt whatever she's saying and listen for a command."""
        self._followup = None  # explicit listen → accept anything
        self._explicit = True  # a physical button press — no voice-ID check needed
        self._interrupted_turn = self._turn_id
        self.tts.stop()
        if self._busy:
            self.nv.orchestrator.cancel_event.set()
        self._set_mode("listening")
        self._earcon()

    def _circle_and_ask(self) -> None:
        """Ctrl+Alt+S: dim the screen, user drags around something, then N-V listens for the question about it."""
        def run():
            from ..vision import screen
            box = screen.select_area()
            if box is None:
                return
            vs = self.nv.services.get("vision_state")
            if vs is not None:
                vs.update(selection=box, sel_time=time.time())   # "what's this?" now refers to this area
            self.tts.say("Got it. What do you want to know?")
            self.tts.end_utterance()
            self.tts.wait_done(10)
            self._followup = None
            self._explicit = True
            self._set_mode("listening")
        threading.Thread(target=run, daemon=True).start()

    def feed(self, audio_int16: np.ndarray) -> None:
        """Inject audio (tests / remote mic). Splits into 80 ms frames."""
        for i in range(0, len(audio_int16) - FRAME + 1, FRAME):
            self.frames.put(audio_int16[i:i + FRAME])

    def speak(self, text: str) -> None:
        """Say something unprompted (proactive notifications)."""
        st = SentenceStreamer()
        for s in st.feed(text) + st.flush():
            self.tts.say(s)
        self.tts.end_utterance()

    # ------------------------------------------------------------------ state helpers
    def _publish_state(self, state: str) -> None:
        self.bus.publish("state", state=state, device="laptop", source="voice")

    def _set_mode(self, mode: str) -> None:
        self.mode = mode
        self._segment: list[np.ndarray] = []
        self._silence = 0
        self._heard = False
        self._wait = 0
        self.vad.reset()
        if mode == "listening":
            self._publish_state("listening")
        elif mode == "idle" and not self._busy:
            self._publish_state("idle")

    def _on_tts_state(self, speaking: bool) -> None:
        if speaking and self._first_audio_pending:
            self._first_audio_pending = False
            lat = (time.perf_counter() - self._t_speech_end) * 1000
            self.metrics.last["speech_end_to_audio_ms"] = round(lat)
            log.info("latency: end of user speech → N-V audio = %.0f ms %s", lat, self.metrics.last)
            self.metrics.history.append(dict(self.metrics.last))
            self.bus.publish("voice_metrics", **self.metrics.last)
        self._publish_state("speaking" if speaking else ("thinking" if self._busy else "idle"))

    def _earcon(self) -> None:
        def play():
            try:
                import sounddevice as sd
                t = np.linspace(0, 0.09, int(22050 * 0.09), False)
                tone = (np.sin(2 * np.pi * 880 * t) * np.hanning(len(t)) * 0.18).astype(np.float32)
                sd.play(tone, 22050)
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=play, daemon=True).start()

    # ------------------------------------------------------------------ main loop (thread)
    def _loop(self) -> None:
        preroll: collections.deque[np.ndarray] = collections.deque(maxlen=6)  # ~0.5 s before speech onset
        self._set_mode("idle")
        level_tick = 0
        barge_frames = 0
        while self._running:
            frame = self.frames.get()
            if frame is None:
                break
            level_tick += 1
            rms = float(np.sqrt(np.mean((frame.astype(np.float32) / 32768) ** 2)))
            self._win_peak = max(getattr(self, "_win_peak", 0.0), rms)
            if level_tick % 2 == 0:
                self.bus.publish("audio_level", level=round(min(1.0, rms * 8), 3), source="mic")
            if level_tick % 125 == 0:  # every 10 s: mic health in the log
                log.info("mic: peak rms last 10s = %.4f (speech is usually > 0.01)", self._win_peak)
                self._win_peak = 0.0

            woke = self.wake.process(frame) if self.wake is not None else None
            p = self.vad.prob(frame)
            speech = p >= self.vad_threshold

            # ---- N-V is speaking/thinking: only barge-in matters (never capture her own voice)
            if self.tts.speaking:
                if woke:
                    log.info("barge-in via wake word")
                    self._barge_in(preroll, include_preroll=False)
                elif self.barge_in and self.tts.speaking and self.mode != "listening" and p >= max(0.85, self.vad_threshold):
                    barge_frames += 1
                    if barge_frames >= 4:  # ~320 ms of confident speech
                        log.info("barge-in via voice")
                        self._barge_in(preroll, include_preroll=True)
                        barge_frames = 0
                else:
                    barge_frames = 0
                preroll.append(frame)
                continue

            if woke and self.mode != "listening":
                log.info("wake word: %s", woke)
                self._set_mode("listening")
                self._followup = None
                self._wake_ack_pending = True
                self._earcon()
                preroll.clear()
                continue

            if self.mode == "skip":          # wait for the background talk to pause before listening again
                self._silence = 0 if speech else self._silence + 1
                if self._silence >= self.silence_frames:
                    self.mode = "idle"
                preroll.append(frame)
                continue

            if self.mode == "skip":          # wait for background talk to pause before listening again
                self._silence = 0 if speech else self._silence + 1
                if self._silence >= self.silence_frames:
                    self.mode = "idle"
                preroll.append(frame)
                continue

            if self.mode == "idle":
                if speech and self.transcript_wake:
                    self.mode = "capture"
                    self._segment = list(preroll) + [frame]
                    self._silence = 0
                preroll.append(frame)
                continue

            if self.mode == "capture":
                self._segment.append(frame)
                self._silence = 0 if speech else self._silence + 1
                if len(self._segment) >= self.capture_max_frames:
                    # 8 s of non-stop talk without pausing is TV / a conversation, not "Hey Envy, …" — skip it
                    # (transcribing these took 15-20 s and blocked real commands)
                    log.info("long background speech skipped (%.0fs)", len(self._segment) * FRAME_S)
                    self._segment = []
                    self.mode = "skip"
                    continue
                if self._silence >= self.silence_frames:
                    seg, self._segment = self._segment, []
                    self.mode = "idle"
                    self._process_segment(seg, needs_wake=True)
                continue

            if self.mode == "listening":
                if not self._heard:
                    if speech:
                        self._heard = True
                        self._segment = list(preroll)[-3:] + [frame]
                    else:
                        self._wait += 1
                        preroll.append(frame)
                        if getattr(self, "_wake_ack_pending", False) and self._wait == int(1.2 / FRAME_S):
                            # wake word alone, then a pause → acknowledge and keep listening
                            self._wake_ack_pending = False
                            self._wait = 0
                            asyncio.run_coroutine_threadsafe(self.handle_command("N-V"), self.loop)
                        elif self._wait >= self.listen_timeout_frames:
                            self._wake_ack_pending = False
                            self._set_mode("idle")
                    continue
                self._segment.append(frame)
                self._silence = 0 if speech else self._silence + 1
                if self._silence >= self.silence_frames or len(self._segment) >= self.max_frames:
                    seg = self._segment
                    self._wake_ack_pending = False
                    self._set_mode("idle")
                    self._process_segment(seg, needs_wake=False)

    def _accept_followup(self, text: str) -> bool:
        """In the follow-up window (no wake word) accept: requests/questions, yes/no to a pending confirmation, or a
        short answer right after she asked a question. Background chatter ("Shh.", TV lines) is ignored."""
        from ..tools.confirm import classify_reply

        if self._followup == "question":
            return True   # she just asked something ("What's up?", "Which one?") — whatever comes next is the answer
        if self.nv.orchestrator.confirm.has_pending():
            return classify_reply(text) is not None or addressed_to_assistant(text)
        return addressed_to_assistant(text)

    async def _dictate(self, text: str, dic) -> None:
        from ..computer import inputs
        res = await dic.handle(text, inputs.type_text, inputs.press_key)
        if res == "stop":
            self.tts.say("Dictation off.")
            self.tts.end_utterance()
            self._set_mode("idle")
            return
        self._followup = None
        self._set_mode("listening")
        self.listen_timeout_frames = int(60 / FRAME_S)   # stay open while the user is dictating

    def _enroll_sample(self, audio: np.ndarray, enr: dict, spk) -> None:
        if len(audio) < 16000 * 1.0:
            self.tts.say("That was a bit short. Say the whole line again.")
            self.tts.end_utterance()
            self._set_mode("listening")
            return
        n = spk.add_sample(audio)
        enr["remaining"].pop(0)
        if enr["remaining"]:
            self.tts.say(f"Got it. Next: {enr['remaining'][0]}")
            self.tts.end_utterance()
            self._followup = None
            asyncio.run_coroutine_threadsafe(self._listen_after_speech(), self.loop)
        else:
            enr["active"] = False
            self.tts.say(f"Perfect, I know your voice now. I'll only take commands from you, {self.nv.orchestrator.title}.")
            self.tts.end_utterance()
            log.info("voice enrollment done (%d samples)", n)

    async def _listen_after_speech(self) -> None:
        await asyncio.to_thread(self.tts.wait_done, 20)
        self._set_mode("listening")
        self.listen_timeout_frames = int(10 / FRAME_S)

    def refresh_vocabulary(self, contact_names: list[str]) -> None:
        """Whisper prompt = command phrases + installed apps + the user's contact names (accent help)."""
        self.stt.set_vocabulary(list(contact_names)[:45] + self._app_vocab)

    def _barge_in(self, preroll, include_preroll: bool) -> None:
        self._interrupted_turn = self._turn_id
        self.tts.stop()
        if self._busy:  # only cancel the voice turn she is answering, never unrelated requests (dashboard/phone)
            self.nv.orchestrator.cancel_event.set()
        self._set_mode("listening")
        if include_preroll:
            self._heard = True
            self._segment = list(preroll)

    def _process_segment(self, frames: list[np.ndarray], needs_wake: bool) -> None:
        self._t_speech_end = time.perf_counter() - (self._silence * FRAME_S)
        audio = np.concatenate(frames).astype(np.float32) / 32768.0
        t = time.perf_counter()
        tr = self.stt.transcribe_ex(audio, beam_size=1 if needs_wake else None)
        text = tr.text
        stt_ms = (time.perf_counter() - t) * 1000
        log.info("STT %.0fms (%.1fs audio, conf %.2f, %s): %r", stt_ms, len(audio) / 16000, tr.confidence,
                 getattr(self.stt, "device", "?"), text)
        explicit, self._explicit = self._explicit, False
        dic = self.nv.services.get("dictation")
        if dic is not None and dic.active and not needs_wake:
            if text:
                spk = self.nv.services.get("speaker")
                if spk is not None and spk.enrolled and not spk.verify(audio)[0]:
                    self._set_mode("listening")
                    return
                self.bus.publish("transcript", text=text, origin="laptop")
                asyncio.run_coroutine_threadsafe(self._dictate(text, dic), self.loop)
            else:
                self._set_mode("listening")
            return
        enr = self.nv.services.get("enrollment")
        spk = self.nv.services.get("speaker")
        if enr and enr["active"] and enr["device"] == "laptop" and not needs_wake and spk is not None:
            self._enroll_sample(audio, enr, spk)
            return
        if not text:
            return
        self.bus.publish("transcript", text=text, origin="laptop", confidence=round(tr.confidence, 2), partial=True)
        if spk is not None and spk.enrolled and not explicit and self.nv.settings.get("voice.speaker_id", True):
            # only the owner's voice may trigger commands (others / TV are ignored), unless the mic button was used
            if strip_wake(text)[0] or not needs_wake or self.always_listen:
                ok, score = spk.verify(audio)
                if not ok:
                    log.info("not the owner's voice (%.2f) — ignoring %r", score, text)
                    self.bus.publish("voice_rejected", text=text, score=round(score, 2))
                    return
        asleep = self.nv.orchestrator.asleep
        if asleep and not strip_wake(text)[0] and not (self._followup is None and not needs_wake):
            log.info("offline mode — ignoring %r", text)
            return
        if needs_wake:
            woke, rest = strip_wake(text)
            if woke:
                text = rest or self.nv.settings.get("assistant.name", "N-V")
            elif self.always_listen and addressed_to_assistant(text) and not asleep:
                log.info("always-listen accepted: %r", text)
            else:
                return
        else:
            woke, rest = strip_wake(text)
            if woke and rest:
                text = rest
            elif not woke and self._followup and not self._accept_followup(text):
                log.info("follow-up ignored (not addressed to N-V): %r", text)
                return
        # unsure what was said AND it would trigger an action → ask instead of doing something random
        from ..ai.prompts import looks_like_command
        if tr.confidence < self.min_confidence and looks_like_command(text) and not needs_wake_only(text):
            log.info("low-confidence command (%.2f) — asking to repeat: %r", tr.confidence, text)
            self.tts.say(f"Sorry, did you say: {text}? Say it again.")
            self.tts.end_utterance()
            self._followup = None
            self._set_mode("listening")
            return
        self.metrics.last = {"stt_ms": round(stt_ms), "audio_s": round(len(audio) / 16000, 2),
                             "stt_conf": round(tr.confidence, 2)}
        dd = self.nv.services.get("voice_dedupe")
        if dd is not None and dd.is_echo(text):
            log.info("echo of N-V's own voice ignored: %r", text)
            return
        if dd is not None and not dd.claim(text, "laptop"):
            log.info("phone already handled %r — laptop stays quiet", text)
            return
        self.bus.publish("transcript", text=text, origin="laptop")
        if self.on_transcript:
            self.on_transcript(text)
        self._busy = True
        self._publish_state("thinking")
        asyncio.run_coroutine_threadsafe(self.handle_command(text), self.loop)

    # ------------------------------------------------------------------ command → orchestrator → TTS
    async def handle_command(self, text: str, origin: str = "laptop") -> str:
        self._busy = True
        self._turn_id += 1
        turn = self._turn_id
        streamer = SentenceStreamer()
        self._first_audio_pending = True
        if not self._t_speech_end:
            self._t_speech_end = time.perf_counter()
        reply = None
        t0 = time.perf_counter()
        first_sentence = None
        try:
            async for ev in self.nv.orchestrator.run_turn(text, origin):
                if self._interrupted_turn == turn:
                    continue
                if ev["type"] == "delta":
                    for s in streamer.feed(ev["text"]):
                        if first_sentence is None:
                            first_sentence = (time.perf_counter() - t0) * 1000
                        self.tts.say(s)
                elif ev["type"] == "final":
                    reply = ev["reply"]
            if self._interrupted_turn != turn:
                for s in streamer.flush():
                    if first_sentence is None:
                        first_sentence = (time.perf_counter() - t0) * 1000
                    self.tts.say(s)
                self.tts.end_utterance()
        finally:
            self._busy = False
        self.metrics.last["llm_first_sentence_ms"] = round(first_sentence or 0)
        if reply is not None:
            self.metrics.last["turn_timings"] = reply.timings
        dic = self.nv.services.get("dictation")
        if reply is not None and dic is not None and dic.active:
            await asyncio.to_thread(self.tts.wait_done, 30)
            self._followup = None
            self._set_mode("listening")
            self.listen_timeout_frames = int(60 / FRAME_S)
            return reply.text
        enr = self.nv.services.get("enrollment")
        if reply is not None and enr and enr["active"] and enr["device"] == "laptop":
            await asyncio.to_thread(self.tts.wait_done, 30)
            self._followup = None
            self._set_mode("listening")
            self.listen_timeout_frames = int(10 / FRAME_S)
            return reply.text
        # conversation window: after every reply keep listening for a follow-up without the wake word
        if reply is not None and self._interrupted_turn != turn and self.followup_s > 0 and not self.nv.orchestrator.asleep:
            await asyncio.to_thread(self.tts.wait_done, 30)
            confused = bool(_CONFUSED.search(reply.text)) and not reply.pending_confirmation
            if self.mode == "idle" and not confused:   # "I don't understand…?" after background talk → don't keep listening
                asked = reply.pending_confirmation or reply.text.rstrip().endswith("?")
                self.listen_timeout_frames = int((self.followup_s if not asked else max(self.followup_s, 8)) / FRAME_S)
                self._set_mode("listening")
                self._followup = "question" if asked else "open"
            elif self.mode == "idle":
                self._publish_state("idle")
        elif not self.tts.speaking and self.mode == "idle":
            self._publish_state("idle")
        return reply.text if reply else ""
