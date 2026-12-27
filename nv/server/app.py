"""N-V Core server: FastAPI + WebSocket hub.

/            dashboard (static HTML, served to localhost only)
/ws/ui       dashboard socket (local UI token)
/ws/device   phone/devices socket (pairing → per-device token) — Phase 5
Binds only to 127.0.0.1 (+ LAN/Tailscale interfaces for devices, Phase 5). Never 0.0.0.0.
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import psutil
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..config import DATA_DIR, MODELS_DIR, ROOT
from ..core.app import NVApp, build
from .net import bind_addresses, is_allowed_client, tailscale_ip

log = logging.getLogger("nv.server")
WEB_DIR = Path(__file__).resolve().parents[1] / "desktop" / "web"
TOKEN_FILE = DATA_DIR / "ui_token"

# Settings the dashboard may change (whitelist).
EDITABLE = {
    "brain.model": str, "brain.expert_model": str, "brain.temperature": float, "brain.direct_action_replies": bool,
    "assistant.user_title": str, "assistant.boss_probability": float,
    "tts.voice_model": str, "tts.length_scale": float, "tts.speak_typed": bool,
    "voice.vad_threshold": float, "voice.silence_ms": int, "voice.barge_in": bool,
    "voice.always_listen": bool, "voice.followup_s": int, "ui.avatar": str,
    "voice.speaker_id": bool, "voice.speaker_threshold": float,
    "camera.presence": bool, "camera.lock_when_away": bool,
    "wakeword.threshold": float, "wakeword.transcript_wake": bool, "wakeword.enabled": bool,
    "proactive.enabled": bool, "proactive.min_interval_s": int,
    "proactive.battery_low.enabled": bool, "proactive.battery_low.threshold": int,
    "proactive.process_finished.enabled": bool, "proactive.download_finished.enabled": bool,
    "proactive.reminders.enabled": bool, "proactive.device_presence.enabled": bool,
    "proactive.morning_summary.enabled": bool, "proactive.morning_summary.time": str,
    "proactive.evening_summary.enabled": bool, "proactive.evening_summary.time": str,
    "memory.enabled": bool, "vision.vision_model": str,
}
FORWARD_EVENTS = {"state", "user_message", "assistant_delta", "assistant_message", "tool_call", "tool_result",
                  "confirm_request", "confirm_resolved", "transcript", "audio_level", "voice_metrics", "warning",
                  "proactive", "device_status", "mic", "memory_changed", "settings_changed", "log", "asleep"}


def ui_token() -> str:
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text().strip()
    tok = secrets.token_urlsafe(24)
    TOKEN_FILE.write_text(tok)
    return tok


class Hub:
    def __init__(self, nv: NVApp, with_voice: bool):
        self.nv = nv
        self.with_voice = with_voice
        self.ui_clients: set[WebSocket] = set()
        self.voice = None
        self._gpu_cache: tuple[float, dict] = (0, {})
        self.ui_controller = None   # set by the desktop launcher (native window); else falls back to the browser
        self.ui_url = ""

    # ------------------------------------------------------------------ dashboard / face visibility (on request only)
    def show_ui(self, view: str = "dashboard") -> None:
        if self.ui_controller is not None:
            self.ui_controller.show(view)
        else:
            import webbrowser
            webbrowser.open(self.ui_url + ("#face" if view == "face" else ""))
        asyncio.ensure_future(self.broadcast({"type": "ui_view", "view": view}))

    def hide_ui(self) -> None:
        if self.ui_controller is not None:
            self.ui_controller.hide()

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        ok, msg = await self.nv.start()
        log.info(msg)
        if not ok:
            self.nv.bus.publish("warning", text=msg, kind="brain")
        if self.with_voice:
            try:
                from ..voice.pipeline import VoiceService
                self.voice = await asyncio.to_thread(VoiceService, self.nv, asyncio.get_running_loop())
                self.nv.services["voice"] = self.voice  # used by dictation / enrollment tools
                self.voice.start()
            except Exception as e:  # noqa: BLE001
                log.exception("voice failed to start")
                self.nv.bus.publish("warning", text=f"Voice is offline: {e}", kind="voice")
        asyncio.create_task(self._metrics_loop())
        self._setup_presence()
        devices = self.nv.services.get("devices")
        if devices:
            port = self.nv.settings.get("server.port", 8765)
            devices.core_urls = [f"ws://{ip}:{port}" for ip in bind_addresses() if ip != "127.0.0.1"] + \
                                [f"ws://127.0.0.1:{port}"]
            asyncio.create_task(devices.watchdog())

    async def stop(self) -> None:
        if self.voice:
            self.voice.stop()
        await self.nv.stop()

    def _setup_presence(self) -> None:
        from ..vision.camera import Presence
        s = self.nv.settings
        loop = asyncio.get_running_loop()

        def on_return(away_s: float) -> None:
            mins = int(away_s // 60)
            msg = f"Welcome back, {s.get('assistant.user_title', 'Boss')}." + (f" You were away {mins} minutes." if mins >= 5 else "")
            self.nv.bus.publish("proactive", text=msg, kind="presence")
            if self.voice and not self.nv.orchestrator.asleep:
                self.voice.speak(msg)

        def on_away() -> None:
            if s.get("camera.lock_when_away", False):
                from ..computer import system
                system.lock()
                self.nv.bus.publish("proactive", text="You walked away, so I locked the laptop.", kind="presence")

        p = Presence(on_return, on_away, away_after_s=s.get("camera.away_after_s", 180))
        self.nv.services["presence"] = p
        if s.get("camera.presence", False):
            p.start()
        _ = loop

    # ------------------------------------------------------------------ metrics
    def _gpu(self) -> dict:
        t, cached = self._gpu_cache
        if time.time() - t < 10:
            return cached
        info = {}
        try:
            import subprocess
            out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                                  "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3,
                                 creationflags=subprocess.CREATE_NO_WINDOW).stdout.strip().split(", ")
            info = {"gpu_name": out[0], "vram_used_mb": int(out[1]), "vram_total_mb": int(out[2]), "gpu_util": int(out[3])}
        except Exception:  # noqa: BLE001
            pass
        self._gpu_cache = (time.time(), info)
        return info

    def metrics(self) -> dict:
        vm = psutil.virtual_memory()
        m: dict[str, Any] = {"cpu": psutil.cpu_percent(None), "ram": vm.percent,
                             "ram_used_gb": round(vm.used / 1e9, 1), "ram_total_gb": round(vm.total / 1e9, 1),
                             "nv_cpu": round(psutil.Process().cpu_percent(None) / psutil.cpu_count(), 1)}
        bat = psutil.sensors_battery()
        if bat:
            m.update(battery=round(bat.percent), plugged=bool(bat.power_plugged))
        m.update(self._gpu())
        return m

    async def _metrics_loop(self) -> None:
        psutil.cpu_percent(None)
        while True:
            await asyncio.sleep(2)
            if self.ui_clients:
                m = await asyncio.to_thread(self.metrics)
                await self.broadcast({"type": "metrics", **m})

    # ------------------------------------------------------------------ UI socket
    async def broadcast(self, msg: dict) -> None:
        data = json.dumps(msg, default=str)
        for ws in list(self.ui_clients):
            try:
                await ws.send_text(data)
            except Exception:  # noqa: BLE001
                self.ui_clients.discard(ws)

    def snapshot(self) -> dict:
        s = self.nv.settings
        voices = sorted(str(p.relative_to(ROOT)).replace("\\", "/") for p in (MODELS_DIR / "piper").glob("*.onnx"))
        devices = self.nv.services.get("devices")
        memory = self.nv.services.get("memory")
        return {
            "type": "hello",
            "settings": {k: s.get(k) for k in EDITABLE},
            "voices": voices,
            "models": sorted(self.nv.orchestrator.expert_available),
            "tools": [{"name": t.name, "risk": t.risk.value, "device": t.device, "category": t.category}
                      for t in self.nv.registry.all()],
            "history": [e for e in self.nv.bus.history if e["type"] in
                        ("user_message", "assistant_message", "tool_call", "tool_result", "warning", "proactive")][-80:],
            "state": "idle",
            "voice": bool(self.voice),
            "mic": getattr(self.voice, "mic_label", None),
            "devices": devices.snapshot() if devices else [{"id": "laptop", "name": "Laptop", "kind": "windows",
                                                            "online": True}, {"id": "phone", "name": "Phone",
                                                            "kind": "android", "online": False, "paired": False}],
            "memory_enabled": memory is not None,
            "pending": self.nv.orchestrator.confirm.pending.prompt if self.nv.orchestrator.confirm.has_pending() else None,
            "name": s.get("assistant.name", "N-V"),
        }

    async def handle_ui(self, ws: WebSocket, msg: dict) -> None:
        t = msg.get("type")
        orch = self.nv.orchestrator
        if t == "say":
            text = (msg.get("text") or "").strip()
            if text:
                if self.voice and self.nv.settings.get("tts.speak_typed", True):
                    asyncio.create_task(self.voice.handle_command(text))
                else:
                    asyncio.create_task(orch.ask(text))
        elif t == "mic":
            if self.voice:
                self.voice.trigger_listen()
            else:
                await ws.send_text(json.dumps({"type": "warning", "text": "Voice is offline.", "kind": "voice"}))
        elif t == "stop":
            orch.cancel_event.set()
            if self.voice:
                self.voice.tts.stop()
        elif t == "confirm":
            text = "yes" if msg.get("approved") else "no"
            if self.voice:
                asyncio.create_task(self.voice.handle_command(text))
            else:
                asyncio.create_task(orch.ask(text))
        elif t == "set_setting":
            await self.set_setting(msg.get("path"), msg.get("value"))
        elif t == "memory_list":
            mem = self.nv.services.get("memory")
            items = await mem.list(msg.get("query")) if mem else []
            await ws.send_text(json.dumps({"type": "memory_list", "items": items}, default=str))
        elif t == "memory_delete":
            mem = self.nv.services.get("memory")
            if mem:
                await mem.delete(msg.get("id"))
                await ws.send_text(json.dumps({"type": "memory_list", "items": await mem.list()}, default=str))
        elif t == "pair_start":
            devices = self.nv.services.get("devices")
            if devices:
                await ws.send_text(json.dumps({"type": "pairing", **devices.new_pairing()}))
            else:
                await ws.send_text(json.dumps({"type": "warning", "text": "Device pairing arrives in Phase 5."}))
        elif t == "clear_conversation":
            orch.conversation.clear()
        elif t == "ui_hide":
            self.hide_ui()
        elif t == "ui_show":
            self.show_ui(msg.get("view", "dashboard"))

    async def set_setting(self, path: str | None, value: Any) -> None:
        if path not in EDITABLE:
            return
        try:
            value = EDITABLE[path](value) if not (EDITABLE[path] is bool and isinstance(value, str)) else value == "true"
        except (TypeError, ValueError):
            return
        s = self.nv.settings
        s.set(path, value)
        # apply live where possible
        if path == "brain.model" and hasattr(self.nv.provider, "model"):
            self.nv.provider.model = value  # type: ignore[attr-defined]
            asyncio.create_task(self.nv.provider.warmup())
        if self.voice:
            v = self.voice
            if path == "tts.length_scale":
                v.tts.cfg.length_scale = value
            elif path == "voice.vad_threshold":
                v.vad_threshold = value
            elif path == "voice.silence_ms":
                v.silence_frames = max(3, int(value / 80))
            elif path == "voice.barge_in":
                v.barge_in = value
            elif path == "voice.always_listen":
                v.always_listen = value
            elif path == "voice.followup_s":
                v.followup_s = value
            elif path == "wakeword.threshold" and v.wake is not None:
                v.wake.threshold = value
            elif path == "wakeword.transcript_wake":
                v.transcript_wake = value
            elif path == "tts.voice_model":
                asyncio.create_task(asyncio.to_thread(self._swap_voice, value))
        self.nv.bus.publish("settings_changed", path=path, value=value)

    def _swap_voice(self, rel: str) -> None:
        from ..config import resolve_path
        from ..tts.piper_tts import PiperTTS
        t = self.nv.settings.section("tts")
        old = self.voice.tts
        new = PiperTTS(str(resolve_path(rel)), t.get("length_scale", 0.85), t.get("sentence_silence", 0.06),
                       t.get("volume", 1.0))
        new.on_state, new.on_level = old.on_state, old.on_level
        old.stop()
        self.voice.tts = new
        new.say("Voice switched. How do I sound?")
        new.end_utterance()


def _register_ui_tools(nv: NVApp, hub: Hub) -> None:
    from ..tools.base import Tool, ToolResult, obj

    async def open_dashboard(view: str = "dashboard") -> ToolResult:
        hub.show_ui(view)
        return ToolResult(True, f"{view} shown", say="Here I am." if view == "face" else "Dashboard's up.")

    async def close_dashboard() -> ToolResult:
        hub.hide_ui()
        return ToolResult(True, "dashboard hidden", say="Tucked away.")

    nv.registry.register(Tool(
        "open_dashboard", "Show N-V's own dashboard window, or just her face (view='face'). Only when the user asks.",
        obj({"view": {"type": "string", "enum": ["dashboard", "face"]}}), open_dashboard, category="ui", direct_reply=True))
    nv.registry.register(Tool("close_dashboard", "Hide N-V's dashboard/face window.", obj({}), close_dashboard,
                              category="ui", direct_reply=True))


def create_app(with_voice: bool = True, provider=None) -> FastAPI:
    nv = build(provider=provider)
    hub = Hub(nv, with_voice)
    token = ui_token()
    hub.ui_url = f"http://127.0.0.1:{nv.settings.get('server.port', 8765)}/?token={token}"
    _register_ui_tools(nv, hub)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        loop = asyncio.get_running_loop()
        nv.bus.bind_loop(loop)
        nv.bus.subscribe(lambda ev: asyncio.ensure_future(hub.broadcast(ev)) if ev["type"] in FORWARD_EVENTS and hub.ui_clients else None)
        await hub.start()
        yield
        await hub.stop()

    app = FastAPI(title="N-V Core", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.hub = hub

    def _local(req_client) -> bool:
        return req_client is not None and req_client.host in ("127.0.0.1", "::1")

    @app.get("/")
    async def index():
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.middleware("http")
    async def no_cache_static(request, call_next):
        resp = await call_next(request)
        if request.url.path.startswith("/static"):
            resp.headers["Cache-Control"] = "no-store"  # dashboard updates show up without stale WebView2 caches
        return resp

    @app.get("/api/health")
    async def health():
        return {"ok": True, "name": "N-V", "voice": bool(hub.voice)}

    @app.websocket("/ws/ui")
    async def ws_ui(ws: WebSocket):
        if not _local(ws.client) or ws.query_params.get("token") != token:
            await ws.close(code=4401)
            return
        await ws.accept()
        hub.ui_clients.add(ws)
        try:
            await ws.send_text(json.dumps(hub.snapshot(), default=str))
            await ws.send_text(json.dumps({"type": "metrics", **(await asyncio.to_thread(hub.metrics))}))
            while True:
                msg = json.loads(await ws.receive_text())
                await hub.handle_ui(ws, msg)
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            log.exception("ui socket error")
        finally:
            hub.ui_clients.discard(ws)

    # ------------------------------------------------------------------ devices (phone)
    @app.websocket("/ws/device")
    async def ws_device(ws: WebSocket):
        reg = nv.services.get("devices")
        host = ws.client.host if ws.client else None
        if reg is None or not is_allowed_client(host):
            await ws.close(code=4403)
            return
        await ws.accept()
        dev = None
        try:
            first = json.loads(await asyncio.wait_for(ws.receive_text(), 15))
            if first.get("type") == "pair":
                res = reg.pair(str(first.get("code", "")), first.get("name", "Phone"), first.get("kind", "android"))
                if not res:
                    await ws.send_text(json.dumps({"type": "pair_failed", "reason": "That code is wrong or expired."}))
                    await ws.close(code=4401)
                    return
                dev_id, tok = res
                await ws.send_text(json.dumps({"type": "paired", "device_id": dev_id, "token": tok}))
                dev = reg.devices[dev_id]
            elif first.get("type") == "hello":
                dev = reg.authenticate(first.get("device_id", ""), first.get("token", ""))
                if dev is None:
                    await ws.send_text(json.dumps({"type": "auth_failed", "reason": "Unknown device — pair again."}))
                    await ws.close(code=4401)
                    return
            else:
                await ws.close(code=4400)
                return
            reg.connected(dev, ws, host)
            reg.heartbeat(dev, first.get("info", {}))
            await ws.send_text(json.dumps({"type": "welcome", "name": nv.settings.get("assistant.name", "N-V"),
                                           "title": nv.settings.get("assistant.user_title", "Boss"),
                                           "heartbeat_s": nv.settings.get("server.heartbeat_s", 15)}))
            while True:
                msg = json.loads(await ws.receive_text())
                t = msg.get("type")
                if t == "ping":
                    reg.heartbeat(dev, msg)
                    await ws.send_text(json.dumps({"type": "pong", "ts": time.time()}))
                elif t == "result":
                    reg.resolve_result(msg)
                elif t == "say":
                    asyncio.create_task(_phone_turn(ws, msg.get("text", ""), msg.get("speak", True)))
                elif t == "audio":
                    asyncio.create_task(_phone_audio(ws, msg))
                elif t == "vocab":
                    # contact names from the phone → bias Whisper toward the real spellings (stays on this laptop)
                    names = [str(n)[:40] for n in (msg.get("names") or [])][:80]
                    hub.phone_vocab = names
                    if hub.voice is not None:
                        hub.voice.refresh_vocabulary(names)
                    log.info("phone shared %d contact names for speech recognition", len(names))
                elif t == "confirm":
                    asyncio.create_task(_phone_turn(ws, "yes" if msg.get("approved") else "no", True))
        except (WebSocketDisconnect, asyncio.TimeoutError):
            pass
        except Exception:  # noqa: BLE001
            log.exception("device socket error")
        finally:
            if dev is not None and dev.ws is ws:
                reg.disconnected(dev)

    async def _phone_audio(ws: WebSocket, msg: dict) -> None:
        """Phone mic audio (16 kHz mono int16, base64) → the same STT as the laptop → normal phone turn."""
        import base64

        import numpy as np

        voice = hub.voice
        if voice is None:
            await ws.send_text(json.dumps({"type": "heard", "text": "", "error": "Speech engine is off on the laptop."}))
            return
        pcm = np.frombuffer(base64.b64decode(msg.get("pcm_b64", "")), dtype=np.int16)
        audio = pcm.astype(np.float32) / 32768.0
        mode = msg.get("mode", "command")        # "wake" = always-on listening (needs "Hey Envy"), "command" = mic button
        if nv.orchestrator.asleep and mode == "command" and not msg.get("button"):
            mode = "wake"                         # offline: follow-up windows don't count, only "Hey Envy" or the button
        tr = await asyncio.to_thread(voice.stt.transcribe_ex, audio, 1 if mode == "wake" else None)
        log.info("phone STT [%s] %.0fms (%.1fs, conf %.2f): %r", mode, tr.ms, len(audio) / 16000, tr.confidence, tr.text)
        from ..voice.wake import strip_wake
        spk = nv.services.get("speaker")
        enr = nv.services.get("enrollment")
        if enr and enr["active"] and enr["device"] == "phone" and spk is not None and mode == "command":
            if len(audio) < 16000:
                await _send_speech(ws, "That was a bit short. Say the whole line again.")
            else:
                await asyncio.to_thread(spk.add_sample, audio)
                enr["remaining"].pop(0)
                if enr["remaining"]:
                    await _send_speech(ws, f"Got it. Next: {enr['remaining'][0]}")
                else:
                    enr["active"] = False
                    await _send_speech(ws, "Perfect, I know your voice now. I'll only take commands from you.")
                    return
            await ws.send_text(json.dumps({"type": "listen"}))
            return
        voice_triggered = mode == "command" or strip_wake(tr.text)[0]
        if spk is not None and spk.enrolled and not msg.get("button") and voice_triggered \
                and nv.settings.get("voice.speaker_id", True):
            ok, score = await asyncio.to_thread(spk.verify, audio)
            if not ok:
                log.info("phone: not the owner's voice (%.2f) — ignoring %r", score, tr.text)
                return
        dd = nv.services.get("voice_dedupe")
        if dd is not None and dd.is_echo(tr.text) and not msg.get("button"):
            log.info("phone heard N-V's own voice — ignored: %r", tr.text)
            return
        woke, rest = strip_wake(tr.text)
        if mode == "wake":
            if not woke:
                return                            # not for N-V — ignore silently, like the laptop
            if dd is not None and not dd.claim(tr.text, "phone"):
                log.info("laptop already handled %r — phone stays quiet", tr.text)
                return
            if not rest:
                await _send_speech(ws, f"Yes, {nv.settings.get('assistant.user_title', 'Boss')}?")
                await ws.send_text(json.dumps({"type": "listen"}))
                return
        text = (rest if woke and rest else tr.text).strip()
        await ws.send_text(json.dumps({"type": "heard", "text": text, "confidence": round(tr.confidence, 2)}))
        if not text:
            await _send_speech(ws, "Sorry, I didn't catch that.")
            return
        from ..ai.prompts import looks_like_command
        if tr.confidence < nv.settings.get("voice.min_confidence", -0.85) and looks_like_command(text):
            await _send_speech(ws, f"Sorry, did you say: {text}? Say it again.", reply_text=f"Did you say: {text}?")
            return
        await _phone_turn(ws, text, True)

    async def _send_speech(ws: WebSocket, text: str, reply_text: str | None = None) -> None:
        """Speak on the phone with N-V's own Piper voice (same as the laptop)."""
        import base64

        voice = hub.voice
        payload = {"type": "reply", "text": reply_text or text, "speak": True}
        if voice is not None:
            try:
                from ..core.speech import clean_for_speech
                pcm = await asyncio.to_thread(voice.tts.synthesize, clean_for_speech(text) or text)
                payload.update(audio_b64=base64.b64encode(pcm.tobytes()).decode(), sr=voice.tts.sr)
            except Exception:  # noqa: BLE001
                log.exception("phone TTS failed")
        await ws.send_text(json.dumps(payload))

    async def _phone_turn(ws: WebSocket, text: str, speak: bool) -> None:
        """A request spoken/typed on the phone → orchestrator (origin=phone) → streamed reply back to the phone."""
        text = (text or "").strip()
        if not text:
            return
        try:
            await ws.send_text(json.dumps({"type": "state", "state": "thinking"}))
            async for ev in nv.orchestrator.run_turn(text, origin="phone"):
                if ev["type"] == "delta":
                    await ws.send_text(json.dumps({"type": "reply_delta", "text": ev["text"]}))
                elif ev["type"] == "final":
                    r = ev["reply"]
                    payload = {"type": "reply", "text": r.text, "speak": speak, "pending": bool(r.pending_confirmation),
                               "sources": r.sources[:5]}
                    enr = nv.services.get("enrollment")
                    if enr and enr["active"] and enr["device"] == "phone":
                        payload["listen_after"] = True      # phone opens its mic for the first enrollment phrase
                    if speak and hub.voice is not None:
                        # same Piper voice as the laptop, synthesized here and played by the phone
                        import base64

                        from ..core.speech import clean_for_speech
                        try:
                            pcm = await asyncio.to_thread(hub.voice.tts.synthesize, clean_for_speech(r.text) or r.text)
                            payload.update(audio_b64=base64.b64encode(pcm.tobytes()).decode(), sr=hub.voice.tts.sr)
                        except Exception:  # noqa: BLE001
                            log.exception("phone TTS failed")
                    await ws.send_text(json.dumps(payload, default=str))
            await ws.send_text(json.dumps({"type": "state", "state": "idle"}))
        except Exception:  # noqa: BLE001
            log.exception("phone turn failed")

    # ------------------------------------------------------------------ phone core models (LAN, paired devices only)
    PHONE_MODELS = MODELS_DIR / "phone"
    _SKIP_MODEL = ("test_wavs", "README", "LICENSE", "MODEL_CARD", ".tar.bz2", "keywords_raw.txt")

    def _phone_model_files() -> list[dict]:
        out = []
        for p in sorted(PHONE_MODELS.rglob("*")):
            rel = p.relative_to(PHONE_MODELS).as_posix()
            if not p.is_file() or any(s in rel for s in _SKIP_MODEL):
                continue
            if rel.endswith(".onnx") and "kws" in rel and ".int8." not in rel:
                continue                       # phone uses the int8 keyword-spotter only
            out.append({"path": rel, "size": p.stat().st_size})
        return out

    def _device_ok(req) -> bool:
        reg = nv.services.get("devices")
        host = req.client.host if req.client else None
        return bool(reg and is_allowed_client(host) and
                    reg.authenticate(req.headers.get("x-nv-device", ""), req.headers.get("x-nv-token", "")))

    @app.get("/phone/models/manifest")
    async def phone_manifest(request: Request):
        if not _device_ok(request):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        return {"files": _phone_model_files()}

    @app.get("/phone/models/{rel:path}")
    async def phone_model(rel: str, request: Request):
        if not _device_ok(request):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        p = (PHONE_MODELS / rel).resolve()
        if PHONE_MODELS.resolve() not in p.parents or not p.is_file():
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(p)

    APK = ROOT / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"

    def _apk_version() -> int:
        import re as _re
        g = (ROOT / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
        m = _re.search(r"versionCode = (\d+)", g)
        return int(m.group(1)) if m and APK.exists() else 0

    @app.get("/phone/app/latest")
    async def phone_app_latest(request: Request):
        if not _device_ok(request):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        return {"version_code": _apk_version()}

    @app.get("/phone/app/apk")
    async def phone_app_apk(request: Request):
        if not _device_ok(request) or not APK.exists():
            return JSONResponse({"error": "forbidden"}, status_code=403)
        return FileResponse(APK, media_type="application/vnd.android.package-archive", filename="nv.apk")

    @app.get("/api/network")
    async def network():
        return {"bind": bind_addresses(), "tailscale": tailscale_ip(), "port": nv.settings.get("server.port", 8765)}

    @app.middleware("http")
    async def local_only(request, call_next):
        # the dashboard + API are for this laptop only; LAN devices may only use /ws/device and /api/health
        host = request.client.host if request.client else None
        if host not in ("127.0.0.1", "::1") and not request.url.path.startswith(("/api/health", "/phone/models/", "/phone/app/")):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(Exception)
    async def err(_req, exc):  # pragma: no cover
        log.exception("unhandled: %s", exc)
        return JSONResponse({"error": str(exc)}, status_code=500)

    return app
