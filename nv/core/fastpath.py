"""Fast intent router: common, unambiguous commands map straight to a structured tool call — no LLM round trip.

The calls still go through schema validation + the risk/permission check + the normal executor, and are recorded in the
conversation so follow-ups ("actually open it again") keep working. Anything not matched here goes to the LLM.
"""
from __future__ import annotations

import re
from typing import Callable

from ..voice.wake import strip_wake

_FILLER = re.compile(r"^\W*((okay|ok|alright|so|now|and|then|yeah|um|uh|actually|hey|please|just|go ahead and|"
                     r"can you|could you|would you|will you)[\s,]+)+", re.I)
_TAIL = re.compile(r"[\s,]*(please|for me|now|right now|thanks|thank you)?[\s.!?]*$", re.I)

Rule = tuple[re.Pattern, Callable[[re.Match], list[tuple[str, dict]] | None]]


def _num(s: str) -> int | None:
    words = {"zero": 0, "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
             "eighty": 80, "ninety": 90, "hundred": 100, "a hundred": 100, "max": 100, "maximum": 100, "full": 100,
             "half": 50}
    s = s.strip().lower().rstrip("%").replace(" percent", "")
    if s.isdigit():
        return int(s)
    return words.get(s)


class FastPath:
    def __init__(self, app_exists: Callable[[str], bool] | None = None):
        self.app_exists = app_exists or (lambda name: False)
        M = re.I
        self.rules: list[Rule] = [
            (re.compile(r"^(learn|remember|register|train on|enroll) my voice$|^(recognise|recognize) my voice$|^voice (id|enrollment|training)$", M),
             lambda m: [("learn_my_voice", {})]),
            (re.compile(r"^(forget|delete|reset) my voice( profile)?$", M), lambda m: [("forget_my_voice", {})]),
            (re.compile(r"^(start |begin |enable |turn on )?(dictation|dictation mode|dictate)( mode)?$|^type (what|everything) i say$|^take dictation$", M),
             lambda m: [("start_dictation", {})]),
            (re.compile(r"^(stop|end|finish) (dictation|dictating)$", M), lambda m: [("stop_dictation", {})]),
            (re.compile(r"^(what'?s|what is|read|describe)( on)?( my| the)? screen( say)?$|^what do you see( on (my|the) screen)?$", M),
             lambda m: [("look_at_screen", {"question": "what's on the screen", "target": "screen"})]),
            (re.compile(r"^(let me show you( something)?|look at this|circle (this|something)|check this out)$", M),
             lambda m: [("select_screen_area", {"question": ""})]),
            (re.compile(r"^(open|launch|start)( a)? (new )?(google )?(doc|document|sheet|spreadsheet|slides?)$", M),
             lambda m: [("open_web_app", {"app": "google " + {"document": "docs", "doc": "docs", "spreadsheet": "sheets",
                                                              "sheet": "sheets", "slide": "slides", "slides": "slides"}[m.group(5).lower()]})]),
            (re.compile(r"^ask (chatgpt|chat gpt|claude) (?P<q>.{3,200})$", M),
             lambda m: [("ask_ai_app", {"app": "claude" if "claude" in m.group(1).lower() else "chatgpt", "prompt": m["q"]})]),
            (re.compile(r"^(take|click|snap)( a| my)? (photo|picture|pic|selfie)( of me)?( with (the )?(laptop|webcam|camera))?$", M),
             lambda m: [("camera_photo", {"countdown": 2})]),
            (re.compile(r"^(turn on|enable|start) presence( mode)?$", M), lambda m: [("presence_mode", {"on": True})]),
            (re.compile(r"^(turn off|disable|stop) presence( mode)?$", M), lambda m: [("presence_mode", {"on": False})]),
            (re.compile(r"^remember (this|that|it)$", M), lambda m: [("remember", {"text": ""})]),
            (re.compile(r"^forget (about )?(?P<w>.{2,60})$", M), lambda m: [("forget", {"what": m["w"]})]),
            (re.compile(r"^(shut ?down|turn off|power off)( the| my)?( laptop| computer| pc| system)?$", M),
             lambda m: [("shutdown_computer", {})]),
            (re.compile(r"^(restart|reboot)( the| my)?( laptop| computer| pc| system)?$", M), lambda m: [("restart_computer", {})]),
            (re.compile(r"^(go offline|go to sleep|sleep mode|stop listening|be quiet|go quiet|go silent|take a break|"
                        r"rest now|offline mode|shut up|that'?s all|that'?ll be all|dismissed|good ?night)$", M),
             lambda m: [("go_offline", {})]),
            (re.compile(r"^put (the |my )?(laptop|computer|pc) to sleep$", M), lambda m: [("sleep_computer", {})]),
            (re.compile(r"^remember (that )?(?P<t>.{4,200})$", M), lambda m: [("remember", {"text": m["t"]})]),
            (re.compile(r"^(pause|stop)( the)?( music| song| playback| track| video| spotify| it)?$", M),
             lambda m: [("control_media", {"action": "pause"})]),
            (re.compile(r"^(resume|continue|unpause)( the)?( music| song| playback| track| it)?$|^play( some)?( the)? music$|^play something$|^play it$", M),
             lambda m: [("play_music", {})]),
            (re.compile(r"^(next|skip)( the)?( song| track| one| this)?$|^skip (it|this)$|^play (the )?next (song|track)$", M),
             lambda m: [("control_media", {"action": "next"})]),
            (re.compile(r"^(previous|last)( the)?( song| track| one)?$|^go back a (song|track)$|^play (the )?previous (song|track)$", M),
             lambda m: [("control_media", {"action": "previous"})]),
            (re.compile(r"^play (?P<q>.{2,60}?) on youtube$", M), lambda m: [("play_youtube", {"query": m["q"]})]),
            (re.compile(r"^(search|look up|find) (?P<q>.{2,60}?) on (?P<s>youtube|google|maps|amazon|flipkart|github|wikipedia)$", M),
             lambda m: [("browser_search", {"query": m["q"], "site": m["s"].lower()})]),
            (re.compile(r"^(search|look up)( on)? (?P<s>youtube|google|maps|amazon|flipkart|github|wikipedia)( for)? (?P<q>.{2,60})$", M),
             lambda m: [("browser_search", {"query": m["q"], "site": m["s"].lower()})]),
            (re.compile(r"^(open )?(a )?new tab$", M), lambda m: [("browser_tab", {"action": "new"})]),
            (re.compile(r"^close (this |the )?tab$", M), lambda m: [("browser_tab", {"action": "close"})]),
            (re.compile(r"^(reopen|restore)( the)?( last| closed)? tab$", M), lambda m: [("browser_tab", {"action": "reopen"})]),
            (re.compile(r"^(refresh|reload)( the)?( page| tab)?$", M), lambda m: [("browser_tab", {"action": "refresh"})]),
            (re.compile(r"^(go )?back$", M), lambda m: [("browser_tab", {"action": "back"})]),
            (re.compile(r"^(next|switch) tab$", M), lambda m: [("browser_tab", {"action": "next"})]),
            (re.compile(r"^(switch|go) to (?P<app>[\w .+&'-]{2,30})$", M),
             lambda m: [("focus_app", {"application": m["app"]})] if self.app_exists(m["app"]) else None),
            (re.compile(r"^undo( that| it)?$", M), lambda m: [("edit_text", {"action": "undo"})]),
            (re.compile(r"^redo( that| it)?$", M), lambda m: [("edit_text", {"action": "redo"})]),
            (re.compile(r"^save( it| this| the file)?$", M), lambda m: [("edit_text", {"action": "save"})]),
            (re.compile(r"^select all$", M), lambda m: [("edit_text", {"action": "select_all"})]),
            (re.compile(r"^(clear|delete|erase) (it all|everything|all( of)? (it|the text))$", M), lambda m: [("edit_text", {"action": "delete_all"})]),
            (re.compile(r"^(copy|paste|cut)( it| that| this)?$", M), lambda m: [("edit_text", {"action": m.group(1).lower()})]),
            (re.compile(r"^play (?P<q>.{2,60}?)( on spotify)?$", M),
             lambda m: [("play_music", {"query": m["q"]})]),
            (re.compile(r"^(turn )?(the )?volume up$|^(louder|turn it up|increase (the )?volume|raise (the )?volume)$", M),
             lambda m: [("set_volume", {"change": 10})]),
            (re.compile(r"^(turn )?(the )?volume down$|^(quieter|softer|turn it down|decrease (the )?volume|lower (the )?volume)$", M),
             lambda m: [("set_volume", {"change": -10})]),
            (re.compile(r"^(set |turn |change )?(the )?volume (to |at )?(?P<n>\d{1,3}%?|[a-z ]+?)( percent)?$", M),
             lambda m: [("set_volume", {"level": _num(m["n"])})] if _num(m["n"]) is not None else None),
            (re.compile(r"^(mute|silence)( the)?( sound| audio| volume| laptop| it)?$", M), lambda m: [("set_volume", {"mute": True})]),
            (re.compile(r"^unmute( the)?( sound| audio| volume| laptop| it)?$", M), lambda m: [("set_volume", {"mute": False})]),
            (re.compile(r"^(take|grab|capture)( a)? screenshot$|^screenshot$", M), lambda m: [("take_screenshot", {})]),
            (re.compile(r"^lock( the| my)?( computer| laptop| pc| screen| it)?$", M), lambda m: [("lock_computer", {})]),
            (re.compile(r"^(what'?s|what is|give me)( the| my)? (status|system status|status report)$|^status( report)?$", M),
             lambda m: [("get_system_status", {})]),
            (re.compile(r"^(what'?s|what is|how much is)( my| the)? (cpu|processor)( usage| load)?$", M),
             lambda m: [("get_system_status", {"focus": "cpu"})]),
            (re.compile(r"^(what'?s|what is|how much is)( my| the)? (ram|memory)( usage)?$", M),
             lambda m: [("get_system_status", {"focus": "memory"})]),
            (re.compile(r"^(?:(?:what'?s|what is|how much is|how'?s|check|tell me|give me)\s+)?(?:(?:my|the)\s+)?(?:(?:laptop|computer|pc)'?s?\s+)?battery(?:\s+(?:level|status|percentage|percent|left|charge))?(?:\s+of (?:the|my) (?:laptop|computer))?$", M),
             lambda m: [("get_system_status", {"focus": "battery"})]),
            (re.compile(r"^(?:(?:what'?s|what is|how much is|how'?s|check|tell me|give me)\s+)?(?:(?:my|the)\s+)?(?:phone|mobile)'?s?\s+battery(?:\s+(?:level|status|percentage|percent|left|charge))?$|^battery of (?:the|my) phone$", M),
             lambda m: [("phone_battery", {})]),
            (re.compile(r"^(?:(?:what'?s|what is|how much is|how'?s|check|tell me|give me)\s+)?(?:(?:my|the)\s+)?(?:(?:laptop|computer|pc)'?s?\s+)?(?:cpu|processor)(?:\s+(?:usage|load|percentage))?$", M),
             lambda m: [("get_system_status", {"focus": "cpu"})]),
            (re.compile(r"^(?:(?:what'?s|what is|how much is|how'?s|check|tell me|give me)\s+)?(?:(?:my|the)\s+)?(?:(?:laptop|computer|pc)'?s?\s+)?(?:ram|memory)(?:\s+(?:usage|percentage|used))?$", M),
             lambda m: [("get_system_status", {"focus": "memory"})]),
            (re.compile(r"^(?:how much\s+)?(?:(?:what'?s|what is|how much is|how'?s|check|tell me|give me)\s+)?(?:(?:my|the)\s+)?(?:(?:laptop|computer|pc)'?s?\s+)?(?:disk|storage|space)(?:\s+(?:left|free|usage))?$", M),
             lambda m: [("get_system_status", {"focus": "disk"})]),
            (re.compile(r"^(open|launch|start|run|fire up)( up)? (?P<app>[\w .+&'-]{2,40}?)$", M), self._open),
            (re.compile(r"^(close|quit|exit|kill)( the)? (?P<app>[\w .+&'-]{2,40}?)$", M), self._close),
            (re.compile(r"^(open|show)( me)?( your| the)? (dashboard|control panel)$", M), lambda m: [("open_dashboard", {"view": "dashboard"})]),
            (re.compile(r"^(show|open)( me)? (your|the) face$|^show yourself$", M), lambda m: [("open_dashboard", {"view": "face"})]),
            (re.compile(r"^(close|hide)( your| the)? (dashboard|face)$", M), lambda m: [("close_dashboard", {})]),
        ]

    def _open(self, m: re.Match):
        app = m["app"].strip()
        if re.search(r"\b(and|then|with)\b", app, re.I) or app.lower() in ("it", "that", "this"):
            return None  # multi-step / phone / pronoun → let the LLM reason with context
        if app.lower() in ("dashboard", "your dashboard", "the dashboard"):
            return [("open_dashboard", {"view": "dashboard"})]
        ok = getattr(self, "_phone_target", False) or self.app_exists(app)  # phone apps aren't in the laptop index
        return [("open_application", {"application": app})] if ok else None

    def _close(self, m: re.Match):
        app = m["app"].strip()
        if re.search(r"\b(and|then|it|that|this|phone)\b", app, re.I):
            return None
        if app.lower() in ("dashboard", "your dashboard", "the dashboard", "face"):
            return [("close_dashboard", {})]
        return [("close_application", {"application": app})] if self.app_exists(app) else None

    PHONE_MAP = {"camera_photo": "phone_take_photo", "control_media": "phone_media", "set_volume": "phone_volume", "play_music": "phone_play_music",
                 "play_youtube": "phone_youtube", "open_application": "phone_open_app"}
    _LAPTOP = re.compile(r"\s*\b(on|in|from)\s+(the|my)\s+(laptop|computer|pc|desktop)\b", re.I)
    _PHONE = re.compile(r"\s*\b(on|in|from)\s+(the|my)\s+(phone|mobile|cell)\b", re.I)

    def match(self, text: str, origin: str = "laptop") -> list[tuple[str, dict]] | None:
        """Phone-origin requests default to the phone ('play X' plays on the phone) unless the laptop is named;
        laptop-origin requests that name the phone go to the LLM (which picks the phone tool)."""
        woke, rest = strip_wake(text)
        t = rest if woke and rest else text
        t = _TAIL.sub("", _FILLER.sub("", t)).strip()
        wants_laptop = bool(self._LAPTOP.search(t))
        wants_phone = bool(self._PHONE.search(t))
        t = self._PHONE.sub("", self._LAPTOP.sub("", t)).strip()
        self._phone_target = wants_phone or (origin == "phone" and not wants_laptop)
        try:
            out = self._match(t)
        finally:
            self._phone_target = False
        if not out:
            return None
        target_phone = wants_phone or (origin == "phone" and not wants_laptop)
        if not target_phone:
            return out
        mapped = []
        for name, args in out:
            if name == "get_system_status" and args.get("focus") == "battery":
                mapped.append(("phone_battery", {}))
                continue
            if name not in self.PHONE_MAP:
                return None if origin == "phone" and name not in ("get_system_status",) else out
            args = dict(args)
            if name == "control_media":
                args = {"action": args["action"] if args["action"] in ("play", "pause", "next", "previous") else "play_pause"}
            if name == "open_application":
                args = {"app": args["application"]}
            if name == "play_music":
                args = {"query": args.get("query", "")}
            if name == "camera_photo":
                args = {"camera": "front" if "selfie" in t.lower() else "back", "countdown": 3}
            mapped.append((self.PHONE_MAP[name], args))
        return mapped

    def _match(self, t: str) -> list[tuple[str, dict]] | None:
        if not t or (len(t.split()) > 8 and not t.lower().startswith("remember")):
            return None
        for pat, fn in self.rules:
            m = pat.match(t)
            if m:
                out = fn(m)
                if out:
                    return out
        return None
