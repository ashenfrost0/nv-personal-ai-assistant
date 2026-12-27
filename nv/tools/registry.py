"""Tool registry + JSON-schema validation + permission policy."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Iterable

import jsonschema

from .base import Risk, Tool

log = logging.getLogger("nv.tools")

# Things N-V must never do, even if a model hallucinates a tool for it.
BLOCKED_TOOL_PATTERNS = [
    r"format", r"registry", r"regedit", r"antivirus", r"defender", r"firewall", r"uac",
    r"bitlocker", r"bios", r"partition", r"diskpart", r"bypass", r"root", r"jailbreak",
    r"shell", r"powershell", r"cmd", r"exec", r"run_command", r"terminal_command",
]


class ToolError(Exception):
    pass


@dataclass
class ValidatedCall:
    tool: Tool
    args: dict
    risk: Risk


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool {tool.name}")
        jsonschema.Draft7Validator.check_schema(tool.parameters)
        self._tools[tool.name] = tool
        return tool

    def register_all(self, tools: Iterable[Tool]) -> None:
        for t in tools:
            self.register(t)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def schemas(self) -> list[dict]:
        return [t.schema_for_llm() for t in self._tools.values() if t.risk is not Risk.BLOCKED]

    def validate(self, name: str, args: dict | None) -> ValidatedCall:
        """Schema validation + risk evaluation. Raises ToolError with an LLM-readable message."""
        args = dict(args or {})
        tool = self._tools.get(name)
        if tool is None:
            if any(re.search(p, name, re.I) for p in BLOCKED_TOOL_PATTERNS):
                raise ToolError(f"BLOCKED: '{name}' is not allowed. N-V never runs shell commands or touches system security.")
            raise ToolError(f"Unknown tool '{name}'. Available: {', '.join(self.names())}")
        # Small models sometimes send numbers as strings / drop nulls — coerce gently before validating.
        args = _coerce(args, tool.parameters)
        try:
            jsonschema.validate(args, tool.parameters)
        except jsonschema.ValidationError as e:
            raise ToolError(f"Invalid arguments for {name}: {e.message}") from None
        risk = tool.effective_risk(args)
        return ValidatedCall(tool, args, risk)


def _coerce(args: dict, schema: dict) -> dict:
    props = schema.get("properties", {})
    out = {}
    for k, v in args.items():
        if v is None:
            continue
        if k not in props:
            if schema.get("additionalProperties") is False:
                continue  # drop hallucinated extra args rather than failing
            out[k] = v
            continue
        t = props[k].get("type")
        try:
            if t == "integer" and isinstance(v, (str, float)):
                v = int(float(v))
            elif t == "number" and isinstance(v, str):
                v = float(v)
            elif t == "boolean" and isinstance(v, str):
                v = v.strip().lower() in ("true", "yes", "1", "on")
            elif t == "string" and isinstance(v, (int, float)):
                v = str(v)
            elif t == "array" and isinstance(v, str):
                v = [v]
        except ValueError:
            pass
        if "enum" in props[k] and isinstance(v, str):
            low = {str(e).lower(): e for e in props[k]["enum"]}
            v = low.get(v.lower(), v)
        out[k] = v
    return out
