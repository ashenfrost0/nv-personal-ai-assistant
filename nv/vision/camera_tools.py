"""Camera tools for the LLM (laptop webcam). Local only."""
from __future__ import annotations

import asyncio

from ..config import Settings, resolve_path
from ..tools.base import Tool, ToolResult, obj
from . import camera


def build_tools(settings: Settings, services: dict) -> list[Tool]:
    photos = resolve_path(settings.get("tools.screenshot_dir", "~/Pictures/N-V"))

    async def camera_photo(countdown: int = 2) -> ToolResult:
        voice = services.get("voice")
        if voice is not None and countdown:
            voice.tts.say("Say cheese!")
            voice.tts.end_utterance()
            await asyncio.to_thread(voice.tts.wait_done, 5)
        await asyncio.sleep(max(0, countdown - 1) * 0.6)
        try:
            frame = await asyncio.to_thread(camera.grab)
        except RuntimeError as e:
            return ToolResult(False, str(e))
        p = await asyncio.to_thread(camera.save_photo, frame, photos)
        n = len(await asyncio.to_thread(camera.faces, frame))
        return ToolResult(True, f"photo saved to {p} ({n} face(s))", {"path": str(p)},
                          say="Got it. Photo saved." if n else "Photo saved.")

    async def camera_look(question: str = "") -> ToolResult:
        try:
            frame = await asyncio.to_thread(camera.grab)
        except RuntimeError as e:
            return ToolResult(False, str(e))
        objs, fcs, qrs = await asyncio.gather(asyncio.to_thread(camera.objects, frame),
                                              asyncio.to_thread(camera.faces, frame),
                                              asyncio.to_thread(camera.scan_qr, frame))
        text = await camera.read_text(frame)
        data = {"question": question, "people_in_view": len(fcs),
                "objects_best_guess": [f"{n} ({p:.0%})" for n, p in objs], "text_seen": text, "qr_codes": qrs}
        return ToolResult(True, "what the laptop camera sees (local). Objects are rough ImageNet guesses — say "
                          "'looks like' and prefer any readable text; answer in 1-2 sentences", data)

    async def camera_scan_qr() -> ToolResult:
        for _ in range(4):                      # a few tries while the user holds the code steady
            try:
                frame = await asyncio.to_thread(camera.grab, 4)
            except RuntimeError as e:
                return ToolResult(False, str(e))
            codes = await asyncio.to_thread(camera.scan_qr, frame)
            if codes:
                return ToolResult(True, "QR code(s) decoded — if it's a link, ask before opening it",
                                  {"codes": codes})
            await asyncio.sleep(0.4)
        return ToolResult(False, "I couldn't find a QR code. Hold it closer to the camera and try again.")

    async def presence_mode(on: bool, lock_when_away: bool = False) -> ToolResult:
        settings.set("camera.presence", on)
        settings.set("camera.lock_when_away", lock_when_away)
        p = services.get("presence")
        if p is not None:
            p.start() if on else p.stop()
        if not on:
            return ToolResult(True, "presence mode off", say="Presence mode off. Camera's idle.")
        return ToolResult(True, "presence mode on", say="Presence mode on. I'll greet you when you're back"
                          + (" and lock the laptop when you walk away." if lock_when_away else "."))

    return [
        Tool("camera_photo", "Take a photo/selfie with the LAPTOP webcam and save it.",
             obj({"countdown": {"type": "integer", "minimum": 0, "maximum": 10}}), camera_photo, category="camera",
             direct_reply=True),
        Tool("camera_look", "Look through the LAPTOP webcam: what am I holding / what's this / read this / how many "
             "people are here.", obj({"question": {"type": "string"}}), camera_look, category="camera"),
        Tool("camera_scan_qr", "Scan a QR code held up to the LAPTOP webcam.", obj({}), camera_scan_qr, category="camera"),
        Tool("presence_mode", "Turn camera presence mode on/off (greets the user when they return; optional auto-lock "
             "when they walk away).", obj({"on": {"type": "boolean"}, "lock_when_away": {"type": "boolean"}}, ["on"]),
             presence_mode, category="camera", direct_reply=True),
    ]
