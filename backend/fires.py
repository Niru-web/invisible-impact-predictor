"""
Active fires from NASA FIRMS (satellite detections, last 24 hours) and the live rain-radar frame list.

FIRMS publishes public, key-free CSV files of every fire detected by the VIIRS instruments on the
NOAA-20 and NOAA-21 satellites (375 m pixels), a few hours after each overpass. A detection means
the satellite saw a hot spot (crop or garbage burning, forest fire, industrial flare). It does not
measure smoke, so the app shows fires as context and never changes the measured numbers with them.
"""
from __future__ import annotations

import csv
import io
import threading
import time
import urllib.request
from datetime import datetime, timezone

FIRMS_FILES = [
    ("NOAA-20", "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_24h.csv"),
    ("NOAA-21", "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_24h.csv"),
]
RAINVIEWER_URL = "https://api.rainviewer.com/public/weather-maps.json"
REFRESH_S = 3600            # FIRMS files update several times a day
STALE_OK_S = 6 * 3600       # if NASA can't be reached, older data is still shown (with its age)
MAX_BOX_DEG = 6

_lock = threading.Lock()
_fires: dict = {"rows": None, "fetched": 0.0, "files": []}
_radar: dict = {"data": None, "fetched": 0.0}


def _download(url: str, timeout: float = 60) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "invisible-impact-predictor/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def parse(text: str, sat: str) -> list[tuple]:
    """CSV → compact rows (lat, lon, frp MW, confidence, 'YYYY-MM-DD HHMM' UTC, satellite)."""
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        try:
            conf = r.get("confidence", "")
            if conf in ("l", "low"):          # low-confidence detections are often not fires
                continue
            rows.append((float(r["latitude"]), float(r["longitude"]), float(r.get("frp") or 0),
                         {"n": "nominal", "h": "high"}.get(conf, conf), f'{r["acq_date"]} {r["acq_time"].zfill(4)}', sat))
        except (KeyError, ValueError):
            continue
    return rows


def _load() -> None:
    rows, files = [], []
    for sat, url in FIRMS_FILES:
        try:
            rows += parse(_download(url), sat)
            files.append(sat)
        except Exception:
            continue
    if files:
        with _lock:
            _fires.update(rows=rows, fetched=time.time(), files=files)


def all_fires() -> tuple[list, float, list]:
    with _lock:
        rows, fetched, files = _fires["rows"], _fires["fetched"], _fires["files"]
    if rows is None or time.time() - fetched > REFRESH_S:
        _load()
        with _lock:
            rows, fetched, files = _fires["rows"], _fires["fetched"], _fires["files"]
    if rows is None or time.time() - fetched > STALE_OK_S:
        raise RuntimeError("NASA FIRMS unavailable")
    return rows, fetched, files


def fires_in_box(s: float, w: float, n: float, e: float) -> dict:
    if n - s > MAX_BOX_DEG or e - w > MAX_BOX_DEG:
        c, m = ((s + n) / 2, (w + e) / 2), MAX_BOX_DEG / 2
        s, n, w, e = c[0] - m, c[0] + m, c[1] - m, c[1] + m
    rows, fetched, files = all_fires()
    out = []
    for la, lo, frp, conf, t, sat in rows:
        if s <= la <= n and w <= lo <= e:
            dt = datetime.strptime(t, "%Y-%m-%d %H%M").replace(tzinfo=timezone.utc)
            out.append({"lat": la, "lon": lo, "frp": round(frp, 1), "confidence": conf, "sat": sat,
                        "utc": dt.isoformat(timespec="minutes"),
                        "hours_ago": round((time.time() - dt.timestamp()) / 3600, 1)})
    out.sort(key=lambda f: -f["frp"])
    return {"fires": out[:500], "count": len(out),
            "updated_utc": datetime.fromtimestamp(fetched, timezone.utc).isoformat(timespec="minutes"),
            "source": f"NASA FIRMS, VIIRS 375 m ({', '.join(files)}), last 24 hours",
            "note": "Each point is a hot spot a satellite saw in the last 24 hours (crop or garbage burning, forest "
                    "fire, flare). Satellites pass a few times a day and clouds can hide fires, so small or short "
                    "fires can be missed. Fires are context only: they never change the measured air numbers."}


def radar_frames() -> dict:
    """Recent radar frames (past ~2 hours) from RainViewer: {host, frames: [{time, path}]}."""
    with _lock:
        if _radar["data"] and time.time() - _radar["fetched"] < 300:
            return _radar["data"]
    import json
    d = json.loads(_download(RAINVIEWER_URL, timeout=15))
    out = {"host": d["host"], "frames": d.get("radar", {}).get("past", [])}
    with _lock:
        _radar.update(data=out, fetched=time.time())
    return out
