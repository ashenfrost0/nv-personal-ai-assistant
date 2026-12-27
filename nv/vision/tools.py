"""Screen-aware tools: look at the screen / an app window / a circled area, find & click (CONFIRM)."""
from __future__ import annotations

import asyncio
import time

from ..tools.base import Risk, Tool, ToolResult, obj
from . import screen


def build_tools(index, state: dict | None = None) -> list[Tool]:
    state = state if state is not None else {}
    state.update(selection=None, sel_time=0.0, last=None)

    async def _read(target: str, app: str | None) -> screen.ScreenRead | ToolResult:
        if target == "selection":
            if state["selection"] is None or time.time() - state["sel_time"] > 300:
                box = await asyncio.to_thread(screen.select_area)
                if box is None:
                    return ToolResult(False, "No area selected.")
                state.update(selection=box, sel_time=time.time())
            return await screen.read(state["selection"], "selected area")
        if target == "window" or app:
            names = None
            if app:
                from ..computer.apps import processes_for
                _, names = await asyncio.to_thread(processes_for, index, app)
                if not names:
                    return ToolResult(False, f"I don't know which window is {app}.")
            win = await asyncio.to_thread(screen.foreground_window, names)
            if win is None:
                return ToolResult(False, f"{app or 'That window'} isn't open.")
            return await screen.read(win[2], win[1])
        win = await asyncio.to_thread(screen.foreground_window)
        return await screen.read(None, win[1] if win else "")

    async def look_at_screen(question: str = "", target: str = "screen", app: str | None = None) -> ToolResult:
        r = await _read(target, app)
        if isinstance(r, ToolResult):
            return r
        state["last"] = r
        text = r.text()
        if not text.strip():
            return ToolResult(True, "I can't read any text there (it may be an image or video).",
                              {"window": r.title})
        return ToolResult(True, "screen text (local OCR) — answer the user's question from it in 1-3 sentences",
                          {"window_title": r.title, "question": question, "screen_text": text, "ocr_ms": round(r.ms)})

    async def select_screen_area(question: str = "") -> ToolResult:
        box = await asyncio.to_thread(screen.select_area)
        if box is None:
            return ToolResult(False, "No area selected.")
        state.update(selection=box, sel_time=time.time())
        r = await screen.read(box, "selected area")
        state["last"] = r
        return ToolResult(True, "text in the circled area (local OCR) — answer the question from it",
                          {"question": question, "selected_text": r.text(2500)})

    async def click_on_screen(target: str) -> ToolResult:
        r = await screen.read(None)
        hit = screen.find(r, target)
        if hit is None:
            return ToolResult(False, f"I can't see '{target}' on the screen.")
        from ..computer import inputs
        await asyncio.to_thread(inputs.click, hit[0], hit[1])
        return ToolResult(True, f"clicked '{hit[2]}' at {hit[0]},{hit[1]}", say=f"Clicked {hit[2]}.")

    return [
        Tool("look_at_screen", "SEE the screen (local OCR, private). Use for: what's on my screen, what error is X "
             "showing, read/summarise this page, what's this, reply to this email, explain this code/chart/text. "
             "target: screen | window (foreground app) | selection (an area the user circles); app = a specific app.",
             obj({"question": {"type": "string"}, "target": {"type": "string", "enum": ["screen", "window", "selection"]},
                  "app": {"type": "string"}}), look_at_screen, category="vision"),
        Tool("select_screen_area", "Let the user circle/drag around something on screen, then read it "
             "('let me show you', 'look at this', 'circle').", obj({"question": {"type": "string"}}),
             select_screen_area, category="vision"),
        Tool("click_on_screen", "Click a button/link/text visible on screen by its label (asks first).",
             obj({"target": {"type": "string"}}, ["target"]), click_on_screen, risk=Risk.CONFIRM, category="vision",
             direct_reply=True, describe=lambda a: f"click \"{a.get('target')}\" on your screen"),
    ]
