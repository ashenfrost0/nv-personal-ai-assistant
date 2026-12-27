"""Laptop tools exposed to the LLM. Each has a JSON schema and a risk level."""
from __future__ import annotations

import asyncio
import logging

from ..config import Settings, resolve_path
from ..tools.base import Risk, Tool, ToolResult, obj
from . import apps as appmod
from . import inputs, media, system

log = logging.getLogger("nv.tools")
_STR = {"type": "string"}


def status_sentence(st: dict, focus: str = "all") -> str:
    """Instant spoken status (no second LLM pass)."""
    cpu, ram = round(st["cpu_percent"]), round(st["ram_percent"])
    bat = st.get("battery_percent")
    if bat is None:
        bat_s = "no battery reading"
    elif st.get("plugged_in"):
        bat_s = "battery full and plugged in" if bat >= 99 else f"battery {bat}% and charging"
    else:
        mins = st.get("battery_minutes_left")
        bat_s = f"battery {bat}%" + (f", about {mins // 60}h {mins % 60}m left" if mins else "")
    phone = st.get("phone", "not connected")
    phone_s = "your phone is connected" if str(phone).startswith(("online", "connected")) else f"your phone is {phone}"
    if focus == "cpu":
        return f"CPU's at {cpu}%."
    if focus == "memory":
        return f"Memory's at {ram}%, {st['ram_used_gb']} of {st['ram_total_gb']} gigs."
    if focus == "battery":
        return bat_s[0].upper() + bat_s[1:] + "."
    if focus == "disk":
        return f"C drive is {round(st['disk_c_percent'])}% full, {round(st['disk_c_free_gb'])} gigs free."
    if focus == "phone":
        return phone_s[0].upper() + phone_s[1:] + "."
    healthy = cpu < 85 and ram < 92 and (bat is None or bat > 20 or st.get("plugged_in"))
    return f"{'All good. ' if healthy else 'Heads up. '}CPU's at {cpu}%, memory {ram}%, {bat_s}, and {phone_s}."


def build_tools(settings: Settings, index: appmod.AppIndex, services: dict | None = None) -> list[Tool]:
    services = services if services is not None else {}
    shots = resolve_path(settings.get("tools.screenshot_dir", "~/Pictures/N-V"))

    async def open_application(application: str) -> ToolResult:
        ok, msg, entry = await appmod.open_app(index, application)
        return ToolResult(ok, msg, {"app": entry.display if entry else application}, say=msg if ok else None)

    async def close_application(application: str) -> ToolResult:
        ok, msg = await appmod.close_app(index, application)
        return ToolResult(ok, msg, say=msg if ok else None)

    def close_risk(args: dict) -> Risk:
        return Risk(appmod.close_risk_level(index, args.get("application", "")))

    async def list_running_apps() -> ToolResult:
        rows = await asyncio.to_thread(appmod.list_running)
        names = [r["process"].removesuffix(".exe") for r in rows]
        return ToolResult(True, f"{len(rows)} apps with windows open", {"apps": rows[:15]},
                          say=f"Running: {', '.join(names[:8])}.")

    async def get_system_status(focus: str = "all", detail: bool = False) -> ToolResult:
        st = await asyncio.to_thread(system.system_status, 0.25, detail)
        devices = services.get("devices")
        st["phone"] = devices.phone_summary() if devices else "not connected yet"
        say = None if detail else status_sentence(st, focus)
        return ToolResult(True, f"CPU {st['cpu_percent']}%, RAM {st['ram_percent']}%, "
                          f"battery {st.get('battery_percent', '?')}%, phone {st['phone']}", st, say=say)

    async def take_screenshot() -> ToolResult:
        p = await asyncio.to_thread(inputs.screenshot, shots)
        return ToolResult(True, f"Screenshot saved to {p}", {"path": str(p)}, say="Screenshot saved.")

    async def control_media(action: str) -> ToolResult:
        await asyncio.to_thread(media.media, action)
        say = {"play_pause": "Done.", "play": "Playing.", "pause": "Paused.", "next": "Skipped.",
               "previous": "Going back.", "stop": "Stopped."}[action]
        return ToolResult(True, f"media {action} sent", say=say)

    def spotify_title() -> str | None:
        import psutil
        pids = {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "spotify.exe"}
        for _, pid, title in appmod.visible_windows():
            if pid in pids:
                return title
        return None

    def find_tracks(query: str) -> list[str]:
        """Candidate Spotify track ids via a keyless web search, best title match first."""
        import re as _re

        from ..web.search import _ddg_text
        words = [w for w in _re.findall(r"[a-z0-9]+", query.lower()) if w not in ("by", "the", "song", "a", "of", "play")]
        scored: dict[str, float] = {}
        for q in (f"{query} site:open.spotify.com/track", f"{query} song spotify"):
            for r in _ddg_text(q, 8):
                m = _re.search(r"open\.spotify\.com/(?:intl-[\w-]+/)?track/([A-Za-z0-9]{22})", r.get("url", ""))
                if not m:
                    continue
                title = (r.get("title", "") + " " + r.get("snippet", "")[:80]).lower()
                score = sum(w in title for w in words) / max(1, len(words))
                score += 0.2 if "remix" not in query.lower() and "remix" not in title else 0
                scored[m.group(1)] = max(scored.get(m.group(1), 0), score)
            if sum(v >= 0.9 for v in scored.values()) >= 3:
                break
        return [k for k, v in sorted(scored.items(), key=lambda kv: -kv[1]) if v >= 0.6]

    def title_matches(title: str, query: str) -> bool:
        import re as _re
        words = [w for w in _re.findall(r"[a-z0-9]+", query.lower()) if w not in ("by", "the", "song", "a", "of", "play")]
        t = title.lower()
        return sum(w in t for w in words) / max(1, len(words)) >= 0.5

    def spotify_window() -> int | None:
        import psutil
        pids = {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "spotify.exe"}
        for hwnd, pid, _ in appmod.visible_windows():
            if pid in pids:
                return hwnd
        return None

    def spotify_quick_play(query: str, entry) -> bool:
        """Spotify desktop quick search (Ctrl+K) → top result → Shift+Enter (= Play).
        Every keystroke is sent only while Spotify is the foreground window; otherwise we abort (never type elsewhere)."""
        import time as _t

        import win32gui

        from .control import _foreground

        hwnd = spotify_window()
        if hwnd is None:
            appmod.launch(entry)
            for _ in range(40):
                _t.sleep(0.25)
                hwnd = spotify_window()
                if hwnd:
                    break
            _t.sleep(3.0)  # let Spotify finish loading
            hwnd = spotify_window()  # the first window is a splash screen; take the real main window
        if hwnd is None:
            return False
        steps = [("esc", 0.15), ("ctrl+k", 0.7), ("ctrl+a", 0.05), (None, 1.6), ("shift+enter", 0.2), ("esc", 0.0)]
        for key, wait in steps:
            hwnd = spotify_window() or hwnd
            if win32gui.GetForegroundWindow() != hwnd and not _foreground(hwnd):
                log.warning("Spotify isn't in front — not typing anything")
                return False
            _t.sleep(0.12)
            if win32gui.GetForegroundWindow() != hwnd:
                return False
            if key is None:
                inputs.type_text(query)
            else:
                inputs.press_key(key)
            _t.sleep(wait)
        return True

    async def wait_playing(before: str | None, timeout: float = 7) -> str | None:
        for _ in range(int(timeout / 0.25)):
            await asyncio.sleep(0.25)
            t = await asyncio.to_thread(spotify_title)
            if t and " - " in t and t != before:
                return t
        t = await asyncio.to_thread(spotify_title)
        return t if t and " - " in t else None

    async def play_music(query: str | None = None) -> ToolResult:
        """Spotify: query → find the exact track and PLAY it; no query → resume. Verified via the window title."""
        import os
        import urllib.parse

        entry = await asyncio.to_thread(index.resolve, "spotify")
        if entry is None:
            if query:
                from .control import build_tools as _ctl  # noqa: F401  (YouTube fallback lives in play_youtube)
                return ToolResult(False, "Spotify isn't installed — ask me to play it on YouTube instead.")
            return ToolResult(False, "Spotify isn't installed.")
        before = await asyncio.to_thread(spotify_title)
        if query:
            played = await asyncio.to_thread(spotify_quick_play, query, entry)
            if played:
                playing = await wait_playing(before, 6)
                if playing:
                    artist, _, song = playing.partition(" - ")
                    return ToolResult(True, f"now playing {playing}", {"track": playing},
                                      say=f"Playing {song} by {artist}.")
            await asyncio.to_thread(os.startfile, "spotify:search:" + urllib.parse.quote(query))  # type: ignore[attr-defined]
            return ToolResult(True, f"couldn't find an exact track for {query}; opened Spotify search",
                              say=f"I couldn't pin down that track, so I opened {query} in Spotify search.")
        if not await asyncio.to_thread(appmod.is_running, entry):
            await asyncio.to_thread(appmod.launch, entry)
            for _ in range(24):
                await asyncio.sleep(0.25)
                if await asyncio.to_thread(spotify_title):
                    break
            await asyncio.sleep(2.0)
        await asyncio.to_thread(media.media, "play")
        playing = await wait_playing(before, 4)
        if playing:
            artist, _, song = playing.partition(" - ")
            return ToolResult(True, f"playing {playing}", say=f"Playing {song} by {artist}.")
        return ToolResult(True, "sent play to Spotify", say="Music's on.")

    async def now_playing() -> ToolResult:
        t = await asyncio.to_thread(spotify_title)
        if t and " - " in t:
            artist, _, song = t.partition(" - ")
            return ToolResult(True, f"{song} by {artist}", {"artist": artist, "song": song}, say=f"That's {song} by {artist}.")
        return ToolResult(True, "nothing playing on Spotify", say="Nothing's playing on Spotify right now.")

    async def set_volume(level: int | None = None, change: int | None = None, mute: bool | None = None) -> ToolResult:
        st = await asyncio.to_thread(media.set_volume, level, change, mute)
        if st["muted"]:
            say = "Muted."
        else:
            say = f"Volume's at {st['level']}."
        return ToolResult(True, f"volume {st['level']}%, muted={st['muted']}", st, say=say)

    async def get_volume() -> ToolResult:
        st = await asyncio.to_thread(media.get_volume)
        return ToolResult(True, f"volume {st['level']}%, muted={st['muted']}", st)

    async def get_clipboard() -> ToolResult:
        txt = await asyncio.to_thread(inputs.clipboard_get)
        return ToolResult(True, "clipboard contents", {"text": txt[:2000], "length": len(txt)})

    async def set_clipboard(text: str) -> ToolResult:
        await asyncio.to_thread(inputs.clipboard_set, text)
        return ToolResult(True, "copied to clipboard", say="Copied.")

    async def type_text(text: str) -> ToolResult:
        await asyncio.to_thread(inputs.type_text, text)
        return ToolResult(True, f"typed {len(text)} characters", say="Typed it.")

    async def press_key(keys: str, times: int = 1) -> ToolResult:
        try:
            await asyncio.to_thread(inputs.press_key, keys, times)
        except (PermissionError, ValueError) as e:
            return ToolResult(False, str(e))
        return ToolResult(True, f"pressed {keys}", say="Done.")

    async def lock_computer() -> ToolResult:
        await asyncio.to_thread(system.lock)
        return ToolResult(True, "locked", say="Locked.")

    async def sleep_computer() -> ToolResult:
        asyncio.get_running_loop().call_later(2, system.sleep)
        return ToolResult(True, "sleeping in 2 seconds", say="Going to sleep.")

    async def shutdown_computer() -> ToolResult:
        await asyncio.to_thread(system.shutdown, 10)
        return ToolResult(True, "shutting down in 10 seconds (say 'cancel shutdown' to abort)",
                          say="Shutting down in ten seconds.")

    async def restart_computer() -> ToolResult:
        await asyncio.to_thread(system.restart, 10)
        return ToolResult(True, "restarting in 10 seconds", say="Restarting in ten seconds.")

    async def cancel_shutdown() -> ToolResult:
        ok = await asyncio.to_thread(system.cancel_shutdown)
        return ToolResult(True, "shutdown cancelled" if ok else "no shutdown was scheduled",
                          say="Shutdown cancelled." if ok else "Nothing was scheduled.")

    app_arg = {"application": {"type": "string", "description": "App name as the user said it, e.g. 'chrome', 'vs code', 'spotify'"}}
    return [
        Tool("open_application", "Open/launch an application on the laptop.", obj(app_arg, ["application"]),
             open_application, category="apps", direct_reply=True,
             describe=lambda a: f"open {a.get('application')}"),
        Tool("close_application", "Close/quit an application on the laptop.", obj(app_arg, ["application"]),
             close_application, risk_fn=close_risk, category="apps", direct_reply=True,
             describe=lambda a: f"force-close {a.get('application')}"),
        Tool("list_running_apps", "List applications currently open on the laptop.", obj({}), list_running_apps,
             category="apps"),
        Tool("get_system_status", "Real laptop status: CPU, RAM, battery, disk and phone connection. Use for "
             "'what is the status'. detail=true adds uptime and top memory apps.",
             obj({"focus": {"type": "string", "enum": ["all", "cpu", "memory", "battery", "disk", "phone"]},
                  "detail": {"type": "boolean"}}), get_system_status, category="system", direct_reply=True),
        Tool("take_screenshot", "Take a screenshot of the laptop screen and save it to a file.", obj({}),
             take_screenshot, category="system", direct_reply=True),
        Tool("control_media", "Control media playback (Spotify, YouTube, etc.).",
             obj({"action": {"type": "string", "enum": ["play_pause", "play", "pause", "next", "previous", "stop"]}},
                 ["action"]), control_media, category="media", direct_reply=True),
        Tool("play_music", "PLAY a song on Spotify (it actually starts playing). query = song (and artist if known); "
             "no query = resume.", obj({"query": {"type": "string"}}), play_music, category="media", direct_reply=True),
        Tool("now_playing", "What song is playing on Spotify right now.", obj({}), now_playing, category="media",
             direct_reply=True),
        Tool("set_volume", "Set the laptop's master volume. Use level for absolute (0-100), change for relative "
             "(+10/-10), mute true/false.",
             obj({"level": {"type": "integer", "minimum": 0, "maximum": 100},
                  "change": {"type": "integer", "minimum": -100, "maximum": 100},
                  "mute": {"type": "boolean"}}), set_volume, category="media", direct_reply=True),
        Tool("get_volume", "Get the current laptop volume.", obj({}), get_volume, category="media"),
        Tool("get_clipboard", "Read the text on the laptop clipboard.", obj({}), get_clipboard, category="input"),
        Tool("set_clipboard", "Copy text to the laptop clipboard.", obj({"text": _STR}, ["text"]), set_clipboard,
             category="input", direct_reply=True),
        Tool("type_text", "Type text into the currently focused window on the laptop.",
             obj({"text": _STR}, ["text"]), type_text, category="input", direct_reply=True),
        Tool("press_key", "Press a key or shortcut on the laptop, e.g. 'enter', 'ctrl+s', 'alt+tab', 'win+d'.",
             obj({"keys": _STR, "times": {"type": "integer", "minimum": 1, "maximum": 20}}, ["keys"]), press_key,
             category="input", direct_reply=True),
        Tool("lock_computer", "Lock the laptop screen.", obj({}), lock_computer, category="power", direct_reply=True),
        Tool("sleep_computer", "Put the laptop to sleep.", obj({}), sleep_computer, risk=Risk.CONFIRM,
             category="power", describe=lambda a: "put the laptop to sleep"),
        Tool("shutdown_computer", "Shut down the laptop.", obj({}), shutdown_computer, risk=Risk.CONFIRM,
             category="power", describe=lambda a: "shut down the laptop"),
        Tool("restart_computer", "Restart the laptop.", obj({}), restart_computer, risk=Risk.CONFIRM,
             category="power", describe=lambda a: "restart the laptop"),
        Tool("cancel_shutdown", "Cancel a pending shutdown or restart.", obj({}), cancel_shutdown, category="power",
             direct_reply=True),
    ]
