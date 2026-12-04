"""Web tools tests: provider parsing, structured live data, caching and the rate limiter."""

from __future__ import annotations

import httpx
import respx

from app.core.config import Settings
from app.core.security import RateLimiter
from app.tools import live_data
from app.tools.web_search import WebSearch

BING_HTML = """
<ol id="b_results">
  <li class="b_algo">
    <h2><a href="https://www.getnet.net/pix">Pix Getnet</a></h2>
    <p>Aceite Pix na sua maquininha Getnet.</p>
  </li>
  <li class="b_algo">
    <h2><a href="https://www.getnet.net/taxas">Taxas</a></h2>
    <p>Confira as taxas por plano.</p>
  </li>
</ol>
"""


@respx.mock
def test_weather_returns_forecast_and_caches():
    live_data._CACHE.clear()
    respx.get("https://geocoding-api.open-meteo.com/v1/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "name": "Porto Alegre",
                        "country": "Brasil",
                        "latitude": -30.03,
                        "longitude": -51.23,
                        "timezone": "America/Sao_Paulo",
                    }
                ]
            },
        )
    )
    forecast = respx.get("https://api.open-meteo.com/v1/forecast").mock(
        return_value=httpx.Response(
            200,
            json={
                "daily": {
                    "time": ["2026-12-04", "2026-12-05"],
                    "temperature_2m_max": [30.0, 29.0],
                    "temperature_2m_min": [16.0, 15.0],
                    "precipitation_probability_max": [10, 20],
                    "weather_code": [3, 61],
                }
            },
        )
    )
    data = live_data.weather("Qual a previsão do tempo em Porto Alegre amanhã?")
    assert data["location"].startswith("Porto Alegre")
    assert data["days"][1]["condition_pt"] == "chuva fraca"
    assert forecast.call_count == 1
    live_data.weather("Qual a previsão do tempo em Porto Alegre amanhã?")
    assert forecast.call_count == 1  # served from the in-process cache


@respx.mock
def test_exchange_rate_returns_brl():
    live_data._CACHE.clear()
    respx.get("https://open.er-api.com/v6/latest/EUR").mock(
        return_value=httpx.Response(
            200,
            json={
                "result": "success",
                "time_last_update_utc": "Thu, 04 Dec 2026 00:00:01 +0000",
                "rates": {"BRL": 6.12, "USD": 1.08, "EUR": 1.0},
            },
        )
    )
    data = live_data.exchange_rate("qual a cotação do euro hoje?")
    assert data["base"] == "EUR"
    assert data["rates"]["BRL"] == 6.12


@respx.mock
def test_web_search_parses_bing_results():
    respx.get("https://www.bing.com/search").mock(return_value=httpx.Response(200, text=BING_HTML))
    search = WebSearch(Settings(web_search_provider="bing"))
    result = search.run({"query": "pix getnet maquininha", "max_results": 2})
    assert result.ok
    assert result.data["results"][0]["url"] == "https://www.getnet.net/pix"
    assert "Pix Getnet" in result.summary


@respx.mock
def test_web_search_is_cached():
    route = respx.get("https://www.bing.com/search").mock(return_value=httpx.Response(200, text=BING_HTML))
    search = WebSearch(Settings(web_search_provider="bing"))
    search.run({"query": "taxa maquininha"})
    second = search.run({"query": "taxa maquininha"})
    assert route.call_count == 1
    assert second.data["cached"] is True


def test_web_search_disabled_returns_explicit_error():
    result = WebSearch(Settings(web_search_provider="disabled")).run({"query": "pix"})
    assert result.ok is False
    assert result.error == "web_search_disabled"


def test_rate_limiter_bucket():
    limiter = RateLimiter(2)
    assert limiter.allow("u") is True
    assert limiter.allow("u") is True
    assert limiter.allow("u") is False
    assert limiter.retry_after_seconds() >= 1
