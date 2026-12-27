"""Fast intent router: deterministic command → tool mapping (no LLM)."""
import pytest

from nv.core.fastpath import FastPath

fp = FastPath(app_exists=lambda n: n.lower() in {"chrome", "spotify", "vs code", "notepad"})


@pytest.mark.parametrize("text,expected", [
    ("pause the music", [("control_media", {"action": "pause"})]),
    ("Okay, play it.", [("play_music", {})]),
    ("Hey Envy, next song", [("control_media", {"action": "next"})]),
    ("volume to 40", [("set_volume", {"level": 40})]),
    ("set the volume to fifty percent", [("set_volume", {"level": 50})]),
    ("mute", [("set_volume", {"mute": True})]),
    ("open chrome please", [("open_application", {"application": "chrome"})]),
    ("close spotify", [("close_application", {"application": "spotify"})]),
    ("what's the status?", [("get_system_status", {})]),
    ("play riptide", [("play_music", {"query": "riptide"})]),
])
def test_matches(text, expected):
    assert fp.match(text) == expected


@pytest.mark.parametrize("text", [
    "open chrome and search cats",       # multi-step → LLM
    "open blender",                      # unknown app → LLM decides
    "who is the president of america",   # knowledge → LLM + search
    "actually open it again",            # pronoun → needs context → LLM
    "call mom",                          # phone → LLM routes to the phone
])
def test_falls_through(text):
    assert fp.match(text) is None
