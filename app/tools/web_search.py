"""Web search tool used by the Knowledge Agent for live or out-of-corpus questions.

Providers:
- `tavily`: requires TAVILY_API_KEY, returns clean snippets.
- `bing`: keyless HTML endpoint, best-effort parsing (DuckDuckGo blocks datacenter IPs
  with an HTTP 202 anomaly page, so it is kept only as a secondary option).
- `duckduckgo`: keyless HTML endpoint, best-effort parsing.
- `disabled`: returns an explicit unavailability result so the agent never invents data.

Results are cached in-process for five minutes to avoid hammering the provider on retries.
"""

from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass
from typing import Any, ClassVar
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from app.core.config import Settings
from app.tools.base import ToolResult, function_spec
from app.tools.live_data import exchange_rate, wants_fx, wants_weather, weather

RESULT_LINK_RE = re.compile(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
SNIPPET_RE = re.compile(r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>', re.DOTALL)
BING_BLOCK_RE = re.compile(r'<li class="b_algo".*?</li>', re.DOTALL)
BING_LINK_RE = re.compile(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
BING_SNIPPET_RE = re.compile(r"<p[^>]*>(.*?)</p>", re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str

    def to_dict(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url, "snippet": self.snippet}


def _clean(value: str) -> str:
    return html.unescape(TAG_RE.sub("", value)).strip()


class WebSearch:
    name = "web_search"
    description = "Search the public web for live information such as weather or exchange rates."
    parameters: ClassVar[dict[str, Any]] = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query."},
            "max_results": {"type": "integer", "minimum": 1, "maximum": 8, "default": 4},
        },
        "required": ["query"],
        "additionalProperties": False,
    }

    def __init__(self, settings: Settings) -> None:
        self.provider = settings.web_search_provider.lower()
        self.api_key = settings.tavily_api_key
        self.timeout = settings.web_search_timeout_s
        self._cache: dict[str, tuple[float, list[SearchHit]]] = {}

    def spec(self) -> dict[str, Any]:
        return function_spec(self.name, self.description, self.parameters)

    def run(self, arguments: dict[str, Any]) -> ToolResult:
        query = str(arguments.get("query", "")).strip()
        if not query:
            return ToolResult.failure("empty query")
        limit = int(arguments.get("max_results", 4))

        # Structured live data first: weather and FX snippets are usually stale.
        if wants_weather(query):
            data = weather(query)
            if data:
                day = data["days"][1] if len(data["days"]) > 1 else data["days"][0]
                return ToolResult(
                    ok=True,
                    data={"live": data, "results": []},
                    summary=(
                        f"{data['location']}: {day['date']} {day['condition']}, "
                        f"{day['min_c']}–{day['max_c']}°C, rain {day['rain_probability']}% "
                        f"(source {data['source']})."
                    ),
                )
        if wants_fx(query):
            data = exchange_rate(query)
            if data:
                rate = data["rates"].get("BRL")
                return ToolResult(
                    ok=True,
                    data={"live": data, "results": []},
                    summary=f"1 {data['base']} = {rate} BRL, updated {data['updated']} ({data['source']}).",
                )

        cached = self._cache.get(query)
        if cached and time.monotonic() - cached[0] < 300:
            cached_hits = cached[1][:limit]
            return self._result(query, cached_hits, cached=True)

        hits: list[SearchHit] | None
        if self.provider == "tavily" and self.api_key:
            hits = self._tavily(query, limit)
        elif self.provider == "bing":
            hits = self._bing(query, limit)
        elif self.provider == "duckduckgo":
            hits = self._duckduckgo(query, limit)
        else:
            return ToolResult(
                ok=False,
                error="web_search_disabled",
                summary="Live web search is not configured in this environment.",
            )
        if hits is None:
            return ToolResult(ok=False, error="web_search_unavailable", summary="Web search is unavailable.")
        self._cache[query] = (time.monotonic(), hits)
        return self._result(query, hits[:limit], cached=False)

    @staticmethod
    def _result(query: str, hits: list[SearchHit], *, cached: bool) -> ToolResult:
        if not hits:
            return ToolResult(ok=False, error="no_results", summary=f"No web results for: {query}")
        summary = "; ".join(f"{hit.title} ({urlparse(hit.url).netloc})" for hit in hits[:3])
        return ToolResult(
            ok=True,
            data={"query": query, "results": [hit.to_dict() for hit in hits], "cached": cached},
            summary=summary,
        )

    def _tavily(self, query: str, limit: int) -> list[SearchHit] | None:
        try:
            response = httpx.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": self.api_key,
                    "query": query,
                    "max_results": limit,
                    "search_depth": "basic",
                    "include_answer": False,
                },
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        return [
            SearchHit(title=item.get("title", ""), url=item.get("url", ""), snippet=item.get("content", ""))
            for item in payload.get("results", [])
        ]

    def _duckduckgo(self, query: str, limit: int) -> list[SearchHit] | None:
        try:
            response = httpx.post(
                "https://html.duckduckgo.com/html/",
                data={"q": query, "kl": "br-pt"},
                headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"},
                timeout=self.timeout,
                follow_redirects=True,
            )
            response.raise_for_status()
        except httpx.HTTPError:
            return None
        links = RESULT_LINK_RE.findall(response.text)
        snippets = SNIPPET_RE.findall(response.text)
        hits: list[SearchHit] = []
        for index, (href, title) in enumerate(links[:limit]):
            url = href
            if "uddg=" in href:
                parsed = parse_qs(urlparse(href).query)
                url = unquote(parsed.get("uddg", [href])[0])
            snippet = _clean(snippets[index]) if index < len(snippets) else ""
            hits.append(SearchHit(title=_clean(title), url=url, snippet=snippet))
        return hits

    def _bing(self, query: str, limit: int) -> list[SearchHit] | None:
        try:
            response = httpx.get(
                "https://www.bing.com/search",
                params={"q": query, "setlang": "en"},
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
                    "Accept-Language": "en-US,en;q=0.9",
                },
                timeout=self.timeout,
                follow_redirects=True,
            )
            response.raise_for_status()
        except httpx.HTTPError:
            return None
        hits: list[SearchHit] = []
        for block in BING_BLOCK_RE.findall(response.text)[: limit * 2]:
            link = BING_LINK_RE.search(block)
            if not link:
                continue
            snippet = BING_SNIPPET_RE.search(block)
            hits.append(
                SearchHit(
                    title=_clean(link.group(2)),
                    url=link.group(1),
                    snippet=_clean(snippet.group(1)) if snippet else "",
                )
            )
            if len(hits) >= limit:
                break
        return hits
