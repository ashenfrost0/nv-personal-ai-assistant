"""Record your own "hey envy" samples for wake-word training (see docs/WAKEWORD.md).

    .venv\\Scripts\\python.exe scripts\\record_wake.py --count 30
Saves 16 kHz mono WAVs to data/wake_samples/. Press Enter, then say "hey envy" within 2 seconds.
"""
import argparse
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

OUT = Path(__file__).resolve().parents[1] / "data" / "wake_samples"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=30)
    ap.add_argument("--seconds", type=float, default=2.0)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    start = len(list(OUT.glob("*.wav")))
    for i in range(a.count):
        input(f"[{i + 1}/{a.count}] Enter, then say 'hey envy'… ")
        audio = sd.rec(int(a.seconds * 16000), samplerate=16000, channels=1, dtype="int16")
        sd.wait()
        peak = int(np.abs(audio).max())
        path = OUT / f"hey_envy_{start + i:03d}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(audio.tobytes())
        print(f"   saved {path.name} (peak {peak}{' — too quiet, move closer' if peak < 2000 else ''})")
    print(f"Done. Upload {OUT} to the notebook's positive_train folder.")


if __name__ == "__main__":
    main()
