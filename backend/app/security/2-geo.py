"""
IP geolocation for the live attack map.

Public IPs are resolved through ip-api.com (cached, short timeout). Private,
loopback or unresolvable IPs (typical in local dev / demos) get a deterministic
location from a fixed city list and are flagged simulated=True so the UI can
say so honestly.
"""
import hashlib
import ipaddress
import logging
from typing import Dict, Any

import httpx

logger = logging.getLogger("sentra.security.geo")

_DEMO_CITIES = [
    ("Cairo", "Egypt", 30.04, 31.24), ("London", "United Kingdom", 51.51, -0.13),
    ("New York", "United States", 40.71, -74.01), ("Frankfurt", "Germany", 50.11, 8.68),
    ("Singapore", "Singapore", 1.35, 103.82), ("Sao Paulo", "Brazil", -23.55, -46.63),
    ("Mumbai", "India", 19.08, 72.88), ("Tokyo", "Japan", 35.68, 139.69),
    ("Moscow", "Russia", 55.76, 37.62), ("Sydney", "Australia", -33.87, 151.21),
    ("Lagos", "Nigeria", 6.52, 3.38), ("San Francisco", "United States", 37.77, -122.42),
]

_cache: Dict[str, Dict[str, Any]] = {}


def _simulated(ip: str) -> Dict[str, Any]:
    idx = int(hashlib.sha256(ip.encode()).hexdigest(), 16) % len(_DEMO_CITIES)
    city, country, lat, lon = _DEMO_CITIES[idx]
    return {"lat": lat, "lon": lon, "city": city, "country": country, "simulated": True}


def _is_public(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


async def geolocate(ip: str) -> Dict[str, Any]:
    ip = ip or "127.0.0.1"
    if ip in _cache:
        return _cache[ip]
    result = None
    if _is_public(ip):
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                r = await client.get(f"http://ip-api.com/json/{ip}?fields=status,country,city,lat,lon")
                d = r.json()
                if d.get("status") == "success":
                    result = {"lat": d["lat"], "lon": d["lon"], "city": d.get("city") or "Unknown",
                              "country": d.get("country") or "Unknown", "simulated": False}
        except Exception as e:
            logger.warning(f"GeoIP lookup failed for {ip}: {e}")
    if result is None:
        result = _simulated(ip)
    if len(_cache) > 5000:
        _cache.clear()
    _cache[ip] = result
    return result
