"""Real Windows checks (read-only by default) + mocked web search."""
from __future__ import annotations

import asyncio
from unittest import mock

import pytest

from nv.computer import apps, inputs, media, system
from nv.web import search


def test_system_status_real_numbers():
    st = system.system_status(0.1)
    assert 0 <= st["cpu_percent"] <= 100
    assert st["ram_total_gb"] > 1
    assert "disk_c_free_gb" in st


def test_volume_roundtrip():
    before = media.get_volume()
    after = media.set_volume(level=before["level"])
    assert after["level"] == before["level"]


def test_app_resolver():
    idx = apps.AppIndex()
    idx.ensure()
    assert idx.resolve("vs code").processes == ["Code.exe"]
    assert idx.resolve("chrome").name == "Google Chrome"
    assert idx.resolve("definitely not an app xyz") is None
    assert apps.close_risk_level(idx, "svchost") == "blocked"
    assert apps.close_risk_level(idx, "chrome") == "safe"
    assert apps.close_risk_level(idx, "weirdproc") == "confirm"


def test_key_combo_parsing():
    assert len(inputs.parse_combo("ctrl+shift+s")) == 3
    with pytest.raises(PermissionError):
        inputs.parse_combo("ctrl+alt+del")
    with pytest.raises(ValueError):
        inputs.parse_combo("ctrl+banana")


def test_screenshot(tmp_path):
    p = inputs.screenshot(tmp_path)
    assert p.exists() and p.stat().st_size > 1000


def test_search_with_sources_mocked():
    fake = [{"title": "STM32 motor control", "url": "https://www.st.com/x", "snippet": "FOC"}]
    with mock.patch.object(search, "_ddg_text", return_value=fake), \
         mock.patch.object(search, "fetch_text", new=mock.AsyncMock(return_value="page text")):
        rows = asyncio.run(search.search("stm32", 5, 1))
    assert rows[0]["site"] == "st.com" and rows[0]["content"] == "page text"


def test_open_url_rejects_non_http():
    with pytest.raises(ValueError):
        search.open_url("file:///C:/Windows/System32")


@pytest.mark.desktop
def test_open_and_close_calculator():
    """Only runs when the app isn't already open, so it never touches the user's own windows."""
    idx = apps.AppIndex()
    if apps.is_running(idx.resolve("calculator")):
        pytest.skip("Calculator already open — not touching the user's window")
    ok, msg, _ = asyncio.run(apps.open_app(idx, "calculator"))
    assert ok
    import time
    time.sleep(1.5)
    ok, msg = asyncio.run(apps.close_app(idx, "calculator"))
    assert ok, msg
