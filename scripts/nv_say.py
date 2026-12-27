"""Send a command to the running N-V Core (as if typed in the dashboard) and print the reply.

    .venv\\Scripts\\python.exe scripts\\nv_say.py "show me your face"
"""
import asyncio
import json
import sys
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parents[1]


async def main(text: str) -> None:
    tok = (ROOT / "data" / "ui_token").read_text().strip()
    async with websockets.connect(f"ws://127.0.0.1:8765/ws/ui?token={tok}") as ws:
        await ws.recv()  # hello
        await ws.send(json.dumps({"type": "say", "text": text}))
        loop = asyncio.get_running_loop()
        end = loop.time() + 40
        while loop.time() < end:
            try:
                m = json.loads(await asyncio.wait_for(ws.recv(), 2))
            except asyncio.TimeoutError:
                continue
            if m["type"] == "tool_call":
                print(f"  tool: {m['tool']} {m['args']}")
            elif m["type"] == "assistant_message":
                print(f"N-V: {m['text']}  ({m.get('timings', {}).get('total_ms')} ms)")
                return


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    asyncio.run(main(" ".join(sys.argv[1:]) or "status"))
