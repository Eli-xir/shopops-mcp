"""Clients for the external REST APIs. Neither service needs an API key."""

import httpx2

RATES_URL = "https://open.er-api.com/v6/latest/{base}"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


class ExternalServiceError(RuntimeError):
    """The external service failed or returned something unusable."""


async def _get(url: str, params: dict | None = None) -> dict:
    try:
        async with httpx2.AsyncClient(timeout=10) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            return response.json()
    except (httpx2.HTTPError, ValueError) as exc:
        host = url.split("/")[2]
        raise ExternalServiceError(f"{host} is unavailable right now") from exc


async def convert(amount: float, source: str, target: str) -> dict:
    source, target = source.upper(), target.upper()
    if not (len(source) == 3 and source.isalpha()):
        raise ExternalServiceError(f"'{source}' is not a currency code")
    data = await _get(RATES_URL.format(base=source))
    rate = data.get("rates", {}).get(target)
    if rate is None:
        raise ExternalServiceError(f"No exchange rate for {source} to {target}")
    return {
        "amount": amount,
        "from": source,
        "to": target,
        "rate": rate,
        "converted": round(amount * rate, 2),
        "rates_updated": data.get("time_last_update_utc"),
        "source": "open.er-api.com",
    }


async def delivery_weather(city: str) -> dict:
    places = (await _get(GEOCODE_URL, {"name": city, "count": 1})).get("results")
    if not places:
        raise ExternalServiceError(f"Could not find a city called '{city}'")
    place = places[0]
    data = await _get(
        FORECAST_URL,
        {
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "daily": "precipitation_sum,wind_speed_10m_max,temperature_2m_max",
            "forecast_days": 3,
            "timezone": "auto",
        },
    )
    daily = data["daily"]
    days = [
        {"date": d, "rain_mm": r or 0, "wind_kmh": w or 0, "max_temp_c": t}
        for d, r, w, t in zip(
            daily["time"],
            daily["precipitation_sum"],
            daily["wind_speed_10m_max"],
            daily["temperature_2m_max"],
        )
    ]
    # Simple thresholds chosen for this project, not a courier's real policy.
    risky = [d["date"] for d in days if d["rain_mm"] >= 20 or d["wind_kmh"] >= 50]
    return {
        "city": place["name"],
        "country": place.get("country"),
        "days": days,
        "delay_risk": "high" if risky else "low",
        "risky_dates": risky,
        "source": "open-meteo.com",
    }
