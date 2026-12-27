"""Text-mode N-V.  python -m nv.cli   (add --timings to see latency per step)"""
from __future__ import annotations

import argparse
import asyncio
import sys

from rich.console import Console

from .config import setup_logging
from .core.app import build

console = Console()


async def main(args: argparse.Namespace) -> int:
    setup_logging(console=args.verbose)
    nv = build()
    ok, msg = await nv.start()
    console.print(f"[dim]{msg}[/dim]")
    if not ok:
        console.print(f"[red]{msg}[/red]")
        return 1

    def on_event(ev: dict) -> None:
        if ev["type"] == "tool_call":
            console.print(f"  [magenta]⚙ {ev['tool']}[/magenta] [dim]{ev['args']} ({ev['risk']})[/dim]")
        elif ev["type"] == "tool_result":
            colour = "green" if ev["ok"] else "red"
            console.print(f"  [{colour}]↳ {ev['message'][:160]}[/{colour}] [dim]{ev['ms']}ms[/dim]")

    nv.bus.subscribe(on_event)
    console.print("[bold violet]N-V[/bold violet] online. Type to talk, Ctrl+C to quit.\n")
    once = args.say
    while True:
        try:
            text = once if once else await asyncio.to_thread(console.input, "[bold cyan]you ›[/bold cyan] ")
        except (EOFError, KeyboardInterrupt):
            break
        if not text.strip():
            continue
        if text.strip() in ("/quit", "/exit"):
            break
        if text.strip() == "/reset":
            nv.orchestrator.conversation.clear()
            continue
        console.print("[bold violet]nv ›[/bold violet] ", end="")
        reply = None
        async for ev in nv.orchestrator.run_turn(text):
            if ev["type"] == "delta":
                console.print(ev["text"], end="", markup=False, highlight=False)
            elif ev["type"] == "final":
                reply = ev["reply"]
        console.print()
        if reply and reply.sources:
            for i, s in enumerate(reply.sources[:5], 1):
                console.print(f"   [dim][{i}] {s.get('title', '')[:70]} — {s.get('url')}[/dim]")
        if reply and args.timings:
            console.print(f"   [dim]{reply.timings}[/dim]")
        if once:
            break
    await nv.stop()
    return 0


def run() -> None:
    p = argparse.ArgumentParser(prog="nv")
    p.add_argument("--timings", action="store_true")
    p.add_argument("--verbose", "-v", action="store_true")
    p.add_argument("--say", help="send a single message and exit")
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.exit(asyncio.run(main(p.parse_args())))


if __name__ == "__main__":
    run()
