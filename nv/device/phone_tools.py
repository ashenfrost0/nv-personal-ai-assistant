"""Phone tools — validated + permission-checked on the Core, executed on the Android app."""
from __future__ import annotations

import asyncio

from ..tools.base import Risk, Tool, ToolResult, obj
from .registry import DeviceRegistry


def build_tools(reg: DeviceRegistry) -> list[Tool]:
    def remote(name: str):
        async def handler(**args) -> ToolResult:
            return await reg.send_command("phone", name, args)
        handler.__name__ = name
        return handler

    async def get_device_status() -> ToolResult:
        devs = reg.snapshot()
        lines = []
        for d in devs:
            if d["kind"] == "windows":
                continue
            if not d.get("paired"):
                lines.append("phone not paired")
            else:
                bat = f", battery {d['battery']}%" if d.get("battery") is not None else ""
                lines.append(f"{d['name']} {'online' if d['online'] else 'offline'}{bat}")
        return ToolResult(True, "; ".join(lines) or "no devices", {"devices": devs})

    async def phone_battery() -> ToolResult:
        r = await reg.send_command("phone", "phone_battery", {})
        if r.ok and r.data.get("battery") is not None:
            r.say = f"Phone battery's at {r.data['battery']}%" + (" and charging." if r.data.get("charging") else ".")
        return r

    async def phone_look(question: str = "", camera: str = "back") -> ToolResult:
        r = await reg.send_command("phone", "phone_look", {"camera": camera, "countdown": 1}, timeout=50)
        if not r.ok or not r.data.get("jpeg_b64"):
            return r
        import base64

        import cv2
        import numpy as np

        from ..vision import camera as cam
        frame = cv2.imdecode(np.frombuffer(base64.b64decode(r.data["jpeg_b64"]), np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            return ToolResult(False, "The photo from the phone was unreadable.")
        objs = await asyncio.to_thread(cam.objects, frame)
        fcs = await asyncio.to_thread(cam.faces, frame)
        qrs = await asyncio.to_thread(cam.scan_qr, frame)
        text = await cam.read_text(frame)
        return ToolResult(True, "what the PHONE camera sees (analysed locally on the laptop). Objects are rough "
                          "guesses — say 'looks like' and prefer readable text; answer in 1-2 sentences",
                          {"question": question, "objects_best_guess": [f"{n} ({p:.0%})" for n, p in objs],
                           "people_in_view": len(fcs), "text_seen": text, "qr_codes": qrs})

    S = {"type": "string"}
    phone = dict(device="phone", category="phone")
    return [
        Tool("get_device_status", "Which devices are connected (phone online/offline, battery).", obj({}),
             get_device_status, category="devices"),
        Tool("phone_call", "Call a contact (name as the user says it, e.g. 'Mom') or a number from the PHONE. "
             "If several contacts match, the result lists them — ask the user which one.",
             obj({"contact": S}, ["contact"]), remote("phone_call"), direct_reply=True, **phone,
             describe=lambda a: f"call {a.get('contact')}"),
        Tool("phone_send_sms", "Send an SMS from the phone to a contact or number.",
             obj({"contact": S, "message": S}, ["contact", "message"]), remote("phone_send_sms"), risk=Risk.CONFIRM,
             direct_reply=True, describe=lambda a: f"text {a.get('contact')}: \"{a.get('message')}\"", **phone),
        Tool("phone_whatsapp", "Open WhatsApp on the phone with a message ready for a contact.",
             obj({"contact": S, "message": S}, ["contact", "message"]), remote("phone_whatsapp"), risk=Risk.CONFIRM,
             direct_reply=True, describe=lambda a: f"WhatsApp {a.get('contact')}: \"{a.get('message')}\"", **phone),
        Tool("phone_open_app", "Open an app ON THE PHONE (e.g. Instagram, Camera, YouTube).",
             obj({"app": S}, ["app"]), remote("phone_open_app"), direct_reply=True, **phone),
        Tool("phone_play_music", "PLAY a song/artist ON THE PHONE (Spotify starts playing it). Empty query = resume.",
             obj({"query": S}), remote("phone_play_music"), direct_reply=True, **phone),
        Tool("phone_youtube", "Search/play something in the YouTube app ON THE PHONE.", obj({"query": S}, ["query"]),
             remote("phone_youtube"), direct_reply=True, **phone),
        Tool("phone_take_photo", "Take a photo or selfie with the PHONE camera (countdown, saved to the gallery).",
             obj({"camera": {"type": "string", "enum": ["back", "front"]},
                  "countdown": {"type": "integer", "minimum": 0, "maximum": 10}}),
             remote("phone_take_photo"), direct_reply=True, **phone),
        Tool("phone_look", "Look through the PHONE camera: what am I looking at, read this sign/label/page, scan this "
             "QR code, translate this.", obj({"question": S, "camera": {"type": "string", "enum": ["back", "front"]}}),
             phone_look, **phone),
        Tool("phone_flashlight", "Turn the phone's flashlight/torch on or off.",
             obj({"on": {"type": "boolean"}}, ["on"]), remote("phone_flashlight"), direct_reply=True, **phone),
        Tool("phone_set_alarm", "Set an alarm on the phone (24h time).",
             obj({"hour": {"type": "integer", "minimum": 0, "maximum": 23},
                  "minute": {"type": "integer", "minimum": 0, "maximum": 59}, "label": S}, ["hour", "minute"]),
             remote("phone_set_alarm"), direct_reply=True, **phone),
        Tool("phone_set_timer", "Start a countdown timer on the phone.",
             obj({"seconds": {"type": "integer", "minimum": 1, "maximum": 86400}, "label": S}, ["seconds"]),
             remote("phone_set_timer"), direct_reply=True, **phone),
        Tool("phone_media", "Control music/video playing on the phone.",
             obj({"action": {"type": "string", "enum": ["play_pause", "play", "pause", "next", "previous"]}}, ["action"]),
             remote("phone_media"), direct_reply=True, **phone),
        Tool("phone_volume", "Set the phone's media volume (0-100) or change it (+/-).",
             obj({"level": {"type": "integer", "minimum": 0, "maximum": 100},
                  "change": {"type": "integer", "minimum": -100, "maximum": 100}}),
             remote("phone_volume"), direct_reply=True, **phone),
        Tool("phone_navigate", "Start navigation / open maps on the phone to a destination.",
             obj({"destination": S, "mode": {"type": "string", "enum": ["driving", "walking", "bicycling", "transit"]}},
                 ["destination"]), remote("phone_navigate"), direct_reply=True, **phone),
        Tool("phone_location", "Get the phone's current location (only if the user allowed location access).",
             obj({}), remote("phone_location"), **phone),
        Tool("phone_battery", "Phone battery level, charging state and device info.", obj({}),
             phone_battery, direct_reply=True, **phone),
        Tool("phone_notifications", "Read the phone's recent notifications (needs notification access).",
             obj({"limit": {"type": "integer", "minimum": 1, "maximum": 20}}), remote("phone_notifications"), **phone),
        Tool("phone_find_contact", "Look up a contact's phone number(s) on the phone.", obj({"name": S}, ["name"]),
             remote("phone_find_contact"), **phone),
    ]
