"""Media keys and master volume (pycaw via the thread-safe COM helper)."""
from __future__ import annotations

import ctypes

from . import com

VK = {
    "play_pause": 0xB3, "play": 0xB3, "pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2,
    "mute": 0xAD, "volume_up": 0xAF, "volume_down": 0xAE,
}
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x1, 0x2


def tap_vk(vk: int) -> None:
    ctypes.windll.user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY, 0)
    ctypes.windll.user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)


def media(action: str) -> None:
    tap_vk(VK[action])


def get_volume() -> dict:
    return com.speaker_state()


def set_volume(level: int | None = None, change: int | None = None, mute: bool | None = None) -> dict:
    return com.set_speaker(level, change, mute)
