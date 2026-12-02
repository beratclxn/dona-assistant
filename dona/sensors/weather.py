"""Async Open-Meteo outdoor weather client with zero-config IP geolocation."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Optional

logger = logging.getLogger(__name__)

_WMO_CODE_MAP: dict[int, str] = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "foggy",
    48: "icy fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "heavy drizzle",
    61: "light rain",
    63: "moderate rain",
    65: "heavy rain",
    71: "light snow",
    73: "moderate snow",
    75: "heavy snow",
    80: "rain showers",
    81: "heavy rain showers",
    82: "violent rain showers",
    95: "thunderstorm",
    96: "thunderstorm with hail",
    99: "severe thunderstorm with hail",
}

IP_GEO_ENDPOINTS = (
    "https://get.geojs.io/v1/ip/geo.json",
    "https://ipwho.is/",
    "https://ipapi.co/json/",
)


def describe_wmo_code(code: int) -> str:
    return _WMO_CODE_MAP.get(code, "changeable weather")


def parse_ip_geo_payload(payload: dict[str, Any]) -> Optional[tuple[float, float, str]]:
    """Parse lat, lon, city from get.geojs.io, ipwho.is, or ipapi.co JSON payloads."""
    if not isinstance(payload, dict):
        return None
    if payload.get("success") is False or payload.get("error"):
        return None
    try:
        lat_raw = payload.get("latitude", payload.get("lat"))
        lon_raw = payload.get("longitude", payload.get("lon"))
        if lat_raw is None or lon_raw is None:
            return None
        lat = float(lat_raw)
        lon = float(lon_raw)
        city = str(payload.get("city") or payload.get("region") or payload.get("country") or "Local").strip()
        return lat, lon, city or "Local"
    except (TypeError, ValueError):
        return None


async def resolve_location_from_ip(client: Any) -> Optional[tuple[float, float, str]]:
    """Resolve approximate (lat, lon, city) via free keyless HTTPS IP geolocation."""
    for url in IP_GEO_ENDPOINTS:
        try:
            resp = await client.get(url, timeout=4.0)
            resp.raise_for_status()
            parsed = parse_ip_geo_payload(resp.json())
            if parsed is not None:
                return parsed
        except Exception as exc:
            logger.debug("IP geolocation lookup failed on %s: %s", url, exc)
    return None


@dataclass
class WeatherSnapshot:
    """Cached outdoor weather snapshot."""

    city: str
    temperature_c: float
    apparent_temperature_c: float
    humidity_pct: float
    precipitation_mm: float
    wind_speed_kmh: float
    condition: str
    fetched_at: float

    def summary_text(self) -> str:
        return (
            f"{self.city}: {self.condition}, {self.temperature_c:.1f}°C "
            f"(feels like {self.apparent_temperature_c:.1f}°C), "
            f"wind {self.wind_speed_kmh:.0f} km/h, rain {self.precipitation_mm:.1f} mm"
        )


class WeatherFetcher:
    """Fetches and caches current outdoor weather from Open-Meteo."""

    BASE_URL = "https://api.open-meteo.com/v1/forecast"

    def __init__(
        self,
        lat: float,
        lon: float,
        city: str = "auto",
        cache_ttl_sec: float = 900.0,
    ) -> None:
        self.lat = lat
        self.lon = lon
        self.auto_locate = city.strip().lower() == "auto"
        self.city = "Local" if self.auto_locate else city
        self._location_resolved = not self.auto_locate
        self.cache_ttl_sec = cache_ttl_sec
        self._cached: Optional[WeatherSnapshot] = None

    @property
    def latest(self) -> Optional[WeatherSnapshot]:
        return self._cached

    async def get_weather(self, force: bool = False) -> Optional[WeatherSnapshot]:
        now = time.time()
        if not force and self._cached is not None and (now - self._cached.fetched_at) < self.cache_ttl_sec:
            return self._cached

        try:
            import httpx

            async with httpx.AsyncClient(timeout=8.0) as client:
                if self.auto_locate and not self._location_resolved:
                    resolved = await resolve_location_from_ip(client)
                    if resolved is not None:
                        self.lat, self.lon, self.city = resolved
                        self._location_resolved = True
                        logger.info("Auto-located outdoor weather: %s (%.4f, %.4f)", self.city, self.lat, self.lon)

                params = {
                    "latitude": self.lat,
                    "longitude": self.lon,
                    "current": (
                        "temperature_2m,relative_humidity_2m,apparent_temperature,"
                        "precipitation,weather_code,wind_speed_10m"
                    ),
                    "timezone": "auto",
                }
                resp = await client.get(self.BASE_URL, params=params)
                resp.raise_for_status()
                payload = resp.json()
            cur = payload["current"]
            snapshot = WeatherSnapshot(
                city=self.city,
                temperature_c=float(cur["temperature_2m"]),
                apparent_temperature_c=float(cur["apparent_temperature"]),
                humidity_pct=float(cur["relative_humidity_2m"]),
                precipitation_mm=float(cur["precipitation"]),
                wind_speed_kmh=float(cur["wind_speed_10m"]),
                condition=describe_wmo_code(int(cur["weather_code"])),
                fetched_at=now,
            )
            self._cached = snapshot
            return snapshot
        except Exception as exc:
            logger.warning("Open-Meteo weather fetch failed (offline?): %s", exc)
            return self._cached
