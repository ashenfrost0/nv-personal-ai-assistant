"""Runs the Phase 1 acceptance scenarios against the REAL laptop and prints latency per step.

    .venv\\Scripts\\python.exe scripts\\bench_phase1.py [--only N] [--no-actions]
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psutil  # noqa: E402

from nv.config import setup_logging  # noqa: E402
from nv.core.app import build  # noqa: E402


def running(name: str) -> bool:
    return any((p.info["name"] or "").lower() == name.lower() for p in psutil.process_iter(["name"]))


SCENARIOS = [
    ("open Chrome", [("open Chrome", lambda r, n: running("chrome.exe"))]),
    ("CPU usage", [("what's my CPU usage", lambda r, n: any(ch.isdigit() for ch in r.text))]),
    ("screenshot", [("take a screenshot", lambda r, n: any(t["name"] == "take_screenshot" and t["ok"] for t in r.tools))]),
    ("web search", [("search the web for STM32 motor control", lambda r, n: len(r.sources) > 0)]),
    ("context follow-up", [
        ("close Spotify", lambda r, n: not running("Spotify.exe")),
        ("actually open it again", lambda r, n: any(t["name"] == "open_application" for t in r.tools)),
    ]),
    ("shutdown confirm", [
        ("shut down my laptop", lambda r, n: r.pending_confirmation is not None),
        ("no", lambda r, n: not n.orchestrator.confirm.has_pending()),
    ]),
    ("expert", [("explain how a buck converter steps down voltage", lambda r, n: len(r.text) > 20)]),
    ("name only", [("N-V", lambda r, n: "?" in r.text or "here" in r.text.lower() or "listening" in r.text.lower())]),
]


async def main(a) -> int:
    setup_logging()
    nv = build()
    ok, msg = await nv.start()
    print(msg)
    if not ok:
        return 1
    # make sure Spotify is running before the close/reopen scenario
    failures = 0
    for i, (title, steps) in enumerate(SCENARIOS):
        if a.only is not None and i != a.only:
            continue
        if title == "context follow-up" and not running("Spotify.exe"):
            await nv.orchestrator.ask("open spotify")
            await asyncio.sleep(4)
            nv.orchestrator.conversation.clear()
        print(f"\n=== {title}")
        for text, check in steps:
            t = time.perf_counter()
            r = await nv.orchestrator.ask(text)
            dt = (time.perf_counter() - t) * 1000
            await asyncio.sleep(0.5)
            passed = check(r, nv)
            failures += not passed
            tools = ", ".join(f"{x['name']}({x['args']})->{'ok' if x['ok'] else 'FAIL'}" for x in r.tools) or "-"
            print(f"  you : {text}\n  nv: {r.text}\n  tools: {tools}\n  {'PASS' if passed else 'FAIL'}  {dt:.0f}ms  {r.timings}")
            if r.sources:
                for s in r.sources[:3]:
                    print(f"     src: {s['url']}")
    await nv.stop()
    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--only", type=int)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.exit(asyncio.run(main(p.parse_args())))
