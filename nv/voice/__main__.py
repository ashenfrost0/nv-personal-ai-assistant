"""Headless voice mode:  python -m nv.voice   (say "Hey N-V, open Chrome" or press Ctrl+Alt+N)"""
from __future__ import annotations

import asyncio
import logging
import sys

from ..config import setup_logging
from ..core.app import build


async def main() -> int:
    setup_logging(console=True)
    logging.getLogger("nv.voice").setLevel(logging.INFO)
    nv = build()
    ok, msg = await nv.start()
    print(msg)
    if not ok:
        return 1
    from .pipeline import VoiceService

    voice = await asyncio.to_thread(VoiceService, nv, asyncio.get_running_loop())
    nv.services["voice"] = voice
    voice.start()
    nv.bus.subscribe(lambda e: print(f"[{e['type']}] {e.get('text') or e.get('state') or e.get('tool') or ''}")
                       if e["type"] in ("transcript", "assistant_message", "tool_call", "state") else None)
    print("N-V voice online — say 'Hey N-V …' (or 'Hey Jarvis' stand-in) or press Ctrl+Alt+N. Ctrl+C to quit.")
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    voice.stop()
    await nv.stop()
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        pass
