"""
Live environment data from Open-Meteo (free, no API key):
  • weather   — temperature, humidity, feels-like, UV, wind, rain, sky condition
                (national weather-service models, ~2–11 km grid)
  • air       — PM2.5 / PM10 from the CAMS air-quality forecast (~10–45 km grid),
                converted to India's National AQI (CPCB)
  • geocoding — city name → coordinates

Everything shown in the app comes from these sources. There is NO simulated fallback:
if live data can't be fetched, LiveDataUnavailable is raised and the app says so.
Results are cached for 10 minutes per location, so every endpoint sees the same snapshot.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from scoring import heat_index_c, naqi

DEFAULT_LOCATION = {"name": "Salem, Tamil Nadu", "lat": 11.6538, "lon": 78.1554}
CACHE_TTL = 600            # seconds a snapshot is reused
STALE_OK = 3 * 3600        # if the source is down, a snapshot up to 3 h old is shown (marked stale)
HTTP_TIMEOUT = 8

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
HOURLY_WX = ("temperature_2m,relative_humidity_2m,apparent_temperature,uv_index,wind_speed_10m,"
             "wind_direction_10m,precipitation_probability,precipitation,weather_code,is_day")
HOURLY_AIR = "pm2_5,pm10"
SOURCES = {
    "weather": "Open-Meteo forecast (national weather-service models)",
    "air": "CAMS air-quality forecast via Open-Meteo — a model, not a street sensor",
}

_cache: dict = {}
_lock = threading.Lock()


class LiveDataUnavailable(RuntimeError):
    """Live weather / air data could not be fetched and no recent copy exists."""


def _get_json(url: str, params: dict, timeout: float = HTTP_TIMEOUT) -> dict:
    full = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(full, headers={"User-Agent": "invisible-impact-predictor/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:          # keep the source's own reason (e.g. rate limit) for the logs
        body = e.read()[:200].decode("utf-8", "replace")
        raise RuntimeError(f"{urllib.parse.urlsplit(url).netloc} HTTP {e.code}: {body}") from e


# ─── WEATHER CODES (WMO 4677, as used by Open-Meteo) ─────────────────────
_WMO = {
    0: ("Clear sky", "☀️", "🌙"), 1: ("Mainly clear", "🌤️", "🌙"), 2: ("Partly cloudy", "⛅", "☁️"),
    3: ("Overcast", "☁️", "☁️"), 45: ("Fog", "🌫️", "🌫️"), 48: ("Freezing fog", "🌫️", "🌫️"),
    51: ("Light drizzle", "🌦️", "🌧️"), 53: ("Drizzle", "🌦️", "🌧️"), 55: ("Heavy drizzle", "🌧️", "🌧️"),
    56: ("Freezing drizzle", "🌧️", "🌧️"), 57: ("Freezing drizzle", "🌧️", "🌧️"),
    61: ("Light rain", "🌦️", "🌧️"), 63: ("Rain", "🌧️", "🌧️"), 65: ("Heavy rain", "🌧️", "🌧️"),
    66: ("Freezing rain", "🌧️", "🌧️"), 67: ("Freezing rain", "🌧️", "🌧️"),
    71: ("Light snow", "🌨️", "🌨️"), 73: ("Snow", "🌨️", "🌨️"), 75: ("Heavy snow", "❄️", "❄️"),
    77: ("Snow grains", "🌨️", "🌨️"), 80: ("Light showers", "🌦️", "🌧️"), 81: ("Showers", "🌧️", "🌧️"),
    82: ("Violent showers", "⛈️", "⛈️"), 85: ("Snow showers", "🌨️", "🌨️"), 86: ("Snow showers", "🌨️", "🌨️"),
    95: ("Thunderstorm", "⛈️", "⛈️"), 96: ("Thunderstorm, hail", "⛈️", "⛈️"),
    99: ("Thunderstorm, hail", "⛈️", "⛈️"),
}


def describe_weather(code, is_day: bool = True) -> tuple[str, str]:
    name, day, night = _WMO.get(int(code) if code is not None else -1, ("Unknown", "🌡️", "🌡️"))
    return name, day if is_day else night


# ─── GEOCODING ───────────────────────────────────────────────────────────
def geocode(query: str, count: int = 5) -> list[dict]:
    data = _get_json("https://geocoding-api.open-meteo.com/v1/search",
                     {"name": query, "count": count, "language": "en", "format": "json"})
    out = []
    for r in data.get("results", []) or []:
        parts = [r.get("name"), r.get("admin1"), r.get("country")]
        out.append({"name": ", ".join(p for p in parts if p),
                    "lat": r["latitude"], "lon": r["longitude"]})
    return out


def resolve_location(lat: float | None, lon: float | None, name: str | None) -> dict:
    if lat is not None and lon is not None:
        return {"name": name or f"{lat:.3f}, {lon:.3f}", "lat": lat, "lon": lon}
    if name and name.strip() and name.strip().lower() != DEFAULT_LOCATION["name"].lower():
        try:
            hits = geocode(name.strip(), 1)
            if hits:
                return hits[0]
        except Exception:
            pass
    return dict(DEFAULT_LOCATION)


# ─── BUILDING CONDITION POINTS ───────────────────────────────────────────
def _hour_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:00")


def _rolling_mean(series: dict, end: datetime, hours: int = 24) -> float | None:
    vals = [series.get(_hour_key(end - timedelta(hours=i))) for i in range(hours)]
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def _num(v, nd=1):
    return None if v is None else round(float(v), nd)


def make_point(tkey: str, dt: datetime, now_local: datetime, w: dict,
               pm25: float | None, pm10: float | None, pm25_24: float | None, pm10_24: float | None) -> dict:
    """One hour of conditions at one place. `w` holds that hour's weather variables.
    PM2.5/PM10 are the hourly forecast; the AQI uses 24-h means, as India's NAQI is defined."""
    temp, rh = w.get("temperature_2m"), w.get("relative_humidity_2m")
    is_day = bool(w.get("is_day", 1))
    cond, icon = describe_weather(w.get("weather_code"), is_day)
    mins = round((dt - now_local.replace(minute=0, second=0, microsecond=0)).total_seconds() / 60)
    aq = naqi(pm25_24, pm10_24) if pm25_24 is not None and pm10_24 is not None else None
    return {
        "time": tkey, "hour": dt.hour,
        "label": "Now" if mins <= 0 else dt.strftime("%I %p").lstrip("0"),
        "temperature": _num(temp), "humidity": None if rh is None else round(rh),
        "apparent_temperature": _num(w.get("apparent_temperature")),
        "heat_index": heat_index_c(temp, rh) if temp is not None and rh is not None else None,
        "uv_index": _num(max(0.0, w.get("uv_index") or 0.0)),
        "wind_speed": _num(w.get("wind_speed_10m")), "wind_direction": _num(w.get("wind_direction_10m"), 0),
        "rain_prob": w.get("precipitation_probability"), "precipitation": _num(w.get("precipitation")),
        "weather_code": w.get("weather_code"), "condition": cond, "icon": icon, "is_day": is_day,
        "pm25": _num(pm25), "pm10": _num(pm10),
        "pm25_24h": _num(pm25_24), "pm10_24h": _num(pm10_24),
        "aqi": aq["aqi"] if aq else None, "aqi_category": aq["category"] if aq else None,
        "aqi_dominant": aq["dominant"] if aq else None,
    }


def build_series(wx: dict, air: dict, now_local: datetime, keep_from: datetime) -> dict:
    """{hour_key: point} for every forecast hour from keep_from on, at one location."""
    hw, ah = wx.get("hourly", {}), air.get("hourly", {})
    p25 = dict(zip(ah.get("time", []), ah.get("pm2_5", [])))
    p10 = dict(zip(ah.get("time", []), ah.get("pm10", [])))
    out = {}
    for i, tkey in enumerate(hw.get("time", [])):
        dt = datetime.fromisoformat(tkey)
        if dt < keep_from:
            continue
        w = {k: (v[i] if isinstance(v, list) and i < len(v) else None) for k, v in hw.items()}
        out[tkey] = make_point(tkey, dt, now_local, w, p25.get(tkey), p10.get(tkey),
                               _rolling_mean(p25, dt), _rolling_mean(p10, dt))
    return out


# ─── LIVE SNAPSHOT FOR ONE LOCATION ──────────────────────────────────────
def _fetch_live(loc: dict) -> dict:
    common = {"latitude": loc["lat"], "longitude": loc["lon"], "timezone": "auto"}
    wx = _get_json(WEATHER_URL, {
        **common, "past_days": 1, "forecast_days": 3,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,precipitation,"
                   "weather_code,wind_speed_10m,wind_direction_10m,uv_index",
        "hourly": HOURLY_WX,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,uv_index_max,"
                 "precipitation_probability_max,precipitation_sum",
    })
    air = _get_json(AIR_URL, {**common, "past_days": 1, "forecast_days": 3,
                              "current": "pm2_5,pm10", "hourly": HOURLY_AIR})

    offset = timedelta(seconds=wx.get("utc_offset_seconds", 0))
    now_local = datetime.now(timezone.utc).replace(tzinfo=None) + offset
    hour_start = now_local.replace(minute=0, second=0, microsecond=0)
    series = build_series(wx, air, now_local, hour_start)
    hourly = list(series.values())

    cur, acur = wx.get("current", {}), air.get("current", {})
    this_hour = series.get(_hour_key(now_local), hourly[0] if hourly else {})
    current = make_point(_hour_key(now_local), now_local, now_local,
                         {**cur, "precipitation_probability": this_hour.get("rain_prob")},
                         acur.get("pm2_5"), acur.get("pm10"),
                         this_hour.get("pm25_24h"), this_hour.get("pm10_24h"))
    current["label"] = "Now"
    current["observed_at"] = cur.get("time")

    d = wx.get("daily", {})
    daily = []
    for i, day in enumerate(d.get("time", [])):
        g = lambda k: (d.get(k) or [None] * (i + 1))[i]
        name, icon = describe_weather(g("weather_code"))
        daily.append({"date": day, "condition": name, "icon": icon,
                      "temp_max": _num(g("temperature_2m_max")), "temp_min": _num(g("temperature_2m_min")),
                      "sunrise": (g("sunrise") or "")[11:16], "sunset": (g("sunset") or "")[11:16],
                      "uv_max": _num(g("uv_index_max")), "rain_prob_max": g("precipitation_probability_max"),
                      "rain_mm": _num(g("precipitation_sum"))})
    today = now_local.strftime("%Y-%m-%d")
    daily = [x for x in daily if x["date"] >= today]
    return {"source": "live", "current": current, "hourly": hourly, "daily": daily,
            "utc_offset_seconds": int(offset.total_seconds()), "local_time": now_local,
            "sources": SOURCES}


def get_snapshot(loc: dict) -> dict:
    key = (round(loc["lat"], 2), round(loc["lon"], 2))
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit["_ts"] < CACHE_TTL:
        return {**hit, "location": loc}
    try:
        snap = _fetch_live(loc)
    except Exception as exc:
        if hit and time.time() - hit["_ts"] < STALE_OK:
            # Source is down: show the last real data we had, clearly marked with its age.
            return {**hit, "location": loc, "stale": True}
        raise LiveDataUnavailable(f"{type(exc).__name__}: {exc}") from exc
    snap["_ts"] = time.time()
    snap["fetched_at"] = datetime.now(timezone.utc).isoformat()
    snap["stale"] = False
    with _lock:
        _cache[key] = snap
    return {**snap, "location": loc}


# ─── HISTORY (past days at one place) ────────────────────────────────────
_hist_cache: dict = {}


def history(lat: float, lon: float, days: int = 30) -> dict:
    """Daily values for the past `days` days (max 92) from the same Open-Meteo models.
    Weather: model analysis of past days. Air: CAMS archive (a model, not station readings).
    Nothing is filled in: a day with no data is returned with None values."""
    days = max(7, min(92, int(days)))
    key = (round(lat, 2), round(lon, 2), days)
    hit = _hist_cache.get(key)
    if hit and time.time() - hit["_ts"] < 3600:
        return hit
    common = {"latitude": lat, "longitude": lon, "timezone": "auto", "past_days": days, "forecast_days": 1}
    wx = _get_json(WEATHER_URL, {**common, "daily": "temperature_2m_max,temperature_2m_min,"
                                 "precipitation_sum,uv_index_max,wind_speed_10m_max"}, timeout=20)
    air = _get_json(AIR_URL, {**common, "hourly": HOURLY_AIR}, timeout=20)
    ah = air.get("hourly", {})
    by_day: dict = {}
    for t, p25, p10 in zip(ah.get("time", []), ah.get("pm2_5", []), ah.get("pm10", [])):
        d = by_day.setdefault(t[:10], {"p25": [], "p10": []})
        if p25 is not None: d["p25"].append(p25)
        if p10 is not None: d["p10"].append(p10)
    d = wx.get("daily", {})
    today = (datetime.now(timezone.utc) + timedelta(seconds=wx.get("utc_offset_seconds", 0))).strftime("%Y-%m-%d")
    out = []
    for i, day in enumerate(d.get("time", [])):
        if day >= today:
            continue          # only completed days
        g = lambda k: (d.get(k) or [None] * (i + 1))[i]
        a = by_day.get(day, {"p25": [], "p10": []})
        full = len(a["p25"]) >= 18 and len(a["p10"]) >= 18     # at least 18 of 24 hours
        m25 = sum(a["p25"]) / len(a["p25"]) if full else None
        m10 = sum(a["p10"]) / len(a["p10"]) if full else None
        aq = naqi(m25, m10) if full else None
        out.append({"date": day, "temp_max": _num(g("temperature_2m_max")), "temp_min": _num(g("temperature_2m_min")),
                    "rain_mm": _num(g("precipitation_sum")), "uv_max": _num(g("uv_index_max")),
                    "wind_max": _num(g("wind_speed_10m_max")),
                    "pm25": _num(m25), "pm25_max": _num(max(a["p25"])) if full else None, "pm10": _num(m10),
                    "aqi": aq["aqi"] if aq else None, "aqi_category": aq["category"] if aq else None})
    pm = [x["pm25"] for x in out if x["pm25"] is not None]
    res = {"lat": lat, "lon": lon, "days": out,
           "pm25_mean": _num(sum(pm) / len(pm)) if pm else None,
           "sources": {"weather": "Open-Meteo (weather-model analysis of past days)",
                       "air": "CAMS air-quality archive via Open-Meteo — a model, not station readings"},
           "_ts": time.time()}
    _hist_cache[key] = res
    return res
