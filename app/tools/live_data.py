"""Live data lookups used by the `web_search` tool.

Search engines return stale snippets for "weather tomorrow" or "euro rate today". For
those intents the tool calls a structured public API instead: Open-Meteo (weather) and
ExchangeRate-API (FX). Both are keyless and return the observation date, which the agent
must quote. Everything else falls back to a regular web search.
"""

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from app.core.text import normalize

WEATHER_RE = re.compile(r"\b(weather|forecast|climate|clima|previs[aã]o do tempo|tempo amanh[aã])\b")
FX_RE = re.compile(r"\b(exchange rate|c[oâ]mbio|cota[cç][aã]o|d[oó]lar|euro|usd|brl)\b")
CITY_IN_RE = re.compile(r"\b(?:in|at|for|em|no|na)\s+([A-ZÀ-Ý][\wÀ-ÿ'.-]*(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'.-]*)*)", re.UNICODE)
CURRENCIES = {"euro": "EUR", "eur": "EUR", "dollar": "USD", "dólar": "USD", "usd": "USD", "brl": "BRL", "real": "BRL"}

WMO = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "depositing rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    61: "slight rain",
    63: "moderate rain",
    65: "heavy rain",
    71: "slight snow",
    73: "moderate snow",
    75: "heavy snow",
    80: "slight rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    95: "thunderstorm",
    96: "thunderstorm with hail",
    99: "thunderstorm with heavy hail",
}

WMO_PT = {
    0: "céu limpo",
    1: "predominantemente limpo",
    2: "parcialmente nublado",
    3: "encoberto",
    45: "nevoeiro",
    48: "nevoeiro com geada",
    51: "garoa fraca",
    53: "garoa moderada",
    55: "garoa forte",
    61: "chuva fraca",
    63: "chuva moderada",
    65: "chuva forte",
    71: "neve fraca",
    73: "neve moderada",
    75: "neve forte",
    80: "pancadas de chuva fracas",
    81: "pancadas de chuva moderadas",
    82: "pancadas de chuva fortes",
    95: "tempestade",
    96: "tempestade com granizo",
    99: "tempestade com granizo forte",
}

_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
CACHE_TTL_S = 600


def _is_pt(query: str) -> bool:
    return bool(re.search(r"[ãõçáéíóúâêô]|\b(previs|tempo|cota[cç]|c[aâ]mbio|d[oó]lar|euro|em)\b", query.lower()))


def wants_weather(query: str) -> bool:
    return bool(WEATHER_RE.search(normalize(query)))


def wants_fx(query: str) -> bool:
    return bool(FX_RE.search(normalize(query))) and any(
        word in normalize(query) for word in ("rate", "cotacao", "cambio", "taxa")
    )


def extract_city(query: str) -> str | None:
    match = CITY_IN_RE.search(query)
    if match:
        city = match.group(1).strip(" ?.,")
        city = re.sub(r"\s+(tomorrow|today|amanha|hoje)$", "", city, flags=re.IGNORECASE)
        return city
    return None


def _client() -> httpx.Client:
    return httpx.Client(timeout=12, headers={"User-Agent": "getnet-multiagent/1.0"})


def weather(query: str) -> dict[str, Any] | None:
    city = extract_city(query) or "Porto Alegre"
    lang = "pt" if _is_pt(query) else "en"
    cache_key = f"weather:{city.lower()}:{lang}"
    cached = _CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] < CACHE_TTL_S:
        return cached[1]
    with _client() as client:
        geo = client.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1, "language": lang, "format": "json"},
        )
        if geo.status_code != 200:
            return None
        results = geo.json().get("results") or []
        if not results:
            return None
        place = results[0]
        forecast = client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": place["latitude"],
                "longitude": place["longitude"],
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
                "timezone": place.get("timezone", "auto"),
                "forecast_days": 3,
            },
        )
        if forecast.status_code != 200:
            return None
        daily = forecast.json().get("daily", {})

    days = []
    for index, day in enumerate(daily.get("time", [])[:3]):
        code = daily["weather_code"][index]
        days.append(
            {
                "date": day,
                "min_c": daily["temperature_2m_min"][index],
                "max_c": daily["temperature_2m_max"][index],
                "rain_probability": daily["precipitation_probability_max"][index],
                "condition": WMO.get(code, f"code {code}"),
                "condition_pt": WMO_PT.get(code, f"código {code}"),
            }
        )
    data = {
        "source": "open-meteo.com",
        "location": f"{place['name']}, {place.get('country', '')}".strip(", "),
        "timezone": place.get("timezone"),
        "days": days,
    }
    _CACHE[cache_key] = (time.monotonic(), data)
    return data


def exchange_rate(query: str) -> dict[str, Any] | None:
    base = "EUR"
    for word, code in CURRENCIES.items():
        if word in normalize(query):
            base = code
            break
    cached = _CACHE.get(f"fx:{base}")
    if cached and time.monotonic() - cached[0] < CACHE_TTL_S:
        return cached[1]
    with _client() as client:
        response = client.get(f"https://open.er-api.com/v6/latest/{base}")
        if response.status_code != 200:
            return None
        payload = response.json()
    if payload.get("result") != "success":
        return None
    rates = payload.get("rates", {})
    data = {
        "source": "open.er-api.com",
        "base": base,
        "updated": payload.get("time_last_update_utc"),
        "rates": {code: rates.get(code) for code in ("BRL", "USD", "EUR") if rates.get(code)},
    }
    _CACHE[f"fx:{base}"] = (time.monotonic(), data)
    return data
