"""
Accuracy check: how close is the forecast model to real measurements?

Every hour (and on demand) the app takes the latest PM2.5 reading from the nearest official
monitoring station (aqicn.org: CPCB / state boards) and the CAMS model's PM2.5 for the same
place and hour (Open-Meteo), and stores both. /api/validation reports the error.

Both are put on the same scale before comparing: the station feed gives PM2.5 as a US EPA AQI
sub-index, so the model's PM2.5 (µg/m³) is converted with the official US EPA breakpoints (2024).
Nothing is estimated: if either value is missing or the reading is older than 3 hours, the
sample is skipped.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

import db
from env_data import AIR_URL, _get_json

MAX_READING_AGE_H = 3
# US EPA PM2.5 AQI breakpoints (Feb 2024 revision): (C_lo, C_hi, I_lo, I_hi), µg/m³
US_PM25_BP = [(0.0, 9.0, 0, 50), (9.1, 35.4, 51, 100), (35.5, 55.4, 101, 150),
              (55.5, 125.4, 151, 200), (125.5, 225.4, 201, 300), (225.5, 325.4, 301, 500)]
US_CATS = [(50, "Good"), (100, "Moderate"), (150, "Unhealthy for sensitive groups"),
           (200, "Unhealthy"), (300, "Very unhealthy"), (10_000, "Hazardous")]


def us_aqi_pm25(c: float) -> int:
    c = int(c * 10) / 10                      # EPA truncates to 0.1 µg/m³
    for lo, hi, ilo, ihi in US_PM25_BP:
        if c <= hi:
            return round((ihi - ilo) / (hi - lo) * (max(c, lo) - lo) + ilo)
    return 500


def us_cat(aqi: float) -> str:
    return next(n for lim, n in US_CATS if aqi <= lim)


def init() -> None:
    with db._conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS validation (
            id INTEGER PRIMARY KEY AUTOINCREMENT, logged TEXT, station_idx INTEGER, station TEXT,
            lat REAL, lon REAL, reading_time TEXT, station_aqi INTEGER, model_pm25 REAL, model_aqi INTEGER,
            UNIQUE(station_idx, reading_time))""")


def sample(lat: float, lon: float, token: str) -> dict:
    """Take one station-vs-model pair near (lat, lon). Returns what happened."""
    feed = _get_json(f"https://api.waqi.info/feed/geo:{lat};{lon}/", {"token": token})
    if feed.get("status") != "ok":
        return {"ok": False, "why": f"station API: {feed.get('data')}"}
    d = feed["data"]
    pm = (d.get("iaqi") or {}).get("pm25", {}).get("v")
    t = (d.get("time") or {}).get("s")              # station local time "YYYY-MM-DD HH:MM:SS"
    geo_ = (d.get("city") or {}).get("geo") or []
    if pm is None or not t or len(geo_) != 2:
        return {"ok": False, "why": "nearest station has no current PM2.5 reading"}
    slat, slon = float(geo_[0]), float(geo_[1])
    air = _get_json(AIR_URL, {"latitude": slat, "longitude": slon, "timezone": "auto",
                              "past_days": 1, "forecast_days": 1, "hourly": "pm2_5"})
    offset = timedelta(seconds=air.get("utc_offset_seconds", 0))
    now_local = datetime.now(timezone.utc).replace(tzinfo=None) + offset
    read = datetime.strptime(t[:19], "%Y-%m-%d %H:%M:%S")
    if now_local - read > timedelta(hours=MAX_READING_AGE_H):
        return {"ok": False, "why": f"latest station reading is old ({t})"}
    hk = read.strftime("%Y-%m-%dT%H:00")
    hourly = air.get("hourly", {})
    model = dict(zip(hourly.get("time", []), hourly.get("pm2_5", []))).get(hk)
    if model is None:
        return {"ok": False, "why": "no model value for that hour"}
    row = (datetime.now(timezone.utc).isoformat(timespec="seconds"), d.get("idx"),
           (d.get("city") or {}).get("name", ""), slat, slon, t[:16], int(round(float(pm))),
           round(float(model), 1), us_aqi_pm25(float(model)))
    with db._conn() as c:
        try:
            c.execute("INSERT INTO validation (logged, station_idx, station, lat, lon, reading_time, station_aqi,"
                      " model_pm25, model_aqi) VALUES (?,?,?,?,?,?,?,?,?)", row)
        except sqlite3.IntegrityError:
            return {"ok": True, "duplicate": True, "station": row[2]}
    return {"ok": True, "station": row[2], "station_aqi": row[6], "model_aqi": row[8]}


def report(days: int = 7) -> dict:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    with db._conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM validation WHERE logged >= ? ORDER BY reading_time", (since,))]
    n = len(rows)
    if not n:
        return {"n": 0, "rows": [], "stations": []}
    err = [r["model_aqi"] - r["station_aqi"] for r in rows]
    same = sum(1 for r in rows if us_cat(r["model_aqi"]) == us_cat(r["station_aqi"]))
    within = sum(1 for e in err if abs(e) <= 25)
    return {"n": n, "rows": rows,
            "mae": round(sum(abs(e) for e in err) / n, 1),          # mean absolute error, AQI points
            "bias": round(sum(err) / n, 1),                          # + = model reads higher than stations
            "same_category_pct": round(same / n * 100),
            "within_25_pct": round(within / n * 100),
            "stations": sorted({r["station"] for r in rows}),
            "first": rows[0]["reading_time"], "last": rows[-1]["reading_time"]}


# ─── hourly logger ───────────────────────────────────────
_places: dict = {}           # rounded (lat, lon) -> last time it was asked for
_started = False


def remember(lat: float, lon: float) -> None:
    """Places people look at get sampled too (at most 5, most recent)."""
    _places[(round(lat, 2), round(lon, 2))] = time.time()
    for k in sorted(_places, key=_places.get)[:-5]:
        _places.pop(k, None)


def start(get_token, default: tuple, every_s: int = 3600) -> None:
    global _started
    if _started:
        return
    _started = True

    def loop():
        time.sleep(20)
        while True:
            tok = get_token()
            if tok:
                for lat, lon in {default, *_places.keys()}:
                    try:
                        sample(lat, lon, tok)
                    except Exception:
                        pass               # a failed sample is simply not recorded
            time.sleep(every_s)
    threading.Thread(target=loop, daemon=True, name="validation-logger").start()
