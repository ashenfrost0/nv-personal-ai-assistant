"""Builds the N-V runtime: settings → provider → tools → orchestrator. Shared by CLI, server, desktop."""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from ..ai import create_provider
from ..ai.base import LLMProvider
from ..config import Settings, settings as default_settings
from ..tools.registry import ToolRegistry
from .events import EventBus, bus as default_bus
from .orchestrator import Orchestrator

log = logging.getLogger("nv.app")


@dataclass
class NVApp:
    settings: Settings
    bus: EventBus
    provider: LLMProvider
    registry: ToolRegistry
    orchestrator: Orchestrator
    services: dict[str, Any] = field(default_factory=dict)

    async def start(self, warmup: bool = True) -> tuple[bool, str]:
        self.bus.bind_loop(asyncio.get_running_loop())
        # pre-import heavy optional libs + refresh the app index off the event loop
        asyncio.get_running_loop().run_in_executor(None, _prewarm, self)
        ok, msg = await self.provider.health()
        if ok and hasattr(self.provider, "installed_models"):
            try:
                self.orchestrator.expert_available = set(await self.provider.installed_models())  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                pass
        if ok and warmup:
            await self.provider.warmup()
        return ok, msg

    async def stop(self) -> None:
        await self.provider.aclose()


def _prewarm(n: "NVApp") -> None:
    try:
        import trafilatura  # noqa: F401

        from ..web.search import prewarm
        prewarm()
        idx = n.services.get("app_index")
        if idx:
            idx.ensure()
    except Exception:  # noqa: BLE001
        log.exception("prewarm failed")


def build(settings: Settings | None = None, bus: EventBus | None = None, provider: LLMProvider | None = None) -> NVApp:
    settings = settings or default_settings
    bus = bus or default_bus
    provider = provider or create_provider(settings)
    registry = ToolRegistry()

    from ..computer.apps import AppIndex
    from ..computer.tools import build_tools as computer_tools
    from ..web.tools import build_tools as web_tools

    index = AppIndex()
    services: dict[str, Any] = {"app_index": index}
    registry.register_all(computer_tools(settings, index, services))
    registry.register_all(web_tools(settings))
    from ..computer.control import build_tools as control_tools
    from ..computer.files import build_tools as file_tools
    from ..config import load_aliases
    registry.register_all(control_tools(index))
    registry.register_all(file_tools(load_aliases()))
    from ..vision.tools import build_tools as vision_tools
    services["vision_state"] = {}
    registry.register_all(vision_tools(index, services["vision_state"]))
    from ..vision.camera_tools import build_tools as camera_tools
    registry.register_all(camera_tools(settings, services))
    from ..computer.control import make_browser_cmd
    from ..computer.webapps import build_tools as webapp_tools
    registry.register_all(webapp_tools(make_browser_cmd(index), services["vision_state"]))

    orch = Orchestrator(settings, provider, registry, bus)

    # ---- device layer (phone)
    from ..device.phone_tools import build_tools as phone_tools
    from ..device.registry import DeviceRegistry
    devices = DeviceRegistry(settings.get("server.offline_after_s", 45), settings.get("server.pairing_code_ttl_s", 300),
                             title=settings.get("assistant.user_title", "Boss"))
    services["devices"] = devices
    registry.register_all(phone_tools(devices))
    devices.on_change.append(lambda snap: bus.publish("device_status", devices=snap))

    from ..tools.base import Risk as _Risk
    from ..tools.base import Tool as _Tool
    from ..tools.base import ToolResult as _TR
    from ..tools.base import obj as _obj

    async def go_offline() -> _TR:
        orch.asleep = True
        bus.publish("asleep", value=True)
        bus.publish("state", state="offline", device="laptop", source="sleep")
        return _TR(True, "N-V is offline until called", say="Going offline. Say Hey Envy when you need me.")

    registry.register(_Tool("go_offline", "Go silent/offline: stop listening and answering until the user calls "
                            "'Hey Envy' again (user says go offline, stop listening, be quiet, take a break).",
                            _obj({}), go_offline, category="assistant", direct_reply=True))

    # ---- speaker ID ("only obey my voice") — shared by laptop mic and phone mic
    if settings.get("voice.speaker_id", True):
        try:
            from ..voice.speaker import ENROLL_PHRASES, SpeakerID
            spk = SpeakerID(threshold=settings.get("voice.speaker_threshold", 0.45))
            services["speaker"] = spk
            services["enrollment"] = {"active": False, "device": "laptop", "remaining": []}

            async def learn_my_voice() -> _TR:
                enr = services["enrollment"]
                enr.update(active=True, device=orch.current_origin, remaining=list(ENROLL_PHRASES))
                return _TR(True, "voice enrollment started",
                           say=f"Let's learn your voice. After each line, wait for me. Say: \"{ENROLL_PHRASES[0]}\"")

            async def forget_my_voice() -> _TR:
                spk.reset()
                return _TR(True, "voice profile deleted", say="Done. I'll listen to everyone again until you teach me your voice.")

            registry.register(_Tool("learn_my_voice", "Learn the user's voice so N-V only obeys them (voice ID enrollment).",
                                    _obj({}), learn_my_voice, category="assistant", direct_reply=True))
            registry.register(_Tool("forget_my_voice", "Delete the saved voice profile.", _obj({}), forget_my_voice,
                                    risk=_Risk.CONFIRM, category="assistant", direct_reply=True,
                                    describe=lambda a: "delete your voice profile"))
        except Exception as e:  # noqa: BLE001
            log.warning("speaker ID unavailable: %s", e)

    # ---- dictation mode (laptop): voice → clean text typed into the focused app
    from ..voice.dictation import Dictation
    dictation = Dictation(provider)
    services["dictation"] = dictation

    async def start_dictation() -> _TR:
        if services.get("voice") is None:
            return _TR(False, "Dictation needs the microphone, and voice is off.")
        dictation.active = True
        dictation.history.clear()
        return _TR(True, "dictation on", say="Dictation on. Click where you want the text, then talk. Say stop dictation when you're done.")

    async def stop_dictation() -> _TR:
        dictation.active = False
        return _TR(True, "dictation off", say="Dictation off.")

    registry.register(_Tool("start_dictation", "Start dictation mode: everything the user says is cleaned up and typed "
                            "into the focused app until they say stop dictation.", _obj({}), start_dictation,
                            category="input", direct_reply=True))
    registry.register(_Tool("stop_dictation", "Stop dictation mode.", _obj({}), stop_dictation, category="input",
                            direct_reply=True))

    from .fastpath import FastPath
    orch.fastpath = FastPath(app_exists=lambda name: index.resolve(name) is not None)
    nv = NVApp(settings, bus, provider, registry, orch, services)
    from ..voice.dedupe import VoiceDedupe
    dedupe = VoiceDedupe()
    services["voice_dedupe"] = dedupe
    bus.subscribe(lambda ev: dedupe.spoken(ev.get("text", "")) if ev["type"] == "assistant_message" else None)

    async def device_context(_text: str) -> str:
        devices = nv.services.get("devices")
        line = devices.context_line() if devices else "Phone: not connected (Android app not paired yet)."
        if orch.current_origin == "phone":
            line += (" The user is talking to you FROM THEIR PHONE: device actions (play music, open an app, volume, "
                     "media, flashlight, alarms, timers, calls, texts, navigation) use the phone_* tools, unless they "
                     "explicitly say laptop/computer.")
        return line

    orch.context_providers.append(device_context)

    # ---- memory engine
    if settings.get("memory.enabled", True):
        from ..memory.store import MemoryStore
        from ..memory.tools import build_tools as memory_tools

        store = MemoryStore(embedder=provider.embed if settings.get("memory.embeddings", True) else None)
        nv.services["memory"] = store
        registry.register_all(memory_tools(store, orch.conversation.last_topic_text))

        async def memory_context(text: str) -> str:
            return await store.context_for(text, settings.get("memory.max_recall", 5))

        async def log_turn(text: str, reply) -> None:
            acted = any(t.get("name") not in ("search_web", "recall", "get_news", "read_webpage") for t in reply.tools)
            junk = reply.text.startswith("(interrupted)") or re.search(r"don'?t understand|clarify", reply.text, re.I)
            if len(text.split()) >= 2 and not acted and not junk:
                await store.log_turn(text, reply.text, reply.origin)
                nv.bus.publish("memory_changed")

        orch.context_providers.append(memory_context)
        orch.on_turn.append(log_turn)
    return nv
