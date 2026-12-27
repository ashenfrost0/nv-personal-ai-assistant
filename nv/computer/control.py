"""In-app control: browser (search, tabs, YouTube), focusing apps, text editing, Gmail, WhatsApp.

Sending anything (email, WhatsApp) is CONFIRM. Everything uses structured tools — no shell.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import re
import subprocess
import time
import urllib.parse
import webbrowser

import httpx

from ..tools.base import Risk, Tool, ToolResult, obj
from . import apps as appmod
from . import inputs

log = logging.getLogger("nv.control")

SEARCH_URLS = {
    "google": "https://www.google.com/search?q={}",
    "youtube": "https://www.youtube.com/results?search_query={}",
    "maps": "https://www.google.com/maps/search/{}",
    "wikipedia": "https://en.wikipedia.org/wiki/Special:Search?search={}",
    "amazon": "https://www.amazon.in/s?k={}",
    "flipkart": "https://www.flipkart.com/search?q={}",
    "github": "https://github.com/search?q={}",
    "gmail": "https://mail.google.com/mail/u/0/#search/{}",
    "images": "https://www.google.com/search?tbm=isch&q={}",
    "news": "https://news.google.com/search?q={}",
}
TAB_KEYS = {
    "new": "ctrl+t", "close": "ctrl+w", "next": "ctrl+tab", "previous": "ctrl+shift+tab", "reopen": "ctrl+shift+t",
    "refresh": "f5", "back": "alt+left", "forward": "alt+right", "new_window": "ctrl+n", "incognito": "ctrl+shift+n",
    "bookmark": "ctrl+d", "find": "ctrl+f", "zoom_in": "ctrl+=", "zoom_out": "ctrl+-", "fullscreen": "f11",
}
EDIT_KEYS = {
    "select_all": ["ctrl+a"], "delete_all": ["ctrl+a", "backspace"], "undo": ["ctrl+z"], "redo": ["ctrl+y"],
    "copy": ["ctrl+c"], "paste": ["ctrl+v"], "cut": ["ctrl+x"], "save": ["ctrl+s"], "delete_word": ["ctrl+backspace"],
    "delete_line": ["home", "shift+end", "backspace"], "new_line": ["enter"], "bold": ["ctrl+b"], "italic": ["ctrl+i"],
    "underline": ["ctrl+u"], "submit": ["enter"], "escape": ["esc"], "tab": ["tab"],
}


def _foreground(hwnd: int) -> bool:
    import win32con
    import win32gui

    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        # Windows only lets the foreground process change focus; a synthetic ALT tap lifts that restriction.
        ctypes.windll.user32.keybd_event(0x87, 0, 0, 0)  # F24: grants foreground rights without opening menus (Alt does)
        ctypes.windll.user32.keybd_event(0x87, 0, 2, 0)
        win32gui.SetForegroundWindow(hwnd)
        return win32gui.GetForegroundWindow() == hwnd
    except Exception as e:  # noqa: BLE001
        log.debug("foreground failed: %s", e)
        return False


def focus_process(names: set[str], title_hint: str | None = None) -> bool:
    import psutil

    wins = appmod.visible_windows()
    best = None
    for hwnd, pid, title in wins:
        try:
            pname = psutil.Process(pid).name().lower()
        except psutil.Error:
            continue
        if pname in names:
            if title_hint and title_hint.lower() in title.lower():
                best = hwnd
                break
            best = best or hwnd
    return _foreground(best) if best else False


def make_browser_cmd(index: appmod.AppIndex):
    def browser_cmd(url: str) -> None:
        e = index.resolve("chrome")
        exe = e.target if e and e.target and e.target.lower().endswith(".exe") else None
        if exe and os.path.exists(exe):
            subprocess.Popen([exe, url], creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            webbrowser.open(url)
    return browser_cmd


def build_tools(index: appmod.AppIndex) -> list[Tool]:
    def browser_cmd(url: str) -> None:
        e = index.resolve("chrome")
        exe = e.target if e and e.target and e.target.lower().endswith(".exe") else None
        if exe and os.path.exists(exe):
            subprocess.Popen([exe, url], creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            webbrowser.open(url)

    async def browser_search(query: str, site: str = "google") -> ToolResult:
        url = SEARCH_URLS.get(site, SEARCH_URLS["google"]).format(urllib.parse.quote_plus(query))
        await asyncio.to_thread(browser_cmd, url)
        where = {"google": "Google", "youtube": "YouTube", "maps": "Maps"}.get(site, site.title())
        return ToolResult(True, f"opened {where} search for {query}", say=f"Searching {where} for {query}.")

    async def play_youtube(query: str) -> ToolResult:
        """Open the top YouTube result directly (plays automatically)."""
        url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
        vid = None
        try:
            async with httpx.AsyncClient(timeout=6, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}) as c:
                html = (await c.get(url)).text
            m = re.search(r'"videoId":"([\w-]{11})"', html)
            vid = m.group(1) if m else None
        except Exception as e:  # noqa: BLE001
            log.warning("youtube lookup failed: %s", e)
        await asyncio.to_thread(browser_cmd, f"https://www.youtube.com/watch?v={vid}" if vid else url)
        return ToolResult(True, f"playing YouTube result for {query}" if vid else f"opened YouTube search for {query}",
                          say=f"Playing {query} on YouTube." if vid else f"Here's {query} on YouTube.")

    async def browser_tab(action: str) -> ToolResult:
        ok = await asyncio.to_thread(focus_process, {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe"})
        if not ok:
            return ToolResult(False, "No browser window is open.")
        await asyncio.sleep(0.15)
        await asyncio.to_thread(inputs.press_key, TAB_KEYS[action])
        return ToolResult(True, f"browser {action}", say="Done.")

    async def focus_app(application: str) -> ToolResult:
        entry, names = await asyncio.to_thread(appmod.processes_for, index, application)
        if not names:
            return ToolResult(False, f"I don't know which window is {application}.")
        ok = await asyncio.to_thread(focus_process, names)
        if not ok:
            return ToolResult(False, f"{entry.display if entry else application} isn't open.")
        return ToolResult(True, f"switched to {application}", say=f"Here's {entry.display if entry else application}.")

    async def edit_text(action: str, application: str | None = None) -> ToolResult:
        if application:
            _, names = await asyncio.to_thread(appmod.processes_for, index, application)
            if names:
                await asyncio.to_thread(focus_process, names)
                await asyncio.sleep(0.2)
        for combo in EDIT_KEYS[action]:
            await asyncio.to_thread(inputs.press_key, combo)
            await asyncio.sleep(0.05)
        say = {"delete_all": "Cleared.", "undo": "Undone.", "save": "Saved.", "copy": "Copied.", "paste": "Pasted."}.get(action, "Done.")
        return ToolResult(True, f"edit {action}", say=say)

    async def type_into(text: str, application: str | None = None, press_enter: bool = False) -> ToolResult:
        if application:
            _, names = await asyncio.to_thread(appmod.processes_for, index, application)
            if not names or not await asyncio.to_thread(focus_process, names):
                return ToolResult(False, f"{application} isn't open.")
            await asyncio.sleep(0.25)
        await asyncio.to_thread(inputs.type_text, text)
        if press_enter:
            await asyncio.to_thread(inputs.press_key, "enter")
        return ToolResult(True, f"typed {len(text)} chars" + (f" into {application}" if application else ""), say="Typed it.")

    async def gmail_compose(to: str = "", subject: str = "", body: str = "") -> ToolResult:
        q = urllib.parse.urlencode({"view": "cm", "fs": "1", "to": to, "su": subject, "body": body})
        await asyncio.to_thread(browser_cmd, "https://mail.google.com/mail/?" + q)
        return ToolResult(True, "Gmail draft opened (not sent)", say="Your draft's open in Gmail. Say send it when it looks right.")

    async def gmail_send_draft() -> ToolResult:
        ok = await asyncio.to_thread(focus_process, {"chrome.exe", "msedge.exe", "brave.exe"}, "Gmail")
        if not ok:
            return ToolResult(False, "I can't find an open Gmail compose window.")
        await asyncio.sleep(0.3)
        await asyncio.to_thread(inputs.press_key, "ctrl+enter")
        return ToolResult(True, "pressed Ctrl+Enter in Gmail compose", say="Sent.")

    async def whatsapp_send(contact: str, message: str) -> ToolResult:
        digits = re.sub(r"[^\d+]", "", contact)
        if len(digits.replace("+", "")) >= 8:   # phone number → official deep link, reliable recipient
            await asyncio.to_thread(os.startfile, "whatsapp://send?" + urllib.parse.urlencode(  # type: ignore[attr-defined]
                {"phone": digits.replace("+", ""), "text": message}))
            await asyncio.sleep(3.5)
            await asyncio.to_thread(focus_process, {"whatsapp.exe", "whatsapp.root.exe"})
            await asyncio.sleep(0.4)
            await asyncio.to_thread(inputs.press_key, "enter")
            return ToolResult(True, f"WhatsApp message sent to {contact}", say=f"Sent to {contact}.")
        entry = await asyncio.to_thread(index.resolve, "whatsapp")
        if entry is None:
            return ToolResult(False, "WhatsApp desktop isn't installed.")
        if not await asyncio.to_thread(appmod.is_running, entry):
            await asyncio.to_thread(appmod.launch, entry)
            await asyncio.sleep(6)
        if not await asyncio.to_thread(focus_process, {"whatsapp.exe", "whatsapp.root.exe"}):
            return ToolResult(False, "I couldn't bring WhatsApp to the front.")
        await asyncio.sleep(0.4)
        # search the chat list, open the top match, type, send
        await asyncio.to_thread(inputs.press_key, "ctrl+f")
        await asyncio.sleep(0.4)
        await asyncio.to_thread(inputs.press_key, "ctrl+a")
        await asyncio.to_thread(inputs.type_text, contact)
        await asyncio.sleep(1.6)
        await asyncio.to_thread(inputs.press_key, "down")
        await asyncio.sleep(0.2)
        await asyncio.to_thread(inputs.press_key, "enter")
        await asyncio.sleep(1.0)
        await asyncio.to_thread(inputs.type_text, message)
        await asyncio.sleep(0.2)
        await asyncio.to_thread(inputs.press_key, "enter")
        return ToolResult(True, f"WhatsApp message to {contact}: {message!r}", say=f"Sent to {contact}.")

    return [
        Tool("browser_search", "Search the web IN THE BROWSER (opens Chrome) on google/youtube/maps/wikipedia/amazon/"
             "flipkart/github/gmail/images/news. Use search_web instead when the user wants an answer read out.",
             obj({"query": {"type": "string"}, "site": {"type": "string", "enum": list(SEARCH_URLS)}}, ["query"]),
             browser_search, category="browser", direct_reply=True),
        Tool("play_youtube", "Play a video/song on YouTube (opens the top result).", obj({"query": {"type": "string"}}, ["query"]),
             play_youtube, category="browser", direct_reply=True),
        Tool("browser_tab", "Control the open browser: new/close/next/previous/reopen tab, refresh, back, forward, "
             "new_window, incognito, bookmark, find, zoom, fullscreen.",
             obj({"action": {"type": "string", "enum": list(TAB_KEYS)}}, ["action"]), browser_tab, category="browser",
             direct_reply=True),
        Tool("focus_app", "Switch to / bring an already-open app to the front.",
             obj({"application": {"type": "string"}}, ["application"]), focus_app, category="apps", direct_reply=True),
        Tool("edit_text", "Edit text in the focused app (or the given app): select_all, delete_all, undo, redo, copy, "
             "paste, cut, save, delete_word, delete_line, new_line, bold, italic, underline, submit, escape, tab.",
             obj({"action": {"type": "string", "enum": list(EDIT_KEYS)}, "application": {"type": "string"}}, ["action"]),
             edit_text, category="input", direct_reply=True),
        Tool("type_into", "Type text into an app (focuses it first), optionally pressing Enter afterwards.",
             obj({"text": {"type": "string"}, "application": {"type": "string"}, "press_enter": {"type": "boolean"}}, ["text"]),
             type_into, category="input", direct_reply=True,
             risk_fn=lambda a: Risk.CONFIRM if a.get("press_enter") and str(a.get("application", "")).lower() in
             ("whatsapp", "telegram", "discord", "outlook", "gmail", "teams", "slack") else Risk.SAFE,
             describe=lambda a: f"type {a.get('text')!r} into {a.get('application') or 'the focused app'}"
                                f"{' and press Enter (sends it)' if a.get('press_enter') else ''}"),
        Tool("gmail_compose", "Open a Gmail draft with recipient/subject/body filled in (does NOT send).",
             obj({"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}}), gmail_compose,
             category="email", direct_reply=True),
        Tool("gmail_send_draft", "Send the Gmail draft that's currently open.", obj({}), gmail_send_draft,
             risk=Risk.CONFIRM, category="email", direct_reply=True, describe=lambda a: "send the open Gmail draft"),
        Tool("whatsapp_send", "Send a WhatsApp message from the laptop's WhatsApp app to a contact name or phone number.",
             obj({"contact": {"type": "string"}, "message": {"type": "string"}}, ["contact", "message"]), whatsapp_send,
             risk=Risk.CONFIRM, category="messaging", direct_reply=True,
             describe=lambda a: f"send WhatsApp to {a.get('contact')}: \"{a.get('message')}\""),
    ]
