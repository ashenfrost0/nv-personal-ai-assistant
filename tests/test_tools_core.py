"""Tool registry, validation, risk policy, confirmation classifier, JSON tool-call parsing, speech cleanup."""
from __future__ import annotations

import pytest

from nv.ai.parsing import parse_tool_calls
from nv.core.speech import SentenceStreamer, clean_for_speech
from nv.tools.base import Risk, Tool, ToolResult, obj
from nv.tools.confirm import classify_reply
from nv.tools.registry import ToolError, ToolRegistry


async def _noop(**kw):
    return ToolResult(True, "ok")


def make_registry() -> ToolRegistry:
    r = ToolRegistry()
    r.register(Tool("set_volume", "vol", obj({"level": {"type": "integer", "minimum": 0, "maximum": 100}}), _noop))
    r.register(Tool("delete_file", "del", obj({"path": {"type": "string"}}, ["path"]), _noop, risk=Risk.CONFIRM))
    r.register(Tool("close_application", "close", obj({"application": {"type": "string"}}, ["application"]), _noop,
                    risk_fn=lambda a: Risk.BLOCKED if a["application"] == "lsass" else Risk.SAFE))
    return r


def test_validation_and_coercion():
    r = make_registry()
    v = r.validate("set_volume", {"level": "40"})
    assert v.args == {"level": 40} and v.risk is Risk.SAFE
    with pytest.raises(ToolError):
        r.validate("set_volume", {"level": 400})
    with pytest.raises(ToolError, match="Unknown tool"):
        r.validate("make_coffee", {})
    with pytest.raises(ToolError, match="BLOCKED"):
        r.validate("run_shell_command", {"cmd": "format c:"})
    with pytest.raises(ToolError):
        r.validate("delete_file", {})  # missing required


def test_risk_levels():
    r = make_registry()
    assert r.validate("delete_file", {"path": "x"}).risk is Risk.CONFIRM
    assert r.validate("close_application", {"application": "lsass"}).risk is Risk.BLOCKED
    assert r.validate("close_application", {"application": "chrome"}).risk is Risk.SAFE


def test_extra_args_dropped():
    r = make_registry()
    assert r.validate("set_volume", {"level": 10, "bogus": 1}).args == {"level": 10}


@pytest.mark.parametrize("text,expected", [
    ("yes", "yes"), ("Yeah go ahead", "yes"), ("do it", "yes"), ("ok", "yes"), ("N-V, yes please", "yes"),
    ("no", "no"), ("cancel", "no"), ("don't", "no"), ("wait", "no"), ("nevermind", "no"),
    ("what's the weather", None), ("open chrome", None),
])
def test_confirm_classifier(text, expected):
    assert classify_reply(text) == expected


def test_parse_json_tool_calls():
    calls = parse_tool_calls('{"tool": "open_application", "arguments": {"application": "chrome"}}')
    assert calls[0].name == "open_application" and calls[0].arguments == {"application": "chrome"}
    calls = parse_tool_calls('```json\n[{"name":"a","arguments":{}},{"name":"b","parameters":{"x":1}}]\n```')
    assert [c.name for c in calls] == ["a", "b"] and calls[1].arguments == {"x": 1}
    assert parse_tool_calls("<tool_call>{\"name\": \"x\", \"arguments\": \"{\\\"q\\\": 1}\"}</tool_call>")[0].arguments == {"q": 1}
    assert parse_tool_calls("Just text, no tools.") == []
    assert parse_tool_calls('{"tool": "nope", "arguments": {}}', known={"yes"}) == []


def test_clean_for_speech():
    s = clean_for_speech("**Done.** See [ST](https://st.com) and https://x.y/z\n- one\n- two\nFormula: \\( V_{out} = D \\cdot V_{in} \\)")
    assert "http" not in s and "**" not in s and "\\" not in s and "{" not in s
    assert "ST" in s and "one." in s


def test_sentence_streamer():
    st = SentenceStreamer()
    out = []
    for piece in ["Chrome is ", "open, Boss. The weather", " is sunny today. And"]:
        out += st.feed(piece)
    out += st.flush()
    assert out == ["Chrome is open, Boss.", "The weather is sunny today.", "And"]
