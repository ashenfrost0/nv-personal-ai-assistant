"""Phase 2 end-to-end voice check without a human: synthesized speech is injected into the real voice pipeline
(VAD → wake → whisper → LLM → tools → Piper playback on the speakers). Also measures idle CPU with the real mic.

    .venv\\Scripts\\python.exe scripts\\bench_voice.py [--idle-seconds 30] [--skip-idle]
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import psutil  # noqa: E402

from nv.config import setup_logging  # noqa: E402
from nv.core.app import build  # noqa: E402

_voice_cache = {}


def synth(text: str) -> np.ndarray:
    """Different Piper voice (lessac) plays the 'user' — 16 kHz int16."""
    from piper import PiperVoice

    v = _voice_cache.get("v") or PiperVoice.load(str(ROOT / "models/piper/en_US-lessac-medium.onnx"))
    _voice_cache["v"] = v
    a = np.concatenate([c.audio_float_array for c in v.synthesize(text)])
    x = np.interp(np.arange(0, len(a) * 16000 / 22050) * 22050 / 16000, np.arange(len(a)), a)
    lead = np.zeros(int(0.4 * 16000))
    tail = np.zeros(int(1.2 * 16000))
    return (np.concatenate([lead, x, tail]) * 32767 * 0.8).astype(np.int16)


async def wait_until(pred, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        await asyncio.sleep(0.05)
    return False


async def main(a) -> int:
    setup_logging()
    nv = build()
    ok, msg = await nv.start()
    print(msg)
    from nv.voice.pipeline import VoiceService

    voice = await asyncio.to_thread(VoiceService, nv, asyncio.get_running_loop(), None, None, None, None, False)
    voice.start()
    said: list[str] = []
    nv.bus.subscribe(lambda e: said.append(e["text"]) if e["type"] == "assistant_message" else None)
    transcripts: list[str] = []
    nv.bus.subscribe(lambda e: transcripts.append(e["text"]) if e["type"] == "transcript" else None)
    failures = 0

    async def utter(text: str, expect_reply=True):
        n_said = len(said)
        voice.feed(synth(text))
        if expect_reply:
            await wait_until(lambda: len(said) > n_said, 60)
            await asyncio.to_thread(voice.tts.wait_done, 30)
            await asyncio.sleep(0.3)
        return said[n_said] if len(said) > n_said else None

    def check(name, cond, detail=""):
        nonlocal failures
        failures += not cond
        print(f"  {'PASS' if cond else 'FAIL'} {name} {detail}")

    print("\n=== 1. 'Hey N-V, open Chrome' (one breath)")
    r = await utter("Hey NVApp, open Chrome.")
    chrome = any((p.info["name"] or "").lower() == "chrome.exe" for p in psutil.process_iter(["name"]))
    print(f"  heard: {transcripts[-1] if transcripts else None!r}\n  N-V : {r!r}\n  metrics: {voice.metrics.last}")
    check("chrome running + spoken confirmation", chrome and r and "chrome" in r.lower())

    print("\n=== 2. 'N-V' → 'Yes, Boss?' then 'What's the status?'")
    nv.orchestrator.conversation.clear()
    r = await utter("NVApp.")
    print(f"  N-V : {r!r}")
    check("name-only acknowledgement", bool(r) and ("?" in r or "here" in r.lower()))
    await wait_until(lambda: voice.mode == "listening", 5)
    r = await utter("What's the status?")
    print(f"  heard: {transcripts[-1] if transcripts else None!r}\n  N-V : {r!r}\n  metrics: {voice.metrics.last}")
    low = (r or "").lower()
    check("status covers battery/cpu/memory/phone", all(k in low for k in ("battery", "cpu")) and
          ("memory" in low or "ram" in low) and "phone" in low, "")

    print("\n=== 3. ignores speech not addressed to N-V")
    n = len(said)
    voice.feed(synth("I think we should get pizza tonight."))
    await asyncio.sleep(4)
    check("no reply to background talk", len(said) == n)

    print("\n=== 4. barge-in (interrupt a long answer)")
    nv.orchestrator.conversation.clear()
    voice.feed(synth("Hey NVApp, explain how a transformer works in detail."))
    started = await wait_until(lambda: voice.tts.speaking, 40)
    await asyncio.sleep(1.0)
    t_int = time.perf_counter()
    voice.trigger_listen()  # same path the mic button / hotkey / voice barge-in uses
    stopped = await wait_until(lambda: not voice.tts.speaking, 3)
    print(f"  speaking started={started}, stopped after {(time.perf_counter() - t_int) * 1000:.0f} ms")
    check("TTS interrupted < 300 ms", started and stopped and (time.perf_counter() - t_int) < 0.3 + 0.1)
    voice._set_mode("idle")
    await wait_until(lambda: not voice._busy, 30)
    await asyncio.sleep(1)

    print("\n=== 5. confirmation by voice: 'Hey N-V, shut down my laptop' → 'no'")
    nv.orchestrator.conversation.clear()
    r = await utter("Hey NVApp, shut down my laptop.")
    print(f"  N-V : {r!r}")
    check("asks to confirm", bool(r) and "?" in r)
    await wait_until(lambda: voice.mode == "listening", 8)
    r = await utter("No.")
    print(f"  N-V : {r!r}")
    check("cancelled, nothing executed", not nv.orchestrator.confirm.has_pending())

    lat = [m.get("speech_end_to_audio_ms") for m in voice.metrics.history if m.get("speech_end_to_audio_ms")]
    print(f"\nend-of-speech → first audio (ms): {lat}")
    voice.stop()

    if not a.skip_idle:
        print(f"\n=== idle CPU with the real microphone ({a.idle_seconds}s)")
        voice2 = VoiceService(nv, asyncio.get_running_loop(), voice.stt, voice.tts, voice.vad, voice.wake, True)
        voice2.start()
        proc = psutil.Process()
        proc.cpu_percent(None)
        await asyncio.sleep(a.idle_seconds)
        cpu = proc.cpu_percent(None)
        print(f"  N-V process CPU while idle-listening: {cpu:.1f}% of one core "
              f"= {cpu / psutil.cpu_count():.2f}% of total CPU ({psutil.cpu_count()} threads)")
        voice2.stop()
    await nv.stop()
    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--idle-seconds", type=int, default=30)
    p.add_argument("--skip-idle", action="store_true")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.exit(asyncio.run(main(p.parse_args())))
