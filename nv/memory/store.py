"""N-V memory engine — local SQLite + optional local embeddings (Ollama nomic-embed-text).

Two stores:
  memories          explicit long-term facts/preferences/notes ("Remember my laptop is called Beast")
  conversation_log  every turn (redacted), so time-aware questions work ("what did I tell you yesterday about X?")
Search = cosine similarity on embeddings (if available) blended with keyword overlap, filtered by time window.
Nothing leaves the machine.
"""
from __future__ import annotations

import asyncio
import math
import re
import sqlite3
import struct
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable

from ..config import DATA_DIR

Embedder = Callable[[list[str]], Awaitable[list[list[float]] | None]]

SENSITIVE = re.compile(
    r"\b(password|passcode|passwd|pin( code)?|otp|cvv|cvc|security code|card number|credit card|debit card|"
    r"bank account|account number|ifsc|aadhaar|aadhar|pan (card|number)|ssn|social security|private key|seed phrase|"
    r"secret key|api key|token)\b|\b(?:\d[ -]?){12,19}\b",
    re.I,
)
_CARD = re.compile(r"\b(?:\d[ -]?){12,19}\b")
_STOP = set("a an the is are was were my me i you your it this that to of in on for and or with about what did tell "
            "told say said do does remember know".split())


def redact(text: str) -> str:
    return _CARD.sub("[number]", text)


def is_sensitive(text: str) -> bool:
    return bool(SENSITIVE.search(text))


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP and len(w) > 1}


def _pack(v: list[float] | None) -> bytes | None:
    return struct.pack(f"{len(v)}f", *v) if v else None


def _unpack(b: bytes | None) -> list[float] | None:
    return list(struct.unpack(f"{len(b) // 4}f", b)) if b else None


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1
    nb = math.sqrt(sum(y * y for y in b)) or 1
    return dot / (na * nb)


def parse_when(when: str | None, now: datetime | None = None) -> tuple[float, float] | None:
    """'yesterday', 'today', 'last week', 'this morning', '3 days ago', '2026-09-30' → (start_ts, end_ts)."""
    if not when:
        return None
    now = now or datetime.now()
    w = when.lower().strip()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if w in ("today", "this morning", "this afternoon", "this evening", "tonight"):
        return day0.timestamp(), now.timestamp() + 1
    if w in ("yesterday", "last night"):
        return (day0 - timedelta(days=1)).timestamp(), day0.timestamp()
    m = re.match(r"(\d+|a|one|two|three|four|five|six|seven) (day|days|week|weeks) ago", w)
    if m:
        n = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}.get(m[1]) or int(m[1])
        days = n * (7 if m[2].startswith("week") else 1)
        start = day0 - timedelta(days=days)
        return start.timestamp(), (start + timedelta(days=1 if m[2].startswith("day") else 7)).timestamp()
    if w in ("last week", "past week", "this week"):
        return (day0 - timedelta(days=7)).timestamp(), now.timestamp() + 1
    if w in ("last month", "past month", "this month"):
        return (day0 - timedelta(days=31)).timestamp(), now.timestamp() + 1
    try:
        d = datetime.fromisoformat(w)
        return d.timestamp(), (d + timedelta(days=1)).timestamp()
    except ValueError:
        return None


def about_user(text: str) -> str:
    """'my laptop is called Beast' → "the user's laptop is called Beast" (so the model replies 'your laptop…')."""
    t = re.sub(r"\bmy\b", "the user's", text, flags=re.I)
    t = re.sub(r"\b(I am|I'm)\b", "the user is", t, flags=re.I)
    t = re.sub(r"\bI\b", "the user", t)
    t = re.sub(r"\bme\b", "the user", t, flags=re.I)
    return t


def human_time(ts: float) -> str:
    d = datetime.fromtimestamp(ts)
    today = datetime.now().date()
    if d.date() == today:
        return f"today {d:%H:%M}"
    if d.date() == today - timedelta(days=1):
        return f"yesterday {d:%H:%M}"
    return f"{d:%a %d %b %H:%M}"


class MemoryStore:
    def __init__(self, path: Path | None = None, embedder: Embedder | None = None, log_retention_days: int = 60):
        self.path = path or DATA_DIR / "memory.db"
        self.embedder = embedder
        self.retention = log_retention_days
        self._lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS memories(
              id INTEGER PRIMARY KEY, text TEXT NOT NULL, kind TEXT DEFAULT 'fact', subject TEXT,
              created REAL, updated REAL, source TEXT, sensitive INTEGER DEFAULT 0, embedding BLOB);
            CREATE TABLE IF NOT EXISTS conversation_log(
              id INTEGER PRIMARY KEY, ts REAL, role TEXT, text TEXT, origin TEXT, embedding BLOB);
            CREATE INDEX IF NOT EXISTS log_ts ON conversation_log(ts);
        """)
        self.db.commit()
        self._purge_old_logs()
        self.embeddings_ok: bool | None = None
        self._embed_backoff = 0.0

    # ------------------------------------------------------------------ helpers
    async def _embed(self, texts: list[str]) -> list[list[float]] | None:
        if not self.embedder or time.time() < self._embed_backoff:
            return None
        try:
            out = await asyncio.wait_for(self.embedder(texts), timeout=4 if self.embeddings_ok else 30)
        except Exception:  # noqa: BLE001
            out = None
        self.embeddings_ok = bool(out)
        if not out:
            self._embed_backoff = time.time() + 300
        return out

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _purge_old_logs(self) -> None:
        self._exec("DELETE FROM conversation_log WHERE ts < ?", (time.time() - self.retention * 86400,))

    # ------------------------------------------------------------------ memories
    async def remember(self, text: str, kind: str = "fact", subject: str | None = None, source: str = "user") -> dict:
        text = text.strip().rstrip(".")
        now = time.time()
        # replace an existing memory about the same subject ("my laptop is called X" twice → update)
        existing = None
        if subject:
            existing = self._exec("SELECT id FROM memories WHERE lower(subject)=lower(?)", (subject,)).fetchone()
        emb = await self._embed([text])
        if existing:
            self._exec("UPDATE memories SET text=?, kind=?, updated=?, embedding=? WHERE id=?",
                       (text, kind, now, _pack(emb[0] if emb else None), existing["id"]))
            mid = existing["id"]
        else:
            mid = self._exec("INSERT INTO memories(text, kind, subject, created, updated, source, sensitive, embedding) "
                             "VALUES(?,?,?,?,?,?,?,?)", (text, kind, subject, now, now, source, int(is_sensitive(text)),
                                                         _pack(emb[0] if emb else None))).lastrowid
        return {"id": mid, "text": text, "updated": bool(existing)}

    async def list(self, query: str | None = None, limit: int = 200) -> list[dict]:
        if query:
            return [h for h in await self.search(query, limit=limit, include_log=False)]
        rows = self._exec("SELECT id, text, kind, created, sensitive FROM memories ORDER BY updated DESC LIMIT ?",
                          (limit,)).fetchall()
        return [{"id": r["id"], "text": r["text"], "kind": r["kind"], "created": r["created"],
                 "created_human": human_time(r["created"]), "sensitive": bool(r["sensitive"])} for r in rows]

    async def delete(self, mid: int | str) -> bool:
        return self._exec("DELETE FROM memories WHERE id=?", (int(mid),)).rowcount > 0

    async def forget(self, query: str) -> list[dict]:
        """Delete memories matching a description; returns what was removed."""
        bar = 0.55 if self.embeddings_ok else 0.3
        hits = [h for h in await self.search(query, limit=5, include_log=False) if h["score"] >= bar]
        if not hits:
            return []
        best = hits[0]["score"]
        gone = [h for h in hits if h["score"] >= best - 0.05]
        for h in gone:
            await self.delete(h["id"])
        return gone

    # ------------------------------------------------------------------ conversation log
    async def log_turn(self, user: str, reply: str, origin: str = "laptop") -> None:
        now = time.time()
        texts = [redact(user), redact(reply)]
        embs = await self._embed(texts) if len(user.split()) > 2 else None
        for i, (role, text) in enumerate((("user", texts[0]), ("assistant", texts[1]))):
            if text.strip():
                self._exec("INSERT INTO conversation_log(ts, role, text, origin, embedding) VALUES(?,?,?,?,?)",
                           (now + i * 0.001, role, text, origin, _pack(embs[i] if embs else None)))

    # ------------------------------------------------------------------ search
    async def search(self, query: str, when: str | None = None, limit: int = 6, include_log: bool = True) -> list[dict]:
        qemb = await self._embed([query])
        qv = qemb[0] if qemb else None
        qt = _tokens(query)
        window = parse_when(when)
        out: list[dict] = []

        def score(text: str, emb: bytes | None) -> float:
            kw = len(qt & _tokens(text)) / max(1, len(qt)) if qt else 0.0
            if qv is not None and emb:
                return 0.75 * _cos(qv, _unpack(emb)) + 0.25 * kw   # type: ignore[arg-type]
            return kw

        rows = self._exec("SELECT id, text, kind, created, embedding FROM memories").fetchall()
        for r in rows:
            if window and not (window[0] <= r["created"] < window[1]):
                continue
            out.append({"id": r["id"], "text": r["text"], "kind": r["kind"], "created": r["created"],
                        "created_human": human_time(r["created"]), "score": round(score(r["text"], r["embedding"]), 3),
                        "source": "memory"})
        if include_log:
            if window:
                logs = self._exec("SELECT id, ts, role, text, embedding FROM conversation_log WHERE ts>=? AND ts<? "
                                  "ORDER BY ts", window).fetchall()
            else:
                logs = self._exec("SELECT id, ts, role, text, embedding FROM conversation_log ORDER BY ts DESC LIMIT 400").fetchall()
            for r in logs:
                if r["role"] != "user":
                    continue
                s = score(r["text"], r["embedding"])
                if window and not qt:
                    s = max(s, 0.5)
                out.append({"id": f"log{r['id']}", "text": r["text"], "kind": "said", "created": r["ts"],
                            "created_human": human_time(r["ts"]), "score": round(s, 3), "source": "conversation"})
        out.sort(key=lambda h: -h["score"])
        threshold = 0.45 if qv is not None else 0.25
        return [h for h in out if h["score"] >= threshold][:limit]

    async def context_for(self, text: str, limit: int = 5) -> str:
        """Memories relevant to this turn (for the <context> block)."""
        if not self._exec("SELECT 1 FROM memories LIMIT 1").fetchone():
            return ""
        hits = [h for h in await self.search(text, limit=limit, include_log=False) if not h.get("sensitive")]
        recent = self._exec("SELECT text FROM memories WHERE sensitive=0 ORDER BY updated DESC LIMIT 3").fetchall()
        facts = list(dict.fromkeys([h["text"] for h in hits] + [r["text"] for r in recent]))[:limit + 2]
        facts = [about_user(x) for x in facts]
        return "Things you remember about the user (say 'your …' to them): " + "; ".join(facts) + "." if facts else ""
