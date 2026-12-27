"""N-V orchestrator.

user text → LLM (with tool schemas) → structured tool call(s) → schema validation → permission check
→ execute (locally or routed to a device) → result → LLM reply (or a templated confirmation for simple
successful actions). The LLM never gets a shell; it can only name registered tools.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable

from ..ai.base import LLMProvider, ProviderError, ToolCall
from ..ai.parsing import looks_like_tool_json, parse_tool_calls
from ..ai.prompts import (build_context, build_system_prompt, is_expert_question, looks_like_command, needs_fresh_info,
                          with_context)
from ..config import Settings
from ..tools.base import Risk, ToolResult
from ..tools.confirm import ConfirmationManager, classify_reply
from ..tools.registry import ToolError, ToolRegistry, ValidatedCall
from .conversation import Conversation, Turn
from .speech import clean_for_speech
from .events import EventBus

log = logging.getLogger("nv.orchestrator")

ContextProvider = Callable[[str], Awaitable[str]]
_THINK = re.compile(r"<think>.*?</think>", re.S)
# Replies that claim an action happened. If no tool ran, such a claim is false and must never be spoken.
_CLAIM = re.compile(
    r"\b(done|opened|opening|closed|closing|paused|pausing|playing|resumed|stopped|skipped|muted|unmuted|locked|"
    r"launched|launching|started|shutting|restarting|set (it|the|volume)|turned (on|off)|is (now )?(open|closed|paused|"
    r"playing|running|up|off|on)|i've|i have|copied|typed|pressed|saved|sent|calling|dialing|forgotten|forgot|removed|"
    r"deleted|erased|cleared|no longer|remembered|noted|created|renamed|moved|switched|searching|opened up)\b", re.I)
# A live reading stated as fact ("battery is at 87%") must come from a tool THIS turn, never from memory/guessing.
_LIVE_FACT = re.compile(r"\b(battery|cpu|ram|memory|disk|storage|volume|temperature|charging|signal|wifi)\b.{0,40}\d+\s*(%|percent|gb|°|degrees)", re.I)
_NUDGE = ("(system note) You replied without calling any tool, so NOTHING actually happened. If the user asked for an "
          "action, call the matching tool now. If no tool can do it, say so honestly in one sentence.")
_NAME_ONLY = re.compile(r"^\W*(hey|hi|hello|ok|okay|yo)?[\s,]*(?:envy|envie|envi|anvy|nv|n\.\s?v\.?|n-v|n v|nb|and v)[\s,.!?]*$", re.I)


@dataclass
class Reply:
    text: str
    sources: list[dict] = field(default_factory=list)
    tools: list[dict] = field(default_factory=list)
    pending_confirmation: str | None = None
    timings: dict[str, float] = field(default_factory=dict)
    origin: str = "laptop"


class Executor:
    """Runs validated tool calls. Local by default; a DeviceRouter replaces this to reach the phone."""

    def __init__(self, timeout_s: float = 60):
        self.timeout_s = timeout_s

    async def execute(self, call: ValidatedCall, origin: str = "laptop") -> ToolResult:
        try:
            return await asyncio.wait_for(call.tool.handler(**call.args), timeout=self.timeout_s)
        except asyncio.TimeoutError:
            return ToolResult(False, f"{call.tool.name} timed out")
        except Exception as e:  # noqa: BLE001
            log.exception("tool %s failed", call.tool.name)
            return ToolResult(False, f"{call.tool.name} failed: {e}")


_CLOCK_TIME = re.compile(r"^\W*(?:(?:tell me |can you tell me )?(?:what(?:'s| is) the time|what time is it|"
                         r"the time|time now|current time)(?: now| right now| please)?)\W*$", re.I)
_CLOCK_DATE = re.compile(r"^\W*(?:(?:tell me )?(?:what(?:'s| is) (?:the |today'?s )?date(?: today)?|today'?s date|"
                         r"what day is (?:it|today)(?: today)?|what is today))\W*$", re.I)


def _clock_answer(text: str) -> str | None:
    import datetime as _dt
    from ..voice.wake import strip_wake

    woke, rest = strip_wake(text)
    t = rest if woke and rest else text
    now = _dt.datetime.now()
    if _CLOCK_TIME.match(t):
        return f"It's {now.strftime('%I:%M %p').lstrip('0')}."
    if _CLOCK_DATE.match(t):
        return f"Today is {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}."
    return None


class Orchestrator:
    def __init__(self, settings: Settings, provider: LLMProvider, registry: ToolRegistry, bus: EventBus,
                 executor: Executor | None = None):
        self.settings = settings
        self.provider = provider
        self.registry = registry
        self.bus = bus
        self.executor = executor or Executor()
        self.conversation = Conversation(settings.get("brain.history_messages", 16))
        self.confirm = ConfirmationManager(settings.get("tools.confirm_timeout_s", 60))
        self.context_providers: list[ContextProvider] = []
        self._lock = asyncio.Lock()
        self._last_had_title = False
        self.cancel_event = asyncio.Event()
        self.expert_available: set[str] = set()  # filled at startup with installed model names
        self.fastpath = None  # FastPath router (set in app.build); common commands skip the LLM
        self.current_origin = "laptop"
        self.asleep = False   # "go offline": ignore everything until called ("Hey Envy" / mic button / typed)
        self.on_turn: list = []  # async hooks(user_text, reply) — e.g. memory conversation log

    # ------------------------------------------------------------------ helpers
    @property
    def title(self) -> str:
        return self.settings.get("assistant.user_title", "Boss")

    def with_title(self, sentence: str) -> str:
        """Occasionally address the user by title. Never twice in a row."""
        p = self.settings.get("assistant.boss_probability", 0.35)
        if '"' in sentence:   # never append the title inside/after a quoted phrase the user should repeat
            return sentence
        if self._last_had_title or random.random() > p or self.title.lower() in sentence.lower():
            self._last_had_title = self.title.lower() in sentence.lower()
            return sentence
        self._last_had_title = True
        s = sentence.rstrip()
        if s.endswith((".", "!")):
            return f"{s[:-1]}, {self.title}{s[-1]}"
        if s.endswith("?"):
            return f"{s[:-1]}, {self.title}?"
        return f"{s}, {self.title}."

    async def _context(self, user_text: str) -> str:
        blocks = []
        for cp in self.context_providers:
            try:
                blocks.append(await asyncio.wait_for(cp(user_text), timeout=3))
            except Exception as e:  # noqa: BLE001
                log.warning("context provider failed: %s", e)
        return build_context(blocks)

    def _fit(self, head: list[dict], history: list[dict], tail: list[dict], allow_tools: bool = True) -> list[dict]:
        """Keep the prompt inside the model's context window (num_ctx): drop the oldest history first, then shorten
        the biggest tool results (web pages / search dumps). ~3 chars per token is a safe estimate for this model."""
        budget = int(self.settings.get("brain.num_ctx", 8192)) - 900   # room for the reply
        tools_tok = len(json.dumps(self.registry.schemas())) // 3 if allow_tools else 0

        def size(msgs: list[dict]) -> int:
            return tools_tok + sum(len(json.dumps(m, default=str)) for m in msgs) // 3

        history = list(history)
        while history and size(head + history + tail) > budget:
            history.pop(0)
            while history and (history[0].get("role") == "tool" or
                               (history[0].get("role") == "assistant" and history[0].get("tool_calls"))):
                history.pop(0)   # never start the window with an orphaned tool exchange
        tail = [dict(m) for m in tail]
        while size(head + history + tail) > budget:
            tools = [m for m in tail if m.get("role") == "tool" and len(m.get("content") or "") > 600]
            if not tools:
                break
            big = max(tools, key=lambda m: len(m["content"]))
            big["content"] = big["content"][: len(big["content"]) // 2] + " …(trimmed)"
        return head + history + tail

    def _emit_state(self, state: str, origin: str) -> None:
        self.bus.publish("state", state=state, device=origin)

    # ------------------------------------------------------------------ public API
    async def ask(self, text: str, origin: str = "laptop") -> Reply:
        final: Reply | None = None
        async for ev in self.run_turn(text, origin):
            if ev["type"] == "final":
                final = ev["reply"]
        assert final is not None
        return final

    async def resolve_confirmation(self, approved: bool, origin: str = "laptop") -> Reply:
        return await self.ask("yes" if approved else "no", origin)

    async def run_turn(self, text: str, origin: str = "laptop") -> AsyncIterator[dict]:
        async with self._lock:
            self.cancel_event.clear()
            t0 = time.perf_counter()
            timings: dict[str, float] = {}
            self.bus.publish("user_message", text=text, origin=origin)
            self._emit_state("thinking", origin)
            try:
                async for ev in self._turn(text, origin, t0, timings):
                    yield ev
            finally:
                self._emit_state("idle", origin)

    async def _turn(self, text: str, origin: str, t0: float, timings: dict) -> AsyncIterator[dict]:
        text = text.strip()
        self.current_origin = origin
        if self.asleep:
            self.asleep = False
            self.bus.publish("asleep", value=False)
            if _NAME_ONLY.match(text):
                reply = Reply(self.with_title("I'm back."), origin=origin)
                yield {"type": "delta", "text": reply.text}
                self._finish(text, reply, [], t0, timings)
                yield {"type": "final", "reply": reply}
                return
        # 1) pending confirmation?
        if self.confirm.has_pending():
            verdict = classify_reply(text)
            pending = self.confirm.take()
            assert pending is not None
            self.bus.publish("confirm_resolved", id=pending.id, approved=verdict == "yes")
            if verdict == "yes":
                async for ev in self._execute_and_reply(pending.calls, text, origin, t0, timings, confirmed=True):
                    yield ev
                return
            if verdict == "no":
                reply = Reply(random.choice(["Okay, cancelled.", "Cancelled.", "Alright, I won't."]), origin=origin)
                self._record(text, reply, [])
                yield {"type": "delta", "text": reply.text}
                yield {"type": "final", "reply": reply}
                self.bus.publish("assistant_message", text=reply.text, origin=origin, sources=[])
                return
            # unrelated utterance → drop the pending action and handle the new request

        # 2) name only → instant acknowledgement, no LLM round trip
        if _NAME_ONLY.match(text):
            reply = Reply(random.choice([f"Yes, {self.title}?", "Yes?", "What's up?", f"What's up, {self.title}?"]),
                          origin=origin)
            yield {"type": "delta", "text": reply.text}
            self._finish(text, reply, [], t0, timings)
            yield {"type": "final", "reply": reply}
            return

        # 2b) time / date → answered from the clock instantly (no LLM, no web search)
        clock = _clock_answer(text)
        if clock:
            reply = Reply(self.with_title(clock), origin=origin)
            yield {"type": "delta", "text": reply.text}
            self.conversation.add({"role": "user", "content": text})
            self.conversation.add({"role": "assistant", "content": reply.text})
            self._finish(text, reply, [], t0, timings)
            yield {"type": "final", "reply": reply}
            return

        # 3) fast intent router: unambiguous everyday commands → structured tool call without an LLM round trip
        if self.fastpath is not None and self.settings.get("brain.fast_intents", True):
            matched = self.fastpath.match(text, origin)
            if matched:
                try:
                    validated = [self.registry.validate(n, a) for n, a in matched]
                except ToolError:
                    validated = []
                if validated and any(v.risk is Risk.BLOCKED for v in validated):
                    validated = []  # let the normal path explain the refusal
                if validated and all(v.risk is Risk.CONFIRM for v in validated):
                    timings["fastpath"] = 1
                    prompt = self._confirm_prompt(validated)
                    pending = self.confirm.request(validated, prompt, origin)
                    self.bus.publish("confirm_request", id=pending.id, prompt=prompt, origin=origin,
                                     actions=[v.tool.action_text(v.args) for v in validated])
                    yield {"type": "delta", "text": prompt}
                    reply = Reply(prompt, [], [], pending_confirmation=pending.id, origin=origin)
                    self.conversation.add({"role": "user", "content": text})
                    self.conversation.add({"role": "assistant", "content": prompt})
                    self._finish(text, reply, [], t0, timings)
                    yield {"type": "final", "reply": reply}
                    return
                if validated and all(v.risk is Risk.SAFE and v.tool.direct_reply for v in validated):
                    timings["fastpath"] = 1
                    results = await self._run_calls(validated, origin, timings)
                    tool_log = [{"name": v.tool.name, "args": v.args, "ok": r.ok, "message": r.message, "say": r.say}
                                for v, r in zip(validated, results)]
                    if all(r.ok and r.say for r in results):
                        final = self.with_title(" ".join(r.say for r in results))
                    else:
                        final = " ".join((r.say or r.message) if r.ok else r.message for r in results)
                    yield {"type": "delta", "text": final}
                    self.conversation.add({"role": "user", "content": text})
                    self.conversation.add({"role": "assistant", "content": "", "tool_calls": [
                        {"name": v.tool.name, "arguments": v.args, "id": ""} for v in validated]})
                    for v, r in zip(validated, results):
                        self.conversation.add({"role": "tool", "name": v.tool.name,
                                               "content": json.dumps(r.for_llm(), default=str)})
                    self.conversation.add({"role": "assistant", "content": final})
                    reply = Reply(final, [s for r in results for s in r.sources], tool_log, origin=origin)
                    self._finish(text, reply, tool_log, t0, timings)
                    yield {"type": "final", "reply": reply}
                    return

        # 4) LLM loop
        user_msg = {"role": "user", "content": text}
        system = build_system_prompt(self.title)
        ctx_user = {"role": "user", "content": with_context(text, await self._context(text))}
        timings["context_ms"] = (time.perf_counter() - t0) * 1000
        work: list[dict] = [user_msg]
        tool_log: list[dict] = []
        sources: list[dict] = []
        max_rounds = self.settings.get("brain.max_tool_rounds", 4)
        seen_calls: set[str] = set()
        final_text = ""
        chat_opts: dict = {}
        expert = self.settings.get("brain.expert_model") or ""
        if expert and is_expert_question(text) and expert in self.expert_available:
            chat_opts["model"] = expert
            timings["expert"] = 1

        is_command = looks_like_command(text)
        multistep = _is_multistep(text)   # agent mode: keep going after each step instead of replying early
        nudge: list[dict] = []
        retried = False

        # Fresh-facts guard: search BEFORE the model answers anything that may have changed since its training.
        if needs_fresh_info(text) and self.registry.get("search_web"):
            from ..voice.wake import strip_wake
            woke, rest = strip_wake(text)
            query = re.sub(r"^\W*(please |can you |could you |tell me |search( the web)?( for)? |google |look up )+", "",
                           rest if woke and rest else text, flags=re.I).strip(" ?.!") or text
            try:
                v = self.registry.validate("search_web", {"query": query})
                [r] = await self._run_calls([v], origin, timings)
                seen_calls.add("search_web" + json.dumps(v.args, sort_keys=True))
                work += [{"role": "assistant", "content": "", "tool_calls": [{"name": "search_web", "arguments": v.args, "id": ""}]},
                         {"role": "tool", "name": "search_web", "content": json.dumps(r.for_llm(), default=str)}]
                tool_log.append({"name": "search_web", "args": v.args, "ok": r.ok, "message": r.message, "say": None,
                                 "direct": False})
                sources.extend(r.sources)
                timings["fresh_search"] = 1
            except Exception as e:  # noqa: BLE001
                log.warning("fresh search failed: %s", e)

        for rnd in range(max_rounds + 1):
            messages = self._fit([{"role": "system", "content": system}], self.conversation.window(),
                                 [ctx_user] + work[1:] + nudge, allow_tools=rnd < max_rounds)
            nudge = []
            hold = is_command and not tool_log  # don't speak a command reply until we know a tool really ran
            allow_tools = rnd < max_rounds
            content, calls, ok = "", [], True
            streamed = False
            buffer_mode: bool | None = None
            t_llm = time.perf_counter()
            try:
                async for chunk in self.provider.chat(messages, self.registry.schemas() if allow_tools else None, **chat_opts):
                    if self.cancel_event.is_set():
                        break
                    if chunk.content:
                        if "first_token_ms" not in timings and rnd == 0:
                            timings["first_token_ms"] = (time.perf_counter() - t0) * 1000
                        content += chunk.content
                        if buffer_mode is None and content.strip():
                            buffer_mode = looks_like_tool_json(content) or content.lstrip().startswith("<")
                        if buffer_mode is False and not hold:
                            streamed = True
                            yield {"type": "delta", "text": chunk.content}
                            self.bus.publish("assistant_delta", text=chunk.content, origin=origin)
                    calls.extend(chunk.tool_calls)
                    if chunk.done and chunk.stats:
                        timings[f"llm{rnd}_eval_tokens"] = chunk.stats.get("eval_count") or 0
            except ProviderError as e:
                ok = False
                log.error("provider error: %s", e)
                content = "My brain is offline right now — Ollama isn't responding."
            timings[f"llm{rnd}_ms"] = (time.perf_counter() - t_llm) * 1000
            content = _THINK.sub("", content).strip()
            if not calls and content and buffer_mode and allow_tools:
                calls = parse_tool_calls(content, set(self.registry.names()))
                if calls:
                    content = ""
            if ok and not calls and not tool_log and retried and _LIVE_FACT.search(content or ""):
                # still inventing a reading after the nudge → drop those sentences instead of speaking a made-up number
                kept = [s for s in re.split(r"(?<=[.!?])\s+", content) if not _LIVE_FACT.search(s)]
                content = " ".join(kept).strip() or "Very good."
            if ok and not calls and allow_tools and not tool_log and not retried and _LIVE_FACT.search(content or ""):
                log.warning("live number stated without a tool: %r — retrying", content)
                retried = True
                nudge = [{"role": "assistant", "content": content}, {"role": "user", "content":
                          "(system note) You stated a live reading without checking. Call the right tool "
                          "(get_system_status, phone_battery, get_volume, get_weather…) and answer from its result."}]
                timings["live_fact_retry"] = 1
                continue
            if ok and not calls and hold and allow_tools and _CLAIM.search(content or ""):
                if not retried:
                    log.warning("model claimed an action without a tool call: %r — retrying", content)
                    retried = True
                    nudge = [{"role": "assistant", "content": content}, {"role": "user", "content": _NUDGE}]
                    timings["false_claim_retry"] = 1
                    continue
                content = "I couldn't actually do that one — no tool of mine matched it."
            if self.cancel_event.is_set():
                final_text = content or "(interrupted)"
                timings["cancelled"] = 1
                break
            if ok and not calls and allow_tools and not retried and content and self._is_repeat(content, text):
                log.warning("model repeated its previous reply %r — regenerating", content)
                retried = True
                nudge = [{"role": "assistant", "content": content}, {"role": "user", "content":
                          "(system note) That repeats your previous answer word for word. Respond to the user's latest "
                          "message itself. If it isn't a request for you (background talk, a fragment), reply with "
                          "just: Okay."}]
                timings["repeat_retry"] = 1
                continue
            if not ok or not calls:
                final_text = content if content else ("Done." if tool_log and all(t.get("ok") for t in tool_log)
                                                      else "Sorry, I lost my train of thought.")
                if (buffer_mode or hold) and final_text:  # buffered non-tool text → emit now
                    yield {"type": "delta", "text": final_text}
                elif not streamed and final_text:
                    yield {"type": "delta", "text": final_text}
                break

            # de-duplicate repeated identical calls (small models sometimes loop)
            uniq: list[ToolCall] = []
            for c in calls:
                key = c.name + json.dumps(c.arguments, sort_keys=True)
                if key not in seen_calls:
                    seen_calls.add(key)
                    uniq.append(c)
            if not uniq:
                final_text = tool_log[-1]["message"] if tool_log else "Done."
                yield {"type": "delta", "text": final_text}
                break

            # validate + permission check
            validated: list[ValidatedCall] = []
            tool_msgs: list[dict] = []
            assistant_msg = {"role": "assistant", "content": content,
                             "tool_calls": [{"name": c.name, "arguments": c.arguments, "id": c.id} for c in uniq]}
            for c in uniq:
                try:
                    v = self.registry.validate(c.name, c.arguments)
                except ToolError as e:
                    self.bus.publish("tool_result", tool=c.name, ok=False, message=str(e), ms=0)
                    tool_msgs.append({"role": "tool", "name": c.name, "content": json.dumps({"ok": False, "error": str(e)})})
                    tool_log.append({"name": c.name, "args": c.arguments, "ok": False, "message": str(e)})
                    continue
                if v.risk is Risk.BLOCKED:
                    msg = f"BLOCKED by policy: {v.tool.action_text(v.args)} is never allowed."
                    self.bus.publish("tool_result", tool=c.name, ok=False, message=msg, ms=0)
                    tool_msgs.append({"role": "tool", "name": c.name, "content": json.dumps({"ok": False, "error": msg})})
                    tool_log.append({"name": c.name, "args": v.args, "ok": False, "message": msg})
                    continue
                validated.append(v)

            needs_confirm = [v for v in validated if v.risk is Risk.CONFIRM]
            safe = [v for v in validated if v.risk is Risk.SAFE]

            results = await self._run_calls(safe, origin, timings)
            for v, r in zip(safe, results):
                tool_msgs.append({"role": "tool", "name": v.tool.name, "content": json.dumps(r.for_llm(), default=str)})
                tool_log.append({"name": v.tool.name, "args": v.args, "ok": r.ok, "message": r.message, "say": r.say,
                                 "direct": v.tool.direct_reply, "terminal": r.terminal})
                sources.extend(r.sources)

            if needs_confirm:
                prompt = self._confirm_prompt(needs_confirm)
                pending = self.confirm.request(needs_confirm, prompt, origin)
                self.bus.publish("confirm_request", id=pending.id, prompt=prompt, origin=origin,
                                 actions=[v.tool.action_text(v.args) for v in needs_confirm])
                pre = " ".join(t["say"] or t["message"] for t in tool_log if t.get("ok") and t.get("say"))
                final_text = (pre + " " + prompt).strip() if pre else prompt
                work += [assistant_msg] + tool_msgs
                yield {"type": "delta", "text": final_text}
                reply = Reply(final_text, sources, tool_log, pending_confirmation=pending.id, origin=origin)
                self._commit(user_msg, work, final_text)
                self._finish(text, reply, tool_log, t0, timings)
                yield {"type": "final", "reply": reply}
                return

            work += [assistant_msg] + tool_msgs

            # fast path: every call this round was a simple successful action with a ready confirmation
            round_log = tool_log[-len(uniq):] if uniq else []
            if round_log and all(not t.get("ok") and t.get("terminal") for t in round_log):
                final_text = " ".join(t["message"] for t in round_log)   # e.g. "Your phone is offline, Boss."
                yield {"type": "delta", "text": final_text}
                break
            if (self.settings.get("brain.direct_action_replies", True) and round_log and len(tool_log) == len(round_log)
                    and not multistep and all(t.get("ok") and t.get("direct") and t.get("say") for t in round_log)):
                final_text = self.with_title(" ".join(t["say"] for t in round_log))
                yield {"type": "delta", "text": final_text}
                break
            # otherwise loop: the LLM phrases the result (or calls more tools)

        final_text = clean_for_speech(final_text) or final_text
        reply = Reply(final_text, _dedupe_sources(sources), tool_log, origin=origin)
        self._commit(user_msg, work, final_text)
        self._finish(text, reply, tool_log, t0, timings)
        yield {"type": "final", "reply": reply}

    async def _execute_and_reply(self, calls: list[ValidatedCall], text: str, origin: str, t0: float,
                                 timings: dict, confirmed: bool) -> AsyncIterator[dict]:
        results = await self._run_calls(calls, origin, timings)
        tool_log = [{"name": v.tool.name, "args": v.args, "ok": r.ok, "message": r.message, "say": r.say}
                    for v, r in zip(calls, results)]
        if all(r.ok for r in results):
            final = " ".join(r.say or "Done." for r in results)
            final = self.with_title(final) if len(final) < 60 else final
        else:
            final = " ".join(r.message for r in results if not r.ok)
        yield {"type": "delta", "text": final}
        reply = Reply(final, [s for r in results for s in r.sources], tool_log, origin=origin)
        self.conversation.add({"role": "user", "content": text})
        self.conversation.add({"role": "assistant", "content": final})
        self._finish(text, reply, tool_log, t0, timings)
        yield {"type": "final", "reply": reply}

    async def _run_calls(self, calls: list[ValidatedCall], origin: str, timings: dict) -> list[ToolResult]:
        out = []
        for v in calls:
            self.bus.publish("tool_call", tool=v.tool.name, args=v.args, risk=v.risk.value, device=v.tool.device)
            ts = time.perf_counter()
            r = await self.executor.execute(v, origin)
            ms = (time.perf_counter() - ts) * 1000
            timings[f"tool_{v.tool.name}_ms"] = ms
            self.bus.publish("tool_result", tool=v.tool.name, ok=r.ok, message=r.message, ms=round(ms))
            log.info("tool %s %s -> ok=%s %s (%.0fms)", v.tool.name, v.args, r.ok, r.message, ms)
            out.append(r)
        return out

    def _is_repeat(self, content: str, user_text: str) -> bool:
        norm = lambda s: re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()  # noqa: E731
        prev = [t for t in list(self.conversation.turns)[-2:]]
        return any(norm(t.reply) == norm(content) and norm(t.user) != norm(user_text) for t in prev if t.reply)

    def _confirm_prompt(self, calls: list[ValidatedCall]) -> str:
        acts = [v.tool.action_text(v.args) for v in calls]
        what = acts[0] if len(acts) == 1 else "; ".join(acts)
        what = what[0].upper() + what[1:]
        return f"{what} — should I go ahead?"

    def _commit(self, user_msg: dict, work: list[dict], final_text: str) -> None:
        self.conversation.add(user_msg)
        for m in work[1:]:
            self.conversation.add(m)
        if final_text:
            self.conversation.add({"role": "assistant", "content": final_text})

    def _record(self, text: str, reply: Reply, tools: list[dict]) -> None:
        self.conversation.add({"role": "user", "content": text})
        self.conversation.add({"role": "assistant", "content": reply.text})
        self.conversation.turns.append(Turn(text, reply.text, reply.origin, tools))

    def _finish(self, text: str, reply: Reply, tools: list[dict], t0: float, timings: dict) -> None:
        timings["total_ms"] = (time.perf_counter() - t0) * 1000
        reply.timings = {k: round(v, 1) for k, v in timings.items()}
        if not self.conversation.turns or self.conversation.turns[-1].user != text:
            self.conversation.turns.append(Turn(text, reply.text, reply.origin, tools))
        self.bus.publish("assistant_message", text=reply.text, origin=reply.origin, sources=reply.sources,
                         timings=reply.timings, pending=reply.pending_confirmation)
        for hook in self.on_turn:
            try:
                asyncio.ensure_future(hook(text, reply))
            except Exception:  # noqa: BLE001
                log.exception("turn hook failed")
        log.info("turn %r -> %r %s", text, reply.text, reply.timings)


_ACTION_WORDS = re.compile(
    r"\b(open|close|play|pause|search|find|grab|get|read|check|put|add|create|make|send|text|message|call|email|mail|"
    r"reply|write|type|save|delete|move|copy|rename|remind|set|turn|start|stop|book|schedule|share|forward|download|"
    r"show|tell|summari[sz]e|translate|note)\b", re.I)


def _is_multistep(text: str) -> bool:
    """'grab my flight from Gmail, put it on my calendar and text Mom' → True (several actions chained)."""
    return len(_ACTION_WORDS.findall(text)) >= 2 and bool(re.search(r"\b(and|then|after that|also)\b|,", text, re.I))


def _dedupe_sources(sources: list[dict]) -> list[dict]:
    seen, out = set(), []
    for s in sources:
        if s.get("url") not in seen:
            seen.add(s.get("url"))
            out.append(s)
    return out


def summarize_tools(tools: list[dict]) -> str:
    return "; ".join(f"{t['name']}({t.get('args')}) -> {t.get('message')}" for t in tools)


__all__ = ["Orchestrator", "Reply", "Executor", "summarize_tools", "Any"]
