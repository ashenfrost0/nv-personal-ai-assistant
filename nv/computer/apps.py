"""App resolver + launcher/closer for Windows.

Index = Start Menu shortcuts (.lnk, both all-users and per-user) + Get-StartApps (Store/UWP apps)
+ config/aliases.yaml. Resolved with exact → alias → fuzzy matching.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import webbrowser
from dataclasses import asdict, dataclass, field
from pathlib import Path

import psutil
from rapidfuzz import fuzz, process

from ..config import DATA_DIR, load_aliases

log = logging.getLogger("nv.apps")

INDEX_FILE = DATA_DIR / "app_index.json"
START_MENU_DIRS = [
    Path(os.environ.get("ProgramData", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
    Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
]
_SKIP = re.compile(r"uninstall|readme|help|documentation|website|release notes|license|manual|support|"
                   r"\bfaq\b|what's new|changelog|report a bug", re.I)

# Never touch these.
CRITICAL_PROCESSES = {
    "system", "csrss.exe", "wininit.exe", "winlogon.exe", "lsass.exe", "services.exe", "smss.exe",
    "svchost.exe", "msmpeng.exe", "dwm.exe", "fontdrvhost.exe", "registry", "securityhealthservice.exe",
    "nissrv.exe", "mpdefendercoreservice.exe", "lsaiso.exe", "sgrmbroker.exe",
}
SELF_PROCESSES = {"python.exe", "pythonw.exe", "ollama.exe", "ollama app.exe", "ollama_llama_server.exe"}


@dataclass
class AppEntry:
    name: str
    appid: str = ""          # AUMID for shell:AppsFolder launch
    lnk: str = ""            # Start Menu shortcut path
    target: str = ""         # resolved exe path
    uri: str = ""
    url: str = ""
    say: str = ""
    processes: list[str] = field(default_factory=list)

    @property
    def display(self) -> str:
        return self.say or self.name


class AppIndex:
    def __init__(self) -> None:
        self.entries: list[AppEntry] = []
        self.aliases = load_aliases().get("apps", {})
        self._lock = threading.Lock()
        self._built_at = 0.0
        self._load_cache()

    # ---------------------------------------------------------------- building
    def _load_cache(self) -> None:
        if INDEX_FILE.exists():
            try:
                raw = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
                self.entries = [AppEntry(**e) for e in raw["entries"]]
                self._built_at = raw.get("built_at", 0)
            except Exception:  # noqa: BLE001
                self.entries = []

    def ensure(self, max_age_s: float = 86400) -> None:
        if not self.entries or time.time() - self._built_at > max_age_s:
            self.rebuild()

    def rebuild(self) -> None:
        with self._lock:
            t = time.perf_counter()
            entries: dict[str, AppEntry] = {}
            shell = None
            try:
                import win32com.client  # type: ignore
                shell = win32com.client.Dispatch("WScript.Shell")
            except Exception:  # noqa: BLE001
                pass
            for root in START_MENU_DIRS:
                if not root.exists():
                    continue
                for lnk in root.rglob("*.lnk"):
                    name = lnk.stem
                    if _SKIP.search(name):
                        continue
                    target = ""
                    if shell is not None:
                        try:
                            target = shell.CreateShortcut(str(lnk)).TargetPath or ""
                        except Exception:  # noqa: BLE001
                            pass
                    procs = [Path(target).name] if target.lower().endswith(".exe") else []
                    entries.setdefault(name.lower(), AppEntry(name=name, lnk=str(lnk), target=target, processes=procs))
            for item in _get_start_apps():
                nm, aid = item.get("Name") or "", item.get("AppID") or ""
                if not nm or _SKIP.search(nm):
                    continue
                e = entries.get(nm.lower())
                if e:
                    e.appid = e.appid or aid
                else:
                    entries[nm.lower()] = AppEntry(name=nm, appid=aid)
            self.entries = sorted(entries.values(), key=lambda e: e.name.lower())
            self._built_at = time.time()
            INDEX_FILE.write_text(json.dumps({"built_at": self._built_at, "entries": [asdict(e) for e in self.entries]},
                                             indent=0), encoding="utf-8")
            log.info("app index: %d apps in %.0fms", len(self.entries), (time.perf_counter() - t) * 1000)

    # ---------------------------------------------------------------- resolving
    @staticmethod
    def normalize(q: str) -> str:
        q = q.lower().strip().strip(".!?")
        q = re.sub(r"^(the|my)\s+", "", q)
        q = re.sub(r"\s+(app|application|program|software|browser)$", "", q)
        return q.strip()

    def _by_name(self, name: str) -> AppEntry | None:
        low = name.lower()
        for e in self.entries:
            if e.name.lower() == low:
                return e
        cands = [e for e in self.entries if e.name.lower().startswith(low)]
        return min(cands, key=lambda e: len(e.name)) if cands else None

    def resolve(self, query: str) -> AppEntry | None:
        self.ensure()
        q = self.normalize(query)
        if not q:
            return None
        alias = self.aliases.get(q)
        if alias:
            base = self._by_name(alias["match"]) if alias.get("match") else None
            e = AppEntry(**asdict(base)) if base else AppEntry(name=alias.get("say", q))
            e.say = alias.get("say", e.name)
            if alias.get("process"):
                e.processes = list(alias["process"])
            if not base:
                e.uri = alias.get("uri", "")
                e.url = alias.get("url", "")
                exe = alias.get("exe", "")
                if exe and not e.uri and not e.url:
                    e.target = shutil.which(exe) or ""
                if not (e.uri or e.url or e.target):
                    return None  # alias known but app not installed
            elif alias.get("uri") and not (e.lnk or e.appid):
                e.uri = alias["uri"]
            return e
        exact = self._by_name(q)
        if exact and exact.name.lower() == q:
            return exact
        names = [e.name for e in self.entries]
        if names:
            best = process.extractOne(q, names, scorer=fuzz.WRatio, processor=str.lower)
            if best and best[1] >= 86:
                return self.entries[best[2]]
            if exact:
                return exact
            # token containment, e.g. "studio code" → Visual Studio Code
            for e in self.entries:
                if all(tok in e.name.lower() for tok in q.split()):
                    return e
        exe = shutil.which(q.replace(" ", "") + ".exe") or shutil.which(q)
        if exe:
            return AppEntry(name=Path(exe).stem, target=exe, processes=[Path(exe).name])
        return None

    def suggestions(self, query: str, n: int = 3) -> list[str]:
        names = [e.name for e in self.entries]
        return [m[0] for m in process.extract(self.normalize(query), names, scorer=fuzz.WRatio, limit=n)]


def _get_start_apps() -> list[dict]:
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
        data = json.loads(out.stdout or "[]")
        return data if isinstance(data, list) else [data]
    except Exception as e:  # noqa: BLE001
        log.warning("Get-StartApps failed: %s", e)
        return []


# -------------------------------------------------------------------- processes / windows
def _proc_names_running() -> dict[str, list[psutil.Process]]:
    out: dict[str, list[psutil.Process]] = {}
    for p in psutil.process_iter(["name"]):
        n = (p.info.get("name") or "").lower()
        if n:
            out.setdefault(n, []).append(p)
    return out


def is_running(entry: AppEntry) -> bool:
    if not entry.processes:
        return False
    names = {p.lower() for p in entry.processes}
    running = _proc_names_running()
    return any(n in running for n in names)


def visible_windows() -> list[tuple[int, int, str]]:
    """(hwnd, pid, title) of visible top-level windows with titles."""
    import win32gui
    import win32process

    out = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if title and not win32gui.GetParent(hwnd):
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                out.append((hwnd, pid, title))
        return True

    win32gui.EnumWindows(cb, None)
    return out


def launch(entry: AppEntry) -> None:
    if entry.url:
        webbrowser.open(entry.url)
    elif entry.uri:
        os.startfile(entry.uri)  # type: ignore[attr-defined]
    elif entry.lnk and Path(entry.lnk).exists():
        os.startfile(entry.lnk)  # type: ignore[attr-defined]
    elif entry.appid:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{entry.appid}"], creationflags=subprocess.CREATE_NO_WINDOW)
    elif entry.target:
        if entry.target.lower().endswith((".cmd", ".bat")) or not Path(entry.target).suffix:
            subprocess.Popen([entry.target], creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.startfile(entry.target)  # type: ignore[attr-defined]
    else:
        raise RuntimeError(f"don't know how to launch {entry.name}")


async def open_app(index: AppIndex, query: str) -> tuple[bool, str, AppEntry | None]:
    entry = await asyncio.to_thread(index.resolve, query)
    if entry is None:
        sugg = index.suggestions(query)
        hint = f" Did you mean {', '.join(sugg[:2])}?" if sugg else ""
        return False, f"I couldn't find an app called {query}.{hint}", None
    await asyncio.to_thread(launch, entry)
    if entry.processes:
        for _ in range(12):
            await asyncio.sleep(0.25)
            if await asyncio.to_thread(is_running, entry):
                return True, f"{entry.display} is open.", entry
        return True, f"Opening {entry.display}.", entry
    return True, f"Opening {entry.display}.", entry


def processes_for(index: AppIndex, query: str) -> tuple[AppEntry | None, set[str]]:
    entry = index.resolve(query)
    names: set[str] = set()
    if entry and entry.processes:
        names = {p.lower() for p in entry.processes}
    else:
        q = index.normalize(query).replace(" ", "")
        running = _proc_names_running()
        if q + ".exe" in running:
            names = {q + ".exe"}
        elif entry and entry.target:
            names = {Path(entry.target).name.lower()}
    return entry, names


def close_risk_level(index: AppIndex, query: str) -> str:
    """'safe' for known apps, 'confirm' for unknown processes, 'blocked' for critical ones."""
    q = index.normalize(query)
    qexe = q if q.endswith(".exe") else q.replace(" ", "") + ".exe"
    if qexe in CRITICAL_PROCESSES or q in {"system", "windows", "explorer.exe"}:
        return "blocked"
    entry, names = processes_for(index, query)
    if names & CRITICAL_PROCESSES:
        return "blocked"
    if entry and entry.processes:
        return "safe"
    return "confirm"


async def close_app(index: AppIndex, query: str) -> tuple[bool, str]:
    entry, names = await asyncio.to_thread(processes_for, index, query)
    label = entry.display if entry else query
    names -= SELF_PROCESSES
    if not names:
        return False, f"I don't know which process {query} is."
    running = await asyncio.to_thread(_proc_names_running)
    procs = [p for n in names for p in running.get(n, [])]
    if not procs:
        return True, f"{label} isn't running."
    pids = {p.pid for p in procs}

    import win32con
    import win32gui

    wins = [w for w in await asyncio.to_thread(visible_windows) if w[1] in pids]
    for hwnd, _, _ in wins:
        try:
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        except Exception:  # noqa: BLE001
            pass
    for _ in range(12):
        await asyncio.sleep(0.25)
        alive = [p for p in procs if p.is_running()]
        if not alive:
            return True, f"{label} is closed."
    still_visible = [w for w in await asyncio.to_thread(visible_windows) if w[1] in pids]
    if still_visible:
        return False, f"{label} is still open — it may be asking to save changes."
    # only background/tray processes left (e.g. Spotify/Chrome keep running) → end them
    for p in procs:
        try:
            if p.is_running():
                p.terminate()
        except psutil.Error:
            pass
    await asyncio.to_thread(psutil.wait_procs, [p for p in procs if p.is_running()], 3)
    return True, f"{label} is closed."


def list_running() -> list[dict]:
    wins = visible_windows()
    by_pid: dict[int, list[str]] = {}
    for _, pid, title in wins:
        by_pid.setdefault(pid, []).append(title)
    apps: dict[str, dict] = {}
    for pid, titles in by_pid.items():
        try:
            p = psutil.Process(pid)
            name = p.name()
        except psutil.Error:
            continue
        if name.lower() in ("textinputhost.exe", "applicationframehost.exe", "shellexperiencehost.exe",
                            "searchhost.exe", "startmenuexperiencehost.exe", "systemsettingsbroker.exe"):
            continue
        a = apps.setdefault(name, {"process": name, "windows": [], "memory_mb": 0})
        a["windows"].extend(t for t in titles if t not in a["windows"])
        try:
            a["memory_mb"] += round(p.memory_info().rss / 1_048_576)
        except psutil.Error:
            pass
    return sorted(apps.values(), key=lambda a: -a["memory_mb"])
