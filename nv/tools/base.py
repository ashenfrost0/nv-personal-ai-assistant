"""Tool definitions. The LLM can only ever invoke registered tools with schema-valid arguments."""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


class Risk(str, enum.Enum):
    SAFE = "safe"          # run immediately
    CONFIRM = "confirm"    # ask the user first
    BLOCKED = "blocked"    # never run


@dataclass
class ToolResult:
    ok: bool
    message: str                      # short human-readable outcome (also used for direct replies)
    data: dict[str, Any] = field(default_factory=dict)
    say: str | None = None            # optional ready-to-speak confirmation for direct replies
    sources: list[dict] = field(default_factory=list)
    terminal: bool = False            # failure message meant for the user verbatim (e.g. "Your phone is offline")

    def for_llm(self) -> dict:
        out: dict[str, Any] = {"ok": self.ok, "result": self.message}
        if self.data:
            out["data"] = self.data
        if self.sources:
            out["sources"] = [{"n": i + 1, "title": s.get("title"), "url": s.get("url")} for i, s in enumerate(self.sources)]
        return out


Handler = Callable[..., Awaitable[ToolResult]]
RiskFn = Callable[[dict], Risk]
DescribeFn = Callable[[dict], str]


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict                   # JSON schema (type=object)
    handler: Handler
    risk: Risk = Risk.SAFE
    risk_fn: RiskFn | None = None      # escalate risk based on arguments (e.g. unknown process → CONFIRM)
    describe: DescribeFn | None = None # human description of the action for confirmation prompts
    device: str = "laptop"             # which device executes it: laptop | phone
    category: str = "general"
    direct_reply: bool = False         # success result may be spoken directly without a 2nd LLM call

    def effective_risk(self, args: dict) -> Risk:
        if self.risk is Risk.BLOCKED:
            return Risk.BLOCKED
        if self.risk_fn:
            r = self.risk_fn(args)
            order = [Risk.SAFE, Risk.CONFIRM, Risk.BLOCKED]
            return max(self.risk, r, key=order.index)
        return self.risk

    def action_text(self, args: dict) -> str:
        if self.describe:
            return self.describe(args)
        if args:
            return f"{self.name.replace('_', ' ')} ({', '.join(f'{k}={v}' for k, v in args.items())})"
        return self.name.replace("_", " ")

    def schema_for_llm(self) -> dict:
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": self.parameters},
        }


def obj(properties: dict, required: list[str] | None = None) -> dict:
    """Helper to build an object JSON schema."""
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}
