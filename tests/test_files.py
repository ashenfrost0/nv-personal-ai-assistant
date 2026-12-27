"""File tools on a temp folder: create/rename/copy/move/delete(→Recycle Bin)/search + safety policy."""
import asyncio
from pathlib import Path

import pytest

from nv.computer import files
from nv.tools.base import Risk
from nv.tools.registry import ToolRegistry


@pytest.fixture
def tmp_path():
    """Scratch dir inside the project (pytest's own tmp lives under AppData, which N-V protects)."""
    import shutil
    import uuid
    d = Path(__file__).resolve().parents[1] / "data" / "test_tmp" / uuid.uuid4().hex[:8]
    d.mkdir(parents=True)
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def reg(tmp_path, monkeypatch):
    monkeypatch.setitem(files.PLACES, "desktop", tmp_path)
    monkeypatch.setattr(files, "SEARCH_ROOTS", [tmp_path])
    r = ToolRegistry()
    r.register_all(files.build_tools({"folders": {}}))
    return r


def run(reg, tool_name, **args):
    v = reg.validate(tool_name, args)
    return v, asyncio.run(v.tool.handler(**v.args))


def test_create_rename_copy_move_delete(reg, tmp_path):
    v, r = run(reg, "create_folder", path="Projects/EEE project")
    assert r.ok and (tmp_path / "Projects/EEE project").is_dir() and v.risk is Risk.SAFE
    v, r = run(reg, "create_file", path="notes.txt", content="hello")
    assert r.ok and (tmp_path / "notes.txt").read_text() == "hello"
    _, r = run(reg, "create_file", path="notes.txt", content="x")
    assert not r.ok  # no silent overwrite
    assert reg.validate("create_file", {"path": "notes.txt", "overwrite": True}).risk is Risk.CONFIRM
    _, r = run(reg, "rename_path", path=str(tmp_path / "notes.txt"), new_name="todo.txt")
    assert r.ok and (tmp_path / "todo.txt").exists()
    _, r = run(reg, "copy_path", path=str(tmp_path / "todo.txt"), destination=str(tmp_path / "Projects"))
    assert r.ok and (tmp_path / "Projects/todo.txt").exists()
    _, r = run(reg, "move_path", path=str(tmp_path / "todo.txt"), destination=str(tmp_path / "Projects/EEE project"))
    assert r.ok and (tmp_path / "Projects/EEE project/todo.txt").exists()
    _, r = run(reg, "search_files", name="eee project", kind="folder")
    assert r.ok and r.data["matches"][0]["path"].endswith("EEE project")
    v = reg.validate("delete_path", {"path": str(tmp_path / "Projects/todo.txt")})
    assert v.risk is Risk.CONFIRM  # deletes always ask first
    r = asyncio.run(v.tool.handler(**v.args))
    assert r.ok and not (tmp_path / "Projects/todo.txt").exists() and "Recycle Bin" in r.say


def test_protected_locations(reg):
    assert reg.validate("delete_path", {"path": "C:/Windows/System32"}).risk is Risk.BLOCKED
    _, r = run(reg, "create_folder", path="C:/Program Files/evil")
    assert not r.ok
    assert reg.validate("move_path", {"path": "*.txt", "destination": "x"}).risk is Risk.CONFIRM  # bulk
