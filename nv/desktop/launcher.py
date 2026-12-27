"""N-V desktop app: starts N-V Core (server + voice) and shows the dashboard in a native window with a tray icon.

    python -m nv              # runs silently in the background (tray icon). Dashboard/face open only on request:
                              #   "Envy, open your dashboard" / "Envy, show your face" / tray menu
    python -m nv --show       # also open the dashboard immediately
    python -m nv --no-window  # no native window; on request the dashboard opens in your browser
    python -m nv --no-voice   # no microphone/TTS
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading
import time
import webbrowser

import httpx

from ..config import settings, setup_logging
from ..server.app import create_app, ui_token

log = logging.getLogger("nv.desktop")


def _run_server(app, host: str, port: int) -> None:
    import os

    import uvicorn

    from ..server.net import bind_addresses, make_sockets

    try:
        lan = settings.get("server.lan", True)
        addrs = bind_addresses(include_lan=lan)
        socks = make_sockets(addrs, port)
        log.info("N-V Core listening on %s (port %d)", [s.getsockname()[0] for s in socks], port)
        # log_config=None → uvicorn's errors (e.g. "Application startup failed") go to data/logs/nv.log, not nowhere
        config = uvicorn.Config(app, host=host, port=port, log_level="warning", ws_ping_interval=20,
                                ws_ping_timeout=20, log_config=None)
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None  # type: ignore[assignment]  (not main thread)
        _run_server.server = server  # type: ignore[attr-defined]
        server.run(sockets=socks or None)
        if not getattr(_run_server, "stopping", False):
            log.error("N-V Core server stopped unexpectedly — exiting so the supervisor restarts N-V")
            os._exit(5)
    except Exception:  # noqa: BLE001
        log.exception("N-V Core server crashed — exiting so the supervisor restarts N-V")
        os._exit(5)


def _tray_image():
    from PIL import Image, ImageDraw, ImageFilter

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    glow = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((6, 6, 58, 58), fill=(139, 92, 246, 200))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(4)))
    d = ImageDraw.Draw(img)
    d.ellipse((14, 14, 50, 50), fill=(124, 92, 246, 255))
    d.ellipse((20, 18, 36, 32), fill=(225, 214, 255, 255))
    return img


def main() -> int:
    p = argparse.ArgumentParser(prog="nv")
    p.add_argument("--no-window", action="store_true")
    p.add_argument("--show", action="store_true", help="open the dashboard at start")
    p.add_argument("--no-voice", action="store_true")
    p.add_argument("--port", type=int, default=settings.get("server.port", 8765))
    a = p.parse_args()
    setup_logging()
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:  # noqa: BLE001
            pass

    port = a.port
    base = f"http://127.0.0.1:{port}"
    try:
        if httpx.get(base + "/api/health", timeout=1).status_code == 200:
            log.info("N-V Core already running")
            if a.show:
                webbrowser.open(f"{base}/?token={ui_token()}")
            return 0
    except httpx.HTTPError:
        pass

    app = create_app(with_voice=not a.no_voice)
    threading.Thread(target=_run_server, args=(app, "127.0.0.1", port), daemon=True, name="core").start()
    up = False
    deadline = time.time() + 240          # loading Whisper/Piper/the model can take a while after a cold boot
    with httpx.Client(timeout=1) as client:
        while time.time() < deadline:
            try:
                if client.get(base + "/api/health").status_code == 200:
                    up = True
                    break
            except httpx.HTTPError:
                time.sleep(0.5)
    if not up:
        log.error("N-V Core did not come up within 4 minutes — exiting so the supervisor retries")
        return 4
    url = f"{base}/?token={ui_token()}"
    hub = app.state.hub
    tray = _start_tray(url, hub)
    log.info("dashboard: %s", base)
    if a.no_window:
        if a.show:
            webbrowser.open(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    else:
        _window(url, tray, hub, a.show)
    srv = getattr(_run_server, "server", None)
    if srv:
        _run_server.stopping = True  # type: ignore[attr-defined]
        srv.should_exit = True
        time.sleep(1.5)
    return 0


def _start_tray(url: str, hub):
    try:
        import pystray

        def talk(icon, item):
            if hub.voice:
                hub.voice.trigger_listen()

        def toggle_mute(icon, item):
            if hub.voice:
                hub.voice.muted = not hub.voice.muted

        def show(icon, item):
            hub.show_ui("dashboard")

        def show_face(icon, item):
            hub.show_ui("face")

        def quit_(icon, item):
            icon.stop()
            _window.quitting = True  # type: ignore[attr-defined]
            w = getattr(_window, "win", None)
            if w is not None:
                w.destroy()
            else:
                import os
                os._exit(0)

        menu = pystray.Menu(
            pystray.MenuItem("Open dashboard", show, default=True),
            pystray.MenuItem("Show face", show_face),
            pystray.MenuItem("Talk (Ctrl+Alt+N)", talk),
            pystray.MenuItem("Mute microphone", toggle_mute, checked=lambda i: bool(hub.voice and hub.voice.muted)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit N-V", quit_),
        )
        icon = pystray.Icon("N-V", _tray_image(), "N-V", menu)
        icon.run_detached()
        return icon
    except Exception as e:  # noqa: BLE001
        log.warning("tray unavailable: %s", e)
        return None


class _WindowController:
    """Lets voice commands / the tray show and hide the native window (thread-safe pywebview calls)."""

    SIZES = {"dashboard": (1380, 860), "face": (440, 560)}

    def __init__(self, win):
        self.win = win

    def show(self, view: str = "dashboard") -> None:
        w, h = self.SIZES.get(view, self.SIZES["dashboard"])
        try:
            self.win.evaluate_js(f"window.setView && window.setView({view!r})")
            self.win.resize(w, h)
            self.win.show()
            self.win.restore()
            self.win.on_top = True
            self.win.on_top = False
        except Exception as e:  # noqa: BLE001
            log.warning("show window failed: %s", e)

    def hide(self) -> None:
        try:
            self.win.hide()
        except Exception as e:  # noqa: BLE001
            log.warning("hide window failed: %s", e)


def _window(url: str, tray, hub, show: bool) -> None:
    import webview

    # Created hidden: N-V lives in the tray until the user asks for the dashboard or her face.
    win = webview.create_window("N-V", url, width=1380, height=860, min_size=(360, 420), background_color="#05060B",
                                hidden=not show)
    _window.win = win  # type: ignore[attr-defined]
    hub.ui_controller = _WindowController(win)

    def on_closing():
        # closing the window hides it to the tray instead of quitting (when a tray exists)
        if tray is not None and not getattr(_window, "quitting", False):
            win.hide()
            return False
        return True

    win.events.closing += on_closing
    webview.start(gui="edgechromium", private_mode=False, storage_path=str(__import__("nv.config", fromlist=["DATA_DIR"]).DATA_DIR / "webview"))
    if tray is not None:
        tray.stop()


if __name__ == "__main__":
    sys.exit(main())
