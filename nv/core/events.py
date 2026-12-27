"""Tiny async event bus. Producers call publish(); UI/websocket/voice consumers subscribe.

Event types used across N-V:
  state            {state: idle|listening|thinking|speaking, device}
  user_message     {text, origin}
  assistant_delta  {text}
  assistant_message{text, origin, sources}
  tool_call        {tool, args, risk, device}
  tool_result      {tool, ok, message, ms}
  confirm_request  {id, prompt}
  confirm_resolved {id, approved}
  device_status    {devices}
  proactive        {text, kind}
  audio_level      {level}
  log              {level, text}
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
from collections import deque
from typing import Any, Callable

log = logging.getLogger("nv.events")


class EventBus:
    def __init__(self, history: int = 300):
        self._subs: list[Callable[[dict], Any]] = []
        self._queues: list[asyncio.Queue] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()
        self.history: deque[dict] = deque(maxlen=history)

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, fn: Callable[[dict], Any]) -> Callable[[], None]:
        with self._lock:
            self._subs.append(fn)
        return lambda: self._subs.remove(fn) if fn in self._subs else None

    def queue(self, maxsize: int = 500) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self._queues.append(q)
        return q

    def unqueue(self, q: asyncio.Queue) -> None:
        if q in self._queues:
            self._queues.remove(q)

    def publish(self, type_: str, **data: Any) -> None:
        """Safe to call from any thread."""
        ev = {"type": type_, "ts": time.time(), **data}
        loop = self._loop
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if loop is not None and running is not loop:
            loop.call_soon_threadsafe(self._dispatch, ev)
        else:
            self._dispatch(ev)

    def _dispatch(self, ev: dict) -> None:
        if ev["type"] not in ("audio_level", "assistant_delta"):
            self.history.append(ev)
        for q in list(self._queues):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                pass
        for fn in list(self._subs):
            try:
                r = fn(ev)
                if inspect.isawaitable(r):
                    asyncio.ensure_future(r)
            except Exception:  # noqa: BLE001
                log.exception("event subscriber failed")


bus = EventBus()
