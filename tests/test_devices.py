"""N-V Core ⇄ simulated Android client over a real WebSocket: pairing, auth, heartbeat, routing both ways,
contact disambiguation, offline handling."""
import asyncio
import socket
import tempfile
import threading
import time
from pathlib import Path

import httpx
import pytest

from .conftest import FakeProvider


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def core():
    import nv.device.registry as dr
    import nv.memory.store as ms

    tmp = Path(tempfile.mkdtemp())
    dr.STORE = tmp / "devices.json"
    ms.DATA_DIR = tmp
    import uvicorn

    from nv.server.app import create_app

    prov = FakeProvider([])
    app = create_app(with_voice=False, provider=prov)
    hub = app.state.hub
    executed = []
    # laptop tools are stubbed so the test never touches the real desktop
    for name in ("open_application", "close_application"):
        tool = hub.nv.registry.get(name)

        async def stub(_n=name, **kw):
            executed.append((_n, kw))
            from nv.tools.base import ToolResult
            return ToolResult(True, f"{kw.get('application')} is open.", say="VS Code is open.")
        tool.handler = stub
        tool.risk_fn = None
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(100):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield {"url": f"ws://127.0.0.1:{port}", "hub": hub, "prov": prov, "executed": executed, "tmp": tmp,
           "loop": None}
    server.should_exit = True
    th.join(5)


def run_core(core, coro):
    """Run a coroutine on the server's event loop (where the registry's futures live)."""
    loop = core["hub"].nv.bus._loop
    return asyncio.run_coroutine_threadsafe(coro, loop).result(30)


def test_pair_auth_and_routing(core):
    from nv.device.sim_phone import SimPhone

    reg = core["hub"].nv.services["devices"]

    # websockets client must live on its own loop in this thread; drive everything from one loop
    async def full():
        phone = SimPhone(core["url"], core["tmp"] / "sim.json")
        with pytest.raises(RuntimeError):
            await phone.pair("000000")
        code = reg.new_pairing()["code"]
        await phone.pair(code)
        with pytest.raises(RuntimeError):
            await SimPhone(core["url"], core["tmp"] / "sim2.json").pair(code)
        await phone.connect(heartbeat_s=0.5)
        await asyncio.sleep(0.8)
        assert reg.phone().online and reg.phone().battery == 64

        # laptop → phone: "call Mom" (LLM emits phone_call → routed to the phone)
        core["prov"].script = [[("phone_call", {"contact": "Mom"})]]
        r = await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(
            core["hub"].nv.orchestrator.ask("call mom"), core["hub"].nv.bus._loop))
        assert r.text.startswith("Calling Mom") and phone.log[-1]["tool"] == "phone_call"

        # disambiguation: two Rahuls → N-V asks which one
        core["prov"].script = [[("phone_call", {"contact": "Rahul"})], "I found two Rahuls: Rahul Sharma and Rahul Verma. Which one?"]
        r = await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(
            core["hub"].nv.orchestrator.ask("call rahul"), core["hub"].nv.bus._loop))
        assert "Which one" in r.text

        # phone → laptop: "open VS Code on my laptop"
        core["prov"].script = [[("open_application", {"application": "vs code"})]]
        rep = await phone.say("open VS Code on my laptop")
        assert any(n == "open_application" and a["application"].lower() == "vs code" for n, a in core["executed"])
        assert "VS Code" in rep["text"]

        # bad token → rejected
        bad = SimPhone(core["url"], core["tmp"] / "bad.json")
        bad.creds_file.write_text('{"device_id": "%s", "token": "nope"}' % reg.phone().id)
        with pytest.raises(RuntimeError):
            await bad.connect()

        # phone goes offline → clear message, no silent failure
        await phone.close()
        await asyncio.sleep(0.5)
        assert not reg.phone().online
        core["prov"].script = [[("phone_flashlight", {"on": True})]]
        r = await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(
            core["hub"].nv.orchestrator.ask("turn on the flashlight"), core["hub"].nv.bus._loop))
        assert "offline" in r.text.lower()

    asyncio.run(full())


def test_phone_audio_roundtrip(core):
    """Phone mic audio → Core STT → reply text + N-V's own (Piper) voice audio back to the phone."""
    import base64
    import json as _json
    from types import SimpleNamespace

    import numpy as np
    import websockets

    from nv.voice.stt import Transcript

    hub = core["hub"]
    reg = hub.nv.services["devices"]
    hub.voice = SimpleNamespace(
        stt=SimpleNamespace(transcribe_ex=lambda a, beam=None: Transcript("open VS Code on my laptop", -0.2, 5.0)),
        tts=SimpleNamespace(sr=22050, synthesize=lambda t: np.zeros(2205, np.int16)))
    core["prov"].script = []

    async def go():
        from nv.device.sim_phone import SimPhone
        phone = SimPhone(core["url"], core["tmp"] / "sim_audio.json")
        await phone.pair(reg.new_pairing()["code"])
        async with websockets.connect(phone.url) as ws:
            c = phone.creds()
            await ws.send(_json.dumps({"type": "hello", **c, "info": {}}))
            assert _json.loads(await ws.recv())["type"] == "welcome"
            pcm = (np.random.randn(16000) * 500).astype(np.int16).tobytes()
            await ws.send(_json.dumps({"type": "audio", "sr": 16000, "pcm_b64": base64.b64encode(pcm).decode()}))
            heard = reply = None
            for _ in range(20):
                m = _json.loads(await asyncio.wait_for(ws.recv(), 20))
                if m["type"] == "heard":
                    heard = m
                if m["type"] == "reply":
                    reply = m
                    break
            return heard, reply

    heard, reply = asyncio.run(go())
    hub.voice = None
    assert heard["text"] == "open VS Code on my laptop"
    assert "VS Code" in reply["text"] and reply.get("audio_b64") and reply["sr"] == 22050
