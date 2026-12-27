"""Keyless real-time data sources (no sign-up, no API key):
  - Open-Meteo (weather + geocoding)  https://open-meteo.com
  - Frankfurter (ECB exchange rates)   https://frankfurter.dev
  - ip-api.com (approximate location from IP, only used when no city is given)
"""
from __future__ import annotations

import httpx

WMO = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
       66: "freezing rain", 67: "heavy freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow",
       80: "light showers", 81: "showers", 82: "violent showers", 95: "thunderstorm", 96: "thunderstorm with hail",
       99: "severe thunderstorm with hail"}


async def _geocode(c: httpx.AsyncClient, city: str | None) -> dict:
    if city:
        r = await c.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": city, "count": 1})
        res = (r.json().get("results") or [])
        if not res:
            raise ValueError(f"couldn't find a place called {city}")
        g = res[0]
        return {"name": f"{g['name']}, {g.get('country', '')}".strip(", "), "lat": g["latitude"], "lon": g["longitude"]}
    r = await c.get("http://ip-api.com/json/", params={"fields": "city,country,lat,lon"})
    g = r.json()
    return {"name": f"{g.get('city')}, {g.get('country')}", "lat": g["lat"], "lon": g["lon"]}


async def weather(city: str | None = None, days: int = 1) -> dict:
    async with httpx.AsyncClient(timeout=8) as c:
        place = await _geocode(c, city)
        r = await c.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": place["lat"], "longitude": place["lon"],
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,precipitation",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
            "forecast_days": max(1, min(days, 7)), "timezone": "auto"})
        d = r.json()
    cur = d["current"]
    daily = d["daily"]
    return {
        "place": place["name"],
        "now": {"temp_c": cur["temperature_2m"], "feels_like_c": cur["apparent_temperature"],
                "humidity": cur["relative_humidity_2m"], "wind_kmh": cur["wind_speed_10m"],
                "conditions": WMO.get(cur["weather_code"], "unknown")},
        "forecast": [{"date": daily["time"][i], "max_c": daily["temperature_2m_max"][i],
                      "min_c": daily["temperature_2m_min"][i],
                      "rain_chance": daily["precipitation_probability_max"][i],
                      "conditions": WMO.get(daily["weather_code"][i], "unknown")} for i in range(len(daily["time"]))],
    }


async def exchange_rate(base: str, target: str, amount: float = 1.0) -> dict:
    async with httpx.AsyncClient(timeout=8) as c:
        r = await c.get("https://api.frankfurter.dev/v1/latest",
                        params={"base": base.upper(), "symbols": target.upper(), "amount": amount})
        if r.status_code != 200:
            raise ValueError(f"rate lookup failed: {r.text[:120]}")
        d = r.json()
    return {"amount": amount, "base": d["base"], "date": d["date"], "result": d["rates"][target.upper()],
            "target": target.upper()}
