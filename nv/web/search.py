"""Free web search (DuckDuckGo via ddgs) + page fetch/extract. Results always carry sources."""
from __future__ import annotations

import asyncio
import logging
import webbrowser
from urllib.parse import urlparse

import httpx

log = logging.getLogger("nv.web")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0 Safari/537.36")


import threading

_client_lock = threading.Lock()
_ddgs = None


def _client():
    """One long-lived DDGS client: keeps TLS connections warm (first search ~3 s cold, later ones ~1 s)."""
    global _ddgs
    if _ddgs is None:
        from ddgs import DDGS
        _ddgs = DDGS(timeout=5)
    return _ddgs


def prewarm() -> None:
    try:
        _ddg_text("weather", 1)
    except Exception:  # noqa: BLE001
        pass


BACKENDS = ["google", "bing", "auto"]  # fastest first (measured: google ~0.8 s, bing ~2-5 s, auto ~2-3 s)


def _ddg_text(query: str, max_results: int) -> list[dict]:
    from ddgs import DDGS

    rows: list = []
    for backend in BACKENDS:
        try:
            with _client_lock:
                rows = _client().text(query, max_results=max_results, backend=backend) or []
        except Exception as e:  # noqa: BLE001
            log.debug("backend %s failed: %s", backend, e)
            rows = []
        if rows:
            break
    return [{"title": r.get("title", ""), "url": r.get("href") or r.get("url", ""), "snippet": r.get("body", "")}
            for r in rows if (r.get("href") or r.get("url"))]


def _ddg_news(query: str, max_results: int) -> list[dict]:
    from ddgs import DDGS

    with DDGS() as d:
        rows = d.news(query, max_results=max_results) or []
    return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("body", ""),
             "date": r.get("date", ""), "source": r.get("source", "")} for r in rows if r.get("url")]


async def fetch_text(url: str, timeout: float = 6, max_chars: int = 2500) -> str:
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers={"User-Agent": UA}) as c:
            r = await c.get(url)
            if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
                return ""
            html = r.text
        import trafilatura

        text = await asyncio.to_thread(trafilatura.extract, html, include_comments=False, include_tables=False) or ""
        return " ".join(text.split())[:max_chars]
    except Exception as e:  # noqa: BLE001
        log.debug("fetch %s failed: %s", url, e)
        return ""


async def search(query: str, max_results: int = 5, fetch_pages: int = 2, news: bool = False,
                 timeout: float = 6) -> list[dict]:
    fn = _ddg_news if news else _ddg_text
    try:
        results = await asyncio.to_thread(fn, query, max_results)
    except Exception as e:  # noqa: BLE001
        log.warning("search failed: %s", e)
        results = []
    if not results and news:
        results = await asyncio.to_thread(_ddg_text, query, max_results)
    if fetch_pages and results:
        # fetch top pages concurrently but never wait longer than `timeout` overall — snippets are the fallback
        tasks = {asyncio.ensure_future(fetch_text(r["url"], timeout)): r for r in results[:fetch_pages]}
        done, pending = await asyncio.wait(tasks, timeout=timeout)
        for t in pending:
            t.cancel()
        for t in done:
            if not t.exception() and t.result():
                tasks[t]["content"] = t.result()
    for r in results:
        r["site"] = urlparse(r["url"]).netloc.removeprefix("www.")
    return results


def open_url(url: str) -> str:
    if not urlparse(url).scheme:
        url = "https://" + url
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("only http(s) URLs can be opened")
    webbrowser.open(url)
    return url
