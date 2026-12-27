"""File tools: create / rename / move / copy / delete (Recycle Bin) / search / open.

Safety: deletions always go to the Recycle Bin (send2trash). Overwrites, bulk operations and deletes are CONFIRM.
System locations (Windows, Program Files, ProgramData, AppData…) are BLOCKED.
"""
from __future__ import annotations

import asyncio
import fnmatch
import os
import shutil
import subprocess
import time
from pathlib import Path

from ..tools.base import Risk, Tool, ToolResult, obj

HOME = Path.home()


def _known(folder_id_name: str, fallback: str) -> Path:
    try:
        from win32com.shell import shell, shellcon  # type: ignore

        return Path(shell.SHGetKnownFolderPath(getattr(shellcon, folder_id_name)))
    except Exception:  # noqa: BLE001
        return HOME / fallback


PLACES = {
    "desktop": _known("FOLDERID_Desktop", "Desktop"),
    "documents": _known("FOLDERID_Documents", "Documents"),
    "downloads": _known("FOLDERID_Downloads", "Downloads"),
    "pictures": _known("FOLDERID_Pictures", "Pictures"),
    "music": _known("FOLDERID_Music", "Music"),
    "videos": _known("FOLDERID_Videos", "Videos"),
    "home": HOME,
}
PROTECTED = [Path(os.environ.get("SystemRoot", r"C:\Windows")), Path(r"C:\Program Files"), Path(r"C:\Program Files (x86)"),
             Path(r"C:\ProgramData"), HOME / "AppData", Path(r"C:\$Recycle.Bin"), Path(r"C:\System Volume Information"),
             Path(r"C:\Recovery"), Path(r"C:\Boot")]
SEARCH_ROOTS = [PLACES["desktop"], PLACES["documents"], PLACES["downloads"], HOME / "OneDrive", HOME / "Projects",
                HOME / "source", HOME]
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "AppData", "site-packages", ".gradle", "build",
             "dist", ".cache", "$RECYCLE.BIN", ".idea", ".vscode"}


def resolve(p: str, base: str | None = None) -> Path:
    """'desktop/notes.txt', '~/x', 'my documents', 'C:/...' → absolute path. Bare names land on the Desktop."""
    s = (p or "").strip().strip('"').replace("\\", "/")
    low = s.lower()
    for name, root in PLACES.items():
        for prefix in (f"my {name}/", f"{name}/", f"~/{name}/"):
            if low.startswith(prefix):
                return (root / s[len(prefix):]).resolve()
        if low in (name, f"my {name}", f"the {name}"):
            return root
    path = Path(os.path.expandvars(os.path.expanduser(s)))
    if path.is_absolute():
        return path.resolve()
    root = PLACES.get((base or "desktop").lower().replace("my ", ""), PLACES["desktop"])
    return (root / path).resolve()


def protected(path: Path) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return True
    if rp == Path(rp.anchor) or rp == HOME:
        return True
    return any(rp == pp or pp in rp.parents for pp in PROTECTED)


def _is_glob(s: str) -> bool:
    return any(ch in s for ch in "*?[")


def search(name: str, kind: str = "any", limit: int = 10, max_seconds: float = 4.0) -> list[dict]:
    """Fuzzy-ish name search under the user's folders (depth-limited, skips junk dirs)."""
    pat = name.lower().strip()
    toks = [t for t in pat.replace("_", " ").replace("-", " ").split() if t not in ("my", "the", "folder", "file", "project")]
    hits: list[tuple[int, Path]] = []
    seen: set[Path] = set()
    t0 = time.time()
    for root in SEARCH_ROOTS:
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            depth = len(Path(dirpath).relative_to(root).parts)
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".") and depth < 5]
            entries = ([(d, True) for d in dirnames] if kind in ("any", "folder") else []) + \
                      ([(f, False) for f in filenames] if kind in ("any", "file") else [])
            for nm, is_dir in entries:
                low = nm.lower()
                score = 0
                if _is_glob(pat):
                    score = 3 if fnmatch.fnmatch(low, pat) else 0
                elif low == pat or Path(low).stem == pat:
                    score = 5
                elif toks and all(t in low for t in toks):
                    score = 3 + (1 if is_dir else 0)
                if score:
                    full = Path(dirpath) / nm
                    if full not in seen:
                        seen.add(full)
                        hits.append((score - depth * 0.1, full))
            if time.time() - t0 > max_seconds:
                break
    hits.sort(key=lambda h: -h[0])
    return [{"path": str(p), "type": "folder" if p.is_dir() else "file"} for _, p in hits[:limit]]


def build_tools(aliases: dict | None = None) -> list[Tool]:
    folder_aliases = {k.lower(): v for k, v in ((aliases or {}).get("folders") or {}).items()}

    def find_target(q: str) -> Path | None:
        q2 = q.lower().strip()
        for k, v in folder_aliases.items():
            if k in q2:
                return Path(v)
        p = resolve(q)
        if p.exists():
            return p
        res = search(q, limit=1)
        return Path(res[0]["path"]) if res else None

    async def create_folder(path: str) -> ToolResult:
        p = resolve(path)
        if protected(p):
            return ToolResult(False, f"{p} is a protected system location.")
        await asyncio.to_thread(p.mkdir, parents=True, exist_ok=True)
        return ToolResult(True, f"created folder {p}", {"path": str(p)}, say=f"Folder {p.name} is ready.")

    async def create_file(path: str, content: str = "", overwrite: bool = False) -> ToolResult:
        p = resolve(path)
        if protected(p):
            return ToolResult(False, f"{p} is a protected system location.")
        if p.exists() and not overwrite:
            return ToolResult(False, f"{p.name} already exists — ask me to overwrite it if you're sure.")
        p.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(p.write_text, content, "utf-8")
        return ToolResult(True, f"wrote {p} ({len(content)} chars)", {"path": str(p)}, say=f"Created {p.name}.")

    async def rename_path(path: str, new_name: str) -> ToolResult:
        src = find_target(path)
        if not src or not src.exists():
            return ToolResult(False, f"I couldn't find {path}.")
        dst = src.with_name(new_name)
        if protected(src) or protected(dst):
            return ToolResult(False, "That's a protected system location.")
        if dst.exists():
            return ToolResult(False, f"{new_name} already exists there.")
        await asyncio.to_thread(src.rename, dst)
        return ToolResult(True, f"renamed {src} → {dst}", {"path": str(dst)}, say=f"Renamed to {new_name}.")

    async def move_path(path: str, destination: str, overwrite: bool = False) -> ToolResult:
        src = find_target(path)
        if not src or not src.exists():
            return ToolResult(False, f"I couldn't find {path}.")
        dst_dir = resolve(destination)
        dst = dst_dir / src.name if dst_dir.is_dir() or not dst_dir.suffix else dst_dir
        if protected(src) or protected(dst):
            return ToolResult(False, "That's a protected system location.")
        if dst.exists() and not overwrite:
            return ToolResult(False, f"{dst.name} already exists at the destination.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.move, str(src), str(dst))
        return ToolResult(True, f"moved {src} → {dst}", {"path": str(dst)}, say=f"Moved {src.name}.")

    async def copy_path(path: str, destination: str, overwrite: bool = False) -> ToolResult:
        src = find_target(path)
        if not src or not src.exists():
            return ToolResult(False, f"I couldn't find {path}.")
        dst_dir = resolve(destination)
        dst = dst_dir / src.name if dst_dir.is_dir() or not dst_dir.suffix else dst_dir
        if protected(dst):
            return ToolResult(False, "That's a protected system location.")
        if dst.exists() and not overwrite:
            return ToolResult(False, f"{dst.name} already exists at the destination.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            await asyncio.to_thread(shutil.copytree, src, dst, dirs_exist_ok=overwrite)
        else:
            await asyncio.to_thread(shutil.copy2, src, dst)
        return ToolResult(True, f"copied {src} → {dst}", {"path": str(dst)}, say=f"Copied {src.name}.")

    async def delete_path(path: str) -> ToolResult:
        from send2trash import send2trash

        targets = [Path(h["path"]) for h in search(path, limit=50)] if _is_glob(path) else [find_target(path)]
        targets = [t for t in targets if t and t.exists()]
        if not targets:
            return ToolResult(False, f"I couldn't find {path}.")
        if any(protected(t) for t in targets):
            return ToolResult(False, "That's a protected system location — not deleting it.")
        for t in targets:
            await asyncio.to_thread(send2trash, str(t))
        names = ", ".join(t.name for t in targets[:3]) + (f" and {len(targets) - 3} more" if len(targets) > 3 else "")
        return ToolResult(True, f"moved to Recycle Bin: {[str(t) for t in targets]}", say=f"{names} went to the Recycle Bin.")

    async def search_files(name: str, kind: str = "any") -> ToolResult:
        res = await asyncio.to_thread(search, name, kind, 8)
        if not res:
            return ToolResult(False, f"Nothing matching {name} in your folders.")
        return ToolResult(True, f"{len(res)} matches", {"matches": res})

    async def open_path(path: str, with_app: str = "default") -> ToolResult:
        p = find_target(path)
        if not p or not p.exists():
            return ToolResult(False, f"I couldn't find {path}.")
        if with_app in ("vscode", "vs code", "code"):
            code = shutil.which("code") or shutil.which("code.cmd")
            if not code:
                return ToolResult(False, "VS Code's command line isn't on PATH.")
            await asyncio.to_thread(subprocess.Popen, [code, str(p)], creationflags=subprocess.CREATE_NO_WINDOW)
            return ToolResult(True, f"opened {p} in VS Code", {"path": str(p)}, say=f"{p.name} is open in VS Code.")
        if with_app == "explorer" and p.is_file():
            await asyncio.to_thread(subprocess.Popen, ["explorer", "/select,", str(p)])
        else:
            await asyncio.to_thread(os.startfile, str(p))  # type: ignore[attr-defined]
        return ToolResult(True, f"opened {p}", {"path": str(p)}, say=f"Opened {p.name}.")

    def move_risk(a: dict) -> Risk:
        if a.get("overwrite") or _is_glob(a.get("path", "")):
            return Risk.CONFIRM
        return Risk.SAFE

    def delete_risk(a: dict) -> Risk:
        try:
            return Risk.BLOCKED if protected(resolve(a.get("path", ""))) and resolve(a.get("path", "")).exists() else Risk.CONFIRM
        except Exception:  # noqa: BLE001
            return Risk.CONFIRM

    P = {"type": "string", "description": "Path or name: 'notes.txt' (Desktop), 'documents/report.docx', 'C:/x', or a search name"}
    return [
        Tool("create_folder", "Create a folder (default location: Desktop).", obj({"path": P}, ["path"]), create_folder,
             category="files", direct_reply=True, describe=lambda a: f"create folder {a.get('path')}"),
        Tool("create_file", "Create a text/code file with optional content.",
             obj({"path": P, "content": {"type": "string"}, "overwrite": {"type": "boolean"}}, ["path"]), create_file,
             category="files", direct_reply=True, risk_fn=lambda a: Risk.CONFIRM if a.get("overwrite") else Risk.SAFE,
             describe=lambda a: f"{'overwrite' if a.get('overwrite') else 'create'} file {a.get('path')}"),
        Tool("rename_path", "Rename a file or folder.", obj({"path": P, "new_name": {"type": "string"}}, ["path", "new_name"]),
             rename_path, category="files", direct_reply=True),
        Tool("move_path", "Move a file or folder to another folder.",
             obj({"path": P, "destination": P, "overwrite": {"type": "boolean"}}, ["path", "destination"]), move_path,
             category="files", direct_reply=True, risk_fn=move_risk,
             describe=lambda a: f"move {a.get('path')} to {a.get('destination')}"),
        Tool("copy_path", "Copy a file or folder.",
             obj({"path": P, "destination": P, "overwrite": {"type": "boolean"}}, ["path", "destination"]), copy_path,
             category="files", direct_reply=True, risk_fn=move_risk,
             describe=lambda a: f"copy {a.get('path')} to {a.get('destination')}"),
        Tool("delete_path", "Delete a file or folder (goes to the Recycle Bin). Wildcards allowed.",
             obj({"path": P}, ["path"]), delete_path, risk=Risk.CONFIRM, risk_fn=delete_risk, category="files",
             direct_reply=True, describe=lambda a: f"move {a.get('path')} to the Recycle Bin"),
        Tool("search_files", "Find files or folders by name in the user's folders.",
             obj({"name": {"type": "string"}, "kind": {"type": "string", "enum": ["any", "file", "folder"]}}, ["name"]),
             search_files, category="files"),
        Tool("open_path", "Open a file or folder (e.g. 'my EEE project'); with_app='vscode' opens it in VS Code.",
             obj({"path": P, "with_app": {"type": "string", "enum": ["default", "vscode", "explorer"]}}, ["path"]),
             open_path, category="files", direct_reply=True),
    ]
