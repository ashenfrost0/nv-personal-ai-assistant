"""Simulated Android client — same protocol as the real app. Used by tests and for manual checks.

    python -m nv.device.sim_phone --code 123456            # pair, then stay connected and answer commands
    python -m nv.device.sim_phone --say "open VS Code on my laptop"
Credentials are stored in data/sim_phone.json.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import websockets

from ..config import DATA_DIR

CONTACTS = {"mom": ["+91 98765 43210"], "rahul sharma": ["+91 90000 11111"], "rahul verma": ["+91 90000 22222"],
            "dad": ["+91 98765 00000"]}


class SimPhone:
    def __init__(self, url: str, creds_file: Path | None = None, name: str = "Sim Phone"):
        self.url = url.rstrip("/") + "/ws/device"
        self.creds_file = creds_file or DATA_DIR / "sim_phone.json"
        self.name = name
        self.ws = None
        self.log: list[dict] = []           # commands received
        self.replies: list[dict] = []       # N-V replies to our 'say' requests
        self.battery = 64
        self.flashlight = False
        self._reader: asyncio.Task | None = None
        self._hb: asyncio.Task | None = None

    # ------------------------------------------------------------------ connection
    def creds(self) -> dict | None:
        return json.loads(self.creds_file.read_text()) if self.creds_file.exists() else None

    async def pair(self, code: str) -> dict:
        async with websockets.connect(self.url) as ws:
            await ws.send(json.dumps({"type": "pair", "code": code, "name": self.name, "kind": "android"}))
            msg = json.loads(await ws.recv())
        if msg.get("type") != "paired":
            raise RuntimeError(msg.get("reason", "pairing failed"))
        self.creds_file.write_text(json.dumps({"device_id": msg["device_id"], "token": msg["token"]}))
        return msg

    async def connect(self, heartbeat_s: float = 15) -> dict:
        c = self.creds()
        if not c:
            raise RuntimeError("not paired")
        self.ws = await websockets.connect(self.url)
        await self.ws.send(json.dumps({"type": "hello", **c, "info": {"battery": self.battery, "charging": False,
                                                                       "model": "SimPhone", "android": "16"}}))
        welcome = json.loads(await self.ws.recv())
        if welcome.get("type") != "welcome":
            raise RuntimeError(welcome.get("reason", "auth failed"))
        self._reader = asyncio.create_task(self._read())
        self._hb = asyncio.create_task(self._heartbeat(heartbeat_s))
        return welcome

    async def close(self) -> None:
        for t in (self._hb, self._reader):
            if t:
                t.cancel()
        if self.ws is not None:
            await self.ws.close()
            self.ws = None

    async def _heartbeat(self, every: float) -> None:
        while True:
            await asyncio.sleep(every)
            await self.ws.send(json.dumps({"type": "ping", "battery": self.battery, "charging": False}))

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                if msg["type"] == "command":
                    self.log.append(msg)
                    res = self.execute(msg["tool"], msg.get("args", {}))
                    await self.ws.send(json.dumps({"type": "result", "id": msg["id"], **res}))
                elif msg["type"] in ("reply", "reply_delta", "state"):
                    if msg["type"] == "reply":
                        self.replies.append(msg)
        except websockets.ConnectionClosed:
            pass

    async def say(self, text: str, timeout: float = 60) -> dict:
        n = len(self.replies)
        await self.ws.send(json.dumps({"type": "say", "text": text}))
        end = time.time() + timeout
        while time.time() < end:
            if len(self.replies) > n:
                return self.replies[n]
            await asyncio.sleep(0.05)
        raise TimeoutError("no reply")

    # ------------------------------------------------------------------ fake phone tools
    def execute(self, tool: str, args: dict) -> dict:
        if tool == "phone_call":
            q = args.get("contact", "").lower().strip()
            matches = [n for n in CONTACTS if q in n]
            if not matches:
                return {"ok": False, "message": f"No contact named {args.get('contact')}."}
            if len(matches) > 1:
                names = [m.title() for m in matches]
                return {"ok": False, "message": f"I found {len(names)} contacts named {args['contact']}: "
                        f"{' and '.join(names)}. Which one?", "data": {"candidates": names}}
            return {"ok": True, "message": f"calling {matches[0].title()} {CONTACTS[matches[0]][0]}",
                    "say": f"Calling {matches[0].title()}."}
        if tool == "phone_flashlight":
            self.flashlight = bool(args.get("on"))
            return {"ok": True, "message": f"flashlight {'on' if self.flashlight else 'off'}",
                    "say": f"Flashlight's {'on' if self.flashlight else 'off'}."}
        if tool == "phone_battery":
            return {"ok": True, "message": f"battery {self.battery}%", "data": {"battery": self.battery}}
        return {"ok": True, "message": f"{tool} done", "say": "Done on your phone."}


async def _main(a) -> None:
    import httpx

    url = a.url
    p = SimPhone(url)
    if a.code:
        await p.pair(a.code)
        print("paired")
    await p.connect()
    print("connected")
    if a.say:
        r = await p.say(a.say)
        print("N-V:", r["text"])
        await p.close()
        return
    try:
        while True:
            await asyncio.sleep(1)
            while p.log:
                print("command:", p.log.pop(0))
    finally:
        await p.close()
        _ = httpx


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="ws://127.0.0.1:8765")
    ap.add_argument("--code")
    ap.add_argument("--say")
    asyncio.run(_main(ap.parse_args()))
