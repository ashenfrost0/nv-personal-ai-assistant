"""One voice, all your apps — connectors that work through the user's own logged-in browser (no API keys, no extra
sign-in): Google Calendar, Gmail (search + read results from the screen), Google Docs/Drive, Notion, ChatGPT, Claude,
Slack, Outlook, YouTube Music. Anything that sends/saves on the user's behalf is CONFIRM.
"""
from __future__ import annotations

import asyncio
import re
import urllib.parse
from datetime import datetime, timedelta

from ..tools.base import Risk, Tool, ToolResult, obj

APPS = {
    "google docs": "https://docs.new", "new doc": "https://docs.new", "docs": "https://docs.google.com",
    "google sheets": "https://sheets.new", "sheets": "https://sheets.new", "slides": "https://slides.new",
    "drive": "https://drive.google.com", "google drive": "https://drive.google.com",
    "calendar": "https://calendar.google.com", "google calendar": "https://calendar.google.com",
    "gmail": "https://mail.google.com", "notion": "https://www.notion.so", "slack": "https://app.slack.com",
    "outlook": "https://outlook.live.com/mail/", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai/new",
    "linear": "https://linear.app", "github": "https://github.com", "youtube music": "https://music.youtube.com",
    "keep": "https://keep.google.com", "google keep": "https://keep.google.com", "maps": "https://maps.google.com",
    "whatsapp web": "https://web.whatsapp.com", "meet": "https://meet.new", "google meet": "https://meet.new",
}


def _gcal_dt(s: str) -> str:
    """'2026-10-05T14:30' / '2026-10-05 14:30' / '2026-10-05' → Google Calendar format."""
    s = s.strip().replace(" ", "T")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s.replace("-", "")
    dt = datetime.fromisoformat(s[:16])
    return dt.strftime("%Y%m%dT%H%M%S")


def build_tools(browser_cmd, vision_state: dict | None) -> list[Tool]:
    async def open_web_app(app: str, query: str | None = None) -> ToolResult:
        key = app.lower().strip()
        url = APPS.get(key) or next((v for k, v in APPS.items() if k in key), None)
        if key in ("drive", "google drive") and query:
            url = "https://drive.google.com/drive/search?q=" + urllib.parse.quote(query)
        elif key in ("notion",) and query:
            url = "https://www.notion.so/search?q=" + urllib.parse.quote(query)
        if url is None:
            return ToolResult(False, f"I don't have a web shortcut for {app}.")
        await asyncio.to_thread(browser_cmd, url)
        return ToolResult(True, f"opened {app}", say=f"{app.title()} is open.")

    async def ask_ai_app(app: str, prompt: str) -> ToolResult:
        """Open ChatGPT or Claude with the question already asked (uses the user's own account in the browser)."""
        base = "https://claude.ai/new?q=" if "claude" in app.lower() else "https://chatgpt.com/?q="
        await asyncio.to_thread(browser_cmd, base + urllib.parse.quote(prompt))
        name = "Claude" if "claude" in app.lower() else "ChatGPT"
        return ToolResult(True, f"asked {name}: {prompt}", say=f"Asked {name}. The answer's on your screen.")

    async def calendar_add_event(title: str, start: str, end: str | None = None, details: str = "",
                                 location: str = "") -> ToolResult:
        """Pre-filled Google Calendar event (the user clicks Save — nothing is saved silently)."""
        try:
            s = _gcal_dt(start)
            if end:
                e = _gcal_dt(end)
            elif "T" in s:
                e = (datetime.strptime(s, "%Y%m%dT%H%M%S") + timedelta(hours=1)).strftime("%Y%m%dT%H%M%S")
            else:
                e = (datetime.strptime(s, "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d")
        except ValueError:
            return ToolResult(False, f"I couldn't understand the date '{start}'. Use YYYY-MM-DD HH:MM.")
        q = urllib.parse.urlencode({"action": "TEMPLATE", "text": title, "dates": f"{s}/{e}", "details": details,
                                    "location": location})
        await asyncio.to_thread(browser_cmd, "https://calendar.google.com/calendar/render?" + q)
        return ToolResult(True, f"calendar event '{title}' {s}–{e} opened for saving",
                          say=f"{title} is filled in on your calendar. Hit save if it looks right.")

    async def gmail_search(query: str) -> ToolResult:
        """Search Gmail in the browser and read the results off the screen (local OCR)."""
        await asyncio.to_thread(browser_cmd, "https://mail.google.com/mail/u/0/#search/" + urllib.parse.quote(query))
        await asyncio.sleep(4.5)                       # let Gmail load
        from ..vision import screen
        win = await asyncio.to_thread(screen.foreground_window, {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe"})
        if win is None:
            return ToolResult(False, "Gmail didn't open in a browser window I can see.")
        r = await screen.read(win[2], win[1])
        if vision_state is not None:
            vision_state["last"] = r
        return ToolResult(True, "Gmail search results read from the screen — use them for the next steps",
                          {"query": query, "screen_text": r.text(3000)})

    return [
        Tool("open_web_app", "Open a web app: Google Docs/Sheets/Slides (new), Drive (optionally search), Calendar, "
             "Gmail, Notion, Slack, Outlook, ChatGPT, Claude, Linear, GitHub, YouTube Music, Keep, Meet, WhatsApp Web.",
             obj({"app": {"type": "string"}, "query": {"type": "string"}}, ["app"]), open_web_app,
             category="apps", direct_reply=True),
        Tool("ask_ai_app", "Ask ChatGPT or Claude something in the browser (opens with the question asked).",
             obj({"app": {"type": "string", "enum": ["chatgpt", "claude"]}, "prompt": {"type": "string"}},
                 ["app", "prompt"]), ask_ai_app, category="apps", direct_reply=True),
        Tool("calendar_add_event", "Add an event to Google Calendar (opens it pre-filled; user saves). "
             "start/end as 'YYYY-MM-DD HH:MM' (24h) or 'YYYY-MM-DD' for all-day; use the <context> date for 'tomorrow'.",
             obj({"title": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"},
                  "details": {"type": "string"}, "location": {"type": "string"}}, ["title", "start"]),
             calendar_add_event, category="apps", direct_reply=True),
        Tool("gmail_search", "Search the user's Gmail (in their browser) and read the matching emails' subjects and "
             "snippets from the screen, e.g. to find flight/booking/OTP-free info for a follow-up step.",
             obj({"query": {"type": "string"}}, ["query"]), gmail_search, category="apps"),
    ]


_ = Risk  # (sending stays CONFIRM via gmail_send_draft / phone_send_sms / whatsapp_send)
