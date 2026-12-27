"""Fallback tool-call parsing for models that print JSON instead of using native tool calls.

Accepted shapes (bare or inside ```json fences / <tool_call> tags):
  {"tool": "open_application", "arguments": {"application": "chrome"}}
  {"name": "open_application", "arguments": {...}}   (also "parameters"/"args")
  [ {...}, {...} ]
"""
from __future__ import annotations

import json
import re

from .base import ToolCall

_FENCE = re.compile(r"```(?:json|tool_call)?\s*(.*?)```", re.S)
_TAG = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S)


def _to_call(obj) -> ToolCall | None:
    if not isinstance(obj, dict):
        return None
    if "function" in obj and isinstance(obj["function"], dict):
        obj = obj["function"]
    name = obj.get("tool") or obj.get("name") or obj.get("tool_name")
    args = obj.get("arguments", obj.get("parameters", obj.get("args", {})))
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            args = {}
    if not isinstance(name, str) or not isinstance(args, dict):
        return None
    return ToolCall(name=name.strip(), arguments=args)


def _balanced_json_objects(text: str) -> list[str]:
    out, depth, start, in_str, esc = [], 0, -1, False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            if depth == 0:
                start = i
            depth += 1
        elif ch in "}]" and depth:
            depth -= 1
            if depth == 0 and start >= 0:
                out.append(text[start : i + 1])
    return out


def parse_tool_calls(text: str, known: set[str] | None = None) -> list[ToolCall]:
    if not text or ("{" not in text):
        return []
    candidates = _TAG.findall(text) + _FENCE.findall(text) + _balanced_json_objects(text)
    calls: list[ToolCall] = []
    for c in candidates:
        try:
            obj = json.loads(c)
        except json.JSONDecodeError:
            continue
        items = obj if isinstance(obj, list) else [obj]
        for it in items:
            call = _to_call(it)
            if call and (known is None or call.name in known):
                calls.append(call)
        if calls:
            break
    return calls


def looks_like_tool_json(text: str) -> bool:
    t = text.lstrip()
    return t.startswith("{") or t.startswith("```") or t.startswith("<tool_call>") or t.startswith("[{")
