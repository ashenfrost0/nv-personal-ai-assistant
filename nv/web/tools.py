"""Web tools: search (with sources) and open_url."""
from __future__ import annotations

import asyncio

from ..config import Settings
from ..tools.base import Tool, ToolResult, obj
from . import realtime
from . import search as s


def build_tools(settings: Settings) -> list[Tool]:
    w = settings.section("web")

    async def search_web(query: str, news: bool = False) -> ToolResult:
        rows = await s.search(query, w.get("max_results", 5), w.get("fetch_pages", 2), news, w.get("fetch_timeout_s", 6))
        if not rows:
            return ToolResult(False, "Web search returned nothing (offline or rate-limited).")
        compact = []
        for i, r in enumerate(rows, 1):
            item = {"n": i, "title": r["title"], "site": r["site"], "snippet": r["snippet"][:300]}
            if r.get("date"):
                item["date"] = r["date"]
            if r.get("content"):
                item["content"] = r["content"][:1500]
            compact.append(item)
        return ToolResult(True, f"{len(rows)} results for '{query}'. Answer briefly from these and name the site.",
                          {"results": compact},
                          sources=[{"title": r["title"], "url": r["url"], "site": r["site"]} for r in rows])

    async def open_url(url: str) -> ToolResult:
        try:
            u = await asyncio.to_thread(s.open_url, url)
        except ValueError as e:
            return ToolResult(False, str(e))
        return ToolResult(True, f"opened {u}", say="Opened it.")

    async def get_weather(city: str | None = None, days: int = 1) -> ToolResult:
        try:
            d = await realtime.weather(city, days)
        except Exception as e:  # noqa: BLE001
            return ToolResult(False, f"weather lookup failed: {e}")
        return ToolResult(True, f"weather for {d['place']} (Open-Meteo)", d,
                          sources=[{"title": "Open-Meteo forecast", "url": "https://open-meteo.com", "site": "open-meteo.com"}])

    async def convert_currency(amount: float, from_currency: str, to_currency: str) -> ToolResult:
        try:
            d = await realtime.exchange_rate(from_currency, to_currency, amount)
        except Exception as e:  # noqa: BLE001
            return ToolResult(False, f"currency lookup failed: {e}")
        return ToolResult(True, f"{amount} {d['base']} = {d['result']} {d['target']} (ECB rate {d['date']})", d,
                          sources=[{"title": "Frankfurter / ECB rates", "url": "https://frankfurter.dev", "site": "frankfurter.dev"}])

    async def read_webpage(url: str) -> ToolResult:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        text = await s.fetch_text(url, timeout=8, max_chars=6000)
        if not text:
            return ToolResult(False, f"I couldn't read {url} (blocked, empty or not HTML).")
        return ToolResult(True, "page text — summarise it briefly for the user", {"url": url, "text": text},
                          sources=[{"title": url, "url": url, "site": url.split("/")[2]}])

    async def get_news(topic: str = "top headlines") -> ToolResult:
        rows = await s.search(topic, max_results=6, fetch_pages=0, news=True)
        if not rows:
            return ToolResult(False, "No news came back (offline or rate-limited).")
        items = [{"n": i + 1, "title": r["title"], "source": r.get("source") or r["site"], "date": r.get("date", "")[:10],
                  "summary": r["snippet"][:220]} for i, r in enumerate(rows)]
        return ToolResult(True, "latest news — give the 2-3 most important in one or two sentences, name sources",
                          {"news": items}, sources=[{"title": r["title"], "url": r["url"], "site": r["site"]} for r in rows])

    return [
        Tool("read_webpage", "Read a web page (URL) and summarise it.", obj({"url": {"type": "string"}}, ["url"]),
             read_webpage, category="web"),
        Tool("get_news", "Latest news headlines on a topic (or general top news).", obj({"topic": {"type": "string"}}),
             get_news, category="web"),
        Tool("get_weather", "Current weather and forecast (live, Open-Meteo). Omit city for the user's location.",
             obj({"city": {"type": "string"}, "days": {"type": "integer", "minimum": 1, "maximum": 7}}), get_weather,
             category="web"),
        Tool("convert_currency", "Live exchange rate / currency conversion, e.g. 100 USD to INR.",
             obj({"amount": {"type": "number"}, "from_currency": {"type": "string", "description": "ISO code like USD"},
                  "to_currency": {"type": "string", "description": "ISO code like INR"}},
                 ["amount", "from_currency", "to_currency"]), convert_currency, category="web"),
        Tool("search_web", "Search the internet (DuckDuckGo) for current info, news, prices, docs, or facts. "
             "Set news=true for recent news.",
             obj({"query": {"type": "string"}, "news": {"type": "boolean"}}, ["query"]), search_web, category="web"),
        Tool("open_url", "Open a website URL in the default browser.", obj({"url": {"type": "string"}}, ["url"]),
             open_url, category="web", direct_reply=True),
    ]
