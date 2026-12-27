"""Device registry + command routing (N-V Core ⇄ phone/other devices).

Pairing: the dashboard shows a 6-digit code (5 min TTL). A device sends {"type":"pair","code",...} and receives a
per-device token (stored only as a SHA-256 hash in data/devices.json). Afterwards it authenticates with id + token.
Heartbeats every ~15 s; a device is offline after `offline_after_s` of silence. Commands are request/response with ids
and timeouts, and failures come back as clear messages ("Your phone is offline, Boss.").
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..config import DATA_DIR
from ..tools.base import ToolResult

log = logging.getLogger("nv.devices")
STORE = DATA_DIR / "devices.json"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Device:
    id: str
    name: str
    kind: str                      # android | windows
    token_hash: str = ""
    paired_at: float = 0.0
    # runtime
    ws: Any = None
    online: bool = False
    last_seen: float = 0.0
    battery: int | None = None
    charging: bool | None = None
    ip: str | None = None
    info: dict = field(default_factory=dict)

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind, "online": self.online, "paired": True,
                "last_seen": self.last_seen or None, "battery": self.battery, "charging": self.charging, "ip": self.ip}


class DeviceRegistry:
    def __init__(self, offline_after_s: float = 45, pairing_ttl_s: float = 300, path: Path | None = None,
                 title: str = "Boss"):
        self.path = path or STORE
        self.offline_after_s = offline_after_s
        self.pairing_ttl_s = pairing_ttl_s
        self.title = title
        self.devices: dict[str, Device] = {}
        self._pairing: tuple[str, float] | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self.on_change: list[Callable[[dict], None]] = []
        self.on_presence: list[Callable[[Device, bool], None]] = []
        self.core_urls: list[str] = []
        self._load()

    # ------------------------------------------------------------------ persistence
    def _load(self) -> None:
        if self.path.exists():
            for d in json.loads(self.path.read_text(encoding="utf-8")).get("devices", []):
                self.devices[d["id"]] = Device(d["id"], d["name"], d["kind"], d["token_hash"], d.get("paired_at", 0))

    def _save(self) -> None:
        data = {"devices": [{"id": d.id, "name": d.name, "kind": d.kind, "token_hash": d.token_hash,
                             "paired_at": d.paired_at} for d in self.devices.values()]}
        self.path.write_text(json.dumps(data, indent=1), encoding="utf-8")

    # ------------------------------------------------------------------ pairing / auth
    def new_pairing(self) -> dict:
        code = f"{secrets.randbelow(1_000_000):06d}"
        self._pairing = (code, time.time() + self.pairing_ttl_s)
        out = {"code": code, "ttl": self.pairing_ttl_s, "url": self.core_urls[0] if self.core_urls else "",
               "urls": self.core_urls}
        try:
            import io

            import qrcode
            import qrcode.image.svg

            payload = json.dumps({"nv": 1, "urls": self.core_urls, "code": code})
            img = qrcode.make(payload, image_factory=qrcode.image.svg.SvgPathImage, box_size=8)
            buf = io.BytesIO()
            img.save(buf)
            out["qr_svg"] = buf.getvalue().decode().replace('<?xml version=\'1.0\' encoding=\'UTF-8\'?>', "") \
                .replace("<svg ", '<svg style="background:#fff;padding:8px;border-radius:10px;width:220px;height:220px" ')
        except Exception as e:  # noqa: BLE001
            log.debug("qr failed: %s", e)
        return out

    def pair(self, code: str, name: str, kind: str = "android") -> tuple[str, str] | None:
        if not self._pairing or time.time() > self._pairing[1] or not hmac.compare_digest(code.strip(), self._pairing[0]):
            return None
        self._pairing = None  # one-time code
        dev_id = f"{kind}-{uuid.uuid4().hex[:8]}"
        token = secrets.token_urlsafe(32)
        self.devices[dev_id] = Device(dev_id, name[:40] or "Phone", kind, _hash(token), time.time())
        self._save()
        log.info("paired %s (%s)", name, dev_id)
        return dev_id, token

    def authenticate(self, dev_id: str, token: str) -> Device | None:
        d = self.devices.get(dev_id)
        if d and token and hmac.compare_digest(d.token_hash, _hash(token)):
            return d
        return None

    def unpair(self, dev_id: str) -> bool:
        d = self.devices.pop(dev_id, None)
        self._save()
        return d is not None

    # ------------------------------------------------------------------ presence
    def _changed(self) -> None:
        snap = self.snapshot()
        for fn in self.on_change:
            try:
                fn(snap)
            except Exception:  # noqa: BLE001
                log.exception("on_change")

    def connected(self, d: Device, ws, ip: str | None) -> None:
        was = d.online
        d.ws, d.online, d.last_seen, d.ip = ws, True, time.time(), ip
        self._changed()
        if not was:
            for fn in self.on_presence:
                fn(d, True)

    def heartbeat(self, d: Device, info: dict) -> None:
        d.last_seen = time.time()
        if "battery" in info:
            d.battery = info.get("battery")
            d.charging = info.get("charging")
        d.info.update({k: v for k, v in info.items() if k not in ("type",)})
        if not d.online:
            d.online = True
            self._changed()

    def disconnected(self, d: Device) -> None:
        if d.online:
            d.online, d.ws = False, None
            self._changed()
            for fn in self.on_presence:
                fn(d, False)

    async def watchdog(self) -> None:
        while True:
            await asyncio.sleep(5)
            now = time.time()
            for d in self.devices.values():
                if d.online and now - d.last_seen > self.offline_after_s:
                    log.info("%s timed out", d.name)
                    try:
                        if d.ws is not None:
                            await d.ws.close()
                    except Exception:  # noqa: BLE001
                        pass
                    self.disconnected(d)

    # ------------------------------------------------------------------ queries
    def by_kind(self, kind: str) -> list[Device]:
        return [d for d in self.devices.values() if d.kind == kind]

    def phone(self) -> Device | None:
        phones = sorted(self.by_kind("android"), key=lambda d: (not d.online, -d.last_seen))
        return phones[0] if phones else None

    def snapshot(self) -> list[dict]:
        laptop = {"id": "laptop", "name": "Laptop", "kind": "windows", "online": True, "paired": True}
        phones = [d.public() for d in self.devices.values()]
        if not phones:
            phones = [{"id": "phone", "name": "Phone", "kind": "android", "online": False, "paired": False}]
        return [laptop] + phones

    def phone_summary(self) -> str:
        p = self.phone()
        if p is None:
            return "not paired yet"
        if not p.online:
            return "offline"
        bat = f", battery {p.battery}%" if p.battery is not None else ""
        return f"connected{bat}"

    def context_line(self) -> str:
        p = self.phone()
        if p is None:
            return "Phone: not paired yet (the user can pair it from the dashboard)."
        # no battery % here: the model parrots any number it sees in context — readings come from phone_battery
        return f"Phone ({p.name}): {'connected' if p.online else 'offline'}."

    # ------------------------------------------------------------------ commands
    async def send_command(self, target: str, tool: str, args: dict, timeout: float = 25) -> ToolResult:
        d = self.phone() if target in ("phone", "android") else self.devices.get(target)
        if d is None:
            return ToolResult(False, f"Your phone isn't paired yet, {self.title}. Open the dashboard and tap Pair.",
                              terminal=True)
        if not d.online or d.ws is None:
            return ToolResult(False, f"Your phone is offline, {self.title}.", terminal=True)
        cid = uuid.uuid4().hex[:12]
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[cid] = fut
        try:
            await d.ws.send_text(json.dumps({"type": "command", "id": cid, "tool": tool, "args": args}))
            res = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return ToolResult(False, f"Your phone didn't respond in time, {self.title}.", terminal=True)
        except Exception as e:  # noqa: BLE001
            return ToolResult(False, f"Couldn't reach your phone: {e}")
        finally:
            self._pending.pop(cid, None)
        return ToolResult(bool(res.get("ok")), res.get("message", ""), res.get("data") or {}, say=res.get("say"))

    def resolve_result(self, msg: dict) -> None:
        fut = self._pending.get(msg.get("id", ""))
        if fut and not fut.done():
            fut.set_result(msg)
