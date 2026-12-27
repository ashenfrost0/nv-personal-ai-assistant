"""Screen awareness — capture + local OCR (Windows' built-in OCR engine, ~0.3 s; RapidOCR fallback).

Nothing leaves the machine: images stay in memory, only the recognised text goes to the local LLM.
"""
from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

log = logging.getLogger("nv.vision")


@dataclass
class OcrLine:
    text: str
    x: int
    y: int
    w: int
    h: int
    words: list[tuple[str, int, int, int, int]] = field(default_factory=list)

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2


@dataclass
class ScreenRead:
    lines: list[OcrLine]
    origin: tuple[int, int]        # screen coordinates of the captured image's top-left
    title: str = ""
    ms: float = 0.0
    image: Image.Image | None = None

    def text(self, limit: int = 3500) -> str:
        return "\n".join(l.text for l in self.lines)[:limit]


# ---------------------------------------------------------------------- capture
def _dpi_aware() -> None:
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        pass


def capture(bbox: tuple[int, int, int, int] | None = None) -> tuple[Image.Image, tuple[int, int]]:
    """bbox = (left, top, right, bottom) in screen pixels; None = primary monitor."""
    import mss

    _dpi_aware()
    with mss.mss() as s:
        if bbox:
            mon = {"left": bbox[0], "top": bbox[1], "width": max(1, bbox[2] - bbox[0]), "height": max(1, bbox[3] - bbox[1])}
        else:
            mon = s.monitors[1]
        shot = s.grab(mon)
        return Image.frombytes("RGB", shot.size, shot.rgb), (mon["left"], mon["top"])


def foreground_window(app_names: set[str] | None = None) -> tuple[int, str, tuple[int, int, int, int]] | None:
    """(hwnd, title, rect) of the foreground window, or of the first visible window of the given processes."""
    import psutil
    import win32gui

    from ..computer.apps import visible_windows

    _dpi_aware()
    if app_names:
        for hwnd, pid, title in visible_windows():
            try:
                if psutil.Process(pid).name().lower() in app_names and not win32gui.IsIconic(hwnd):
                    return hwnd, title, win32gui.GetWindowRect(hwnd)
            except psutil.Error:
                continue
        return None
    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:
        return None
    return hwnd, win32gui.GetWindowText(hwnd), win32gui.GetWindowRect(hwnd)


# ---------------------------------------------------------------------- OCR
_engine = None


async def _windows_ocr(img: Image.Image) -> list[OcrLine]:
    global _engine
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.security.cryptography import CryptographicBuffer

    if _engine is None:
        _engine = OcrEngine.try_create_from_user_profile_languages()
    scale = 1.0
    if img.width < 1000:                       # small selections read better when upscaled
        scale = min(3.0, 1400 / max(1, img.width))
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    rgba = img.convert("RGBA")
    buf = CryptographicBuffer.create_from_byte_array(rgba.tobytes("raw", "BGRA"))
    sb = SoftwareBitmap.create_copy_from_buffer(buf, BitmapPixelFormat.BGRA8, rgba.width, rgba.height)
    res = await _engine.recognize_async(sb)
    out = []
    for line in res.lines:
        words = []
        for w in line.words:
            r = w.bounding_rect
            words.append((w.text, int(r.x / scale), int(r.y / scale), int(r.width / scale), int(r.height / scale)))
        if not words:
            continue
        x0 = min(w[1] for w in words)
        y0 = min(w[2] for w in words)
        x1 = max(w[1] + w[3] for w in words)
        y1 = max(w[2] + w[4] for w in words)
        out.append(OcrLine(line.text, x0, y0, x1 - x0, y1 - y0, words))
    return out


def _rapid_ocr(img: Image.Image) -> list[OcrLine]:
    import numpy as np
    from rapidocr_onnxruntime import RapidOCR

    res, _ = RapidOCR()(np.array(img))
    out = []
    for box, text, _conf in res or []:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        out.append(OcrLine(text, int(min(xs)), int(min(ys)), int(max(xs) - min(xs)), int(max(ys) - min(ys))))
    return out


async def ocr(img: Image.Image) -> list[OcrLine]:
    try:
        return await _windows_ocr(img)
    except Exception as e:  # noqa: BLE001
        log.warning("Windows OCR failed (%s) — using RapidOCR", e)
        return await asyncio.to_thread(_rapid_ocr, img)


async def read(bbox: tuple[int, int, int, int] | None = None, title: str = "") -> ScreenRead:
    t = time.perf_counter()
    img, origin = await asyncio.to_thread(capture, bbox)
    lines = await ocr(img)
    lines.sort(key=lambda l: (round(l.y / 12), l.x))   # reading order: rows, then left→right
    return ScreenRead(lines, origin, title, (time.perf_counter() - t) * 1000, img)


def find(read_: ScreenRead, target: str) -> tuple[int, int, str] | None:
    """Screen coordinates of the best text match for `target` (e.g. 'Settings')."""
    from rapidfuzz import fuzz

    tgt = target.lower().strip()
    best: tuple[float, int, int, str] | None = None
    for line in read_.lines:
        cands = [(line.text, line.x, line.y, line.w, line.h)] + list(line.words)
        for c in cands:
            text = c[0]
            s = fuzz.ratio(tgt, text.lower())
            if tgt in text.lower():
                s = max(s, 90 - abs(len(text) - len(tgt)))
            if best is None or s > best[0]:
                best = (s, read_.origin[0] + c[1] + c[3] // 2, read_.origin[1] + c[2] + c[4] // 2, text)
    if best and best[0] >= 70:
        return best[1], best[2], best[3]
    return None


# ---------------------------------------------------------------------- circle / select an area
def select_area(timeout: float = 30) -> tuple[int, int, int, int] | None:
    """Dim the screen and let the user drag a rectangle (separate process so it never fights the main GUI)."""
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
    try:
        out = subprocess.run([str(pyw), "-m", "nv.vision.snip"], capture_output=True, text=True, timeout=timeout,
                             cwd=str(Path(__file__).resolve().parents[2]))
    except subprocess.TimeoutExpired:
        return None
    parts = out.stdout.strip().split()
    if len(parts) != 4:
        return None
    x0, y0, x1, y1 = (int(float(p)) for p in parts)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    return x0, y0, x1, y1
