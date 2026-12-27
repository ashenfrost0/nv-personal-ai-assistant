"""Clipboard, keyboard, mouse and screenshots."""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

import pyperclip
from pynput.keyboard import Controller as KController
from pynput.keyboard import Key
from pynput.mouse import Button
from pynput.mouse import Controller as MController

_kb = KController()
_mouse = MController()

KEYMAP = {
    "ctrl": Key.ctrl, "control": Key.ctrl, "alt": Key.alt, "shift": Key.shift, "win": Key.cmd, "windows": Key.cmd,
    "cmd": Key.cmd, "enter": Key.enter, "return": Key.enter, "tab": Key.tab, "esc": Key.esc, "escape": Key.esc,
    "space": Key.space, "backspace": Key.backspace, "delete": Key.delete, "del": Key.delete, "up": Key.up,
    "down": Key.down, "left": Key.left, "right": Key.right, "home": Key.home, "end": Key.end,
    "pageup": Key.page_up, "pagedown": Key.page_down, "insert": Key.insert, "printscreen": Key.print_screen,
    "capslock": Key.caps_lock, **{f"f{i}": getattr(Key, f"f{i}") for i in range(1, 13)},
}
# Combos N-V refuses to press (security screen, force-close everything, etc.)
BLOCKED_COMBOS = {frozenset({"ctrl", "alt", "delete"}), frozenset({"ctrl", "alt", "del"})}


def clipboard_get() -> str:
    return pyperclip.paste()


def clipboard_set(text: str) -> None:
    pyperclip.copy(text)


def type_text(text: str, interval: float = 0.0) -> None:
    if interval:
        for ch in text:
            _kb.type(ch)
            time.sleep(interval)
    else:
        _kb.type(text)


def parse_combo(combo: str) -> list:
    parts = [p.strip().lower() for p in combo.replace(" + ", "+").replace(" ", "+").split("+") if p.strip()]
    if frozenset(parts) in BLOCKED_COMBOS:
        raise PermissionError("that key combination is blocked")
    keys = []
    for p in parts:
        if p in KEYMAP:
            keys.append(KEYMAP[p])
        elif len(p) == 1:
            keys.append(p)
        else:
            raise ValueError(f"unknown key '{p}'")
    return keys


def press_key(combo: str, times: int = 1) -> None:
    keys = parse_combo(combo)
    for _ in range(max(1, min(times, 20))):
        for k in keys:
            _kb.press(k)
        for k in reversed(keys):
            _kb.release(k)
        time.sleep(0.03)


def click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    _mouse.position = (x, y)
    time.sleep(0.05)
    _mouse.click(Button.right if button == "right" else Button.left, 2 if double else 1)


def screenshot(folder: Path, monitor: int = 0) -> Path:
    import mss
    import mss.tools

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"screenshot_{datetime.now():%Y%m%d_%H%M%S}.png"
    with mss.mss() as s:
        mon = s.monitors[monitor] if monitor < len(s.monitors) else s.monitors[0]
        img = s.grab(mon)
        mss.tools.to_png(img.rgb, img.size, output=str(path))
    return path


def grab_image(monitor: int = 1):
    """PIL image of a monitor (1 = primary), for OCR/vision — stays in memory, never uploaded."""
    import mss
    from PIL import Image

    with mss.mss() as s:
        mon = s.monitors[monitor] if monitor < len(s.monitors) else s.monitors[0]
        img = s.grab(mon)
        return Image.frombytes("RGB", img.size, img.rgb), (mon["left"], mon["top"])
