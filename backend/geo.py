"""
Map features:
  • area_conditions() — live weather + air on a grid covering an area (around you, or
                        around a whole route), so you see the surroundings, not just the line
  • route_impact()    — real walking / cycling / driving routes; each stretch gets the
                        forecast for the hour you would pass it
  • place_search()    — worldwide place search (OpenStreetMap Nominatim)

Data: Open-Meteo weather (~2–11 km grid) and CAMS air quality (~10–45 km grid). Nearby
streets therefore often share the same values; the app says so instead of inventing detail.
"""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.error
from datetime import datetime, timedelta, timezone

import osm
import scoring
from env_data import AIR_URL, HOURLY_AIR, HOURLY_WX, WEATHER_URL, _get_json, _hour_key, build_series

CACHE_TTL = 600
_cache: dict = {}
_lock = threading.Lock()

MODES = {
    "foot": {"label": "Walking", "server": "routed-foot"},
    "bike": {"label": "Cycling", "server": "routed-bike"},
    "car":  {"label": "Vehicle", "server": "routed-car"},
}
RESOLUTION_NOTE = ("Weather comes from forecast models with a ~2–11 km grid and air quality from the CAMS "
                   "model (~10–45 km), so neighbouring streets often share the same value.")


def _cached(key, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (time.time(), val)
    return val


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ─── MULTI-POINT CONDITIONS ──────────────────────────────────────────────
def _as_list(data):
    return data if isinstance(data, list) else [data]


def fetch_points(points: list[tuple[float, float]], tz: str = "auto") -> tuple[list[dict], int]:
    """Hourly live conditions (next ~3 days) for many points, in two API calls.
    Returns ({hour_key: point} per input point, utc_offset_seconds). tz="GMT" keys every point by UTC
    hour, for points in different time zones."""
    lats = ",".join(f"{p[0]:.4f}" for p in points)
    lons = ",".join(f"{p[1]:.4f}" for p in points)
    common = {"latitude": lats, "longitude": lons, "timezone": tz}
    wx = _as_list(_get_json(WEATHER_URL, {**common, "past_days": 1, "forecast_days": 3,
                                          "hourly": HOURLY_WX}, timeout=20))
    air = _as_list(_get_json(AIR_URL, {**common, "past_days": 1, "forecast_days": 3,
                                       "hourly": HOURLY_AIR}, timeout=20))
    offset = wx[0].get("utc_offset_seconds", 0)
    now_local = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=offset)
    keep = now_local.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    return [build_series(w, a, now_local, keep) for w, a in zip(wx, air)], offset


def _at(series: dict, t: datetime) -> dict | None:
    return series.get(_hour_key(t))


# ─── AREA CONDITIONS (grid) ──────────────────────────────────────────────
AREA_MIN_STEP = 0.05      # ° (~5.5 km). Finer than this only repeats the same model cell.
AREA_MAX_SIDE = 9         # at most 9 × 9 = 81 points per request (enough for a smooth heatmap)


def area_conditions(s: float, w: float, n: float, e: float, sensitivity: dict,
                    in_minutes: int = 0) -> dict:
    """Live conditions on a grid covering the box, for the hour `in_minutes` from now."""
    if n - s < 2 * AREA_MIN_STEP:
        c = (n + s) / 2; s, n = c - AREA_MIN_STEP, c + AREA_MIN_STEP
    if e - w < 2 * AREA_MIN_STEP:
        c = (e + w) / 2; w, e = c - AREA_MIN_STEP, c + AREA_MIN_STEP
    rows = max(2, min(AREA_MAX_SIDE, math.ceil((n - s) / AREA_MIN_STEP - 1e-6)))
    cols = max(2, min(AREA_MAX_SIDE, math.ceil((e - w) / AREA_MIN_STEP - 1e-6)))
    dlat, dlon = (n - s) / rows, (e - w) / cols
    centres = [(s + (r + 0.5) * dlat, w + (c + 0.5) * dlon) for r in range(rows) for c in range(cols)]
    key = ("area", round(s, 3), round(w, 3), round(n, 3), round(e, 3), rows, cols)
    series, offset, fetched = _cached(key, lambda: (*fetch_points(centres), time.time()))
    t = (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=offset, minutes=in_minutes))
    cells = []
    for (clat, clon), ser in zip(centres, series):
        cond = _at(ser, t)
        if not cond:
            continue
        imp = scoring.impact_score(cond, sensitivity)
        cells.append({**{k: cond[k] for k in CELL_KEYS},
                      "lat": round(clat, 5), "lon": round(clon, 5),
                      "bounds": [[clat - dlat / 2, clon - dlon / 2], [clat + dlat / 2, clon + dlon / 2]],
                      "score": imp["total_score"], "risk": imp["risk_level"], "main_driver": imp["main_driver"]})
    return {"cells": cells, "rows": rows, "cols": cols, "alerts": area_alerts(cells),
            "cell_km": round(dlat * 111, 1), "time": t.strftime("%I:%M %p").lstrip("0"),
            "box": [[s, w], [n, e]],
            "updated_utc": datetime.fromtimestamp(fetched, timezone.utc).isoformat(timespec="seconds"),
            "note": RESOLUTION_NOTE}


CELL_KEYS = ("temperature", "apparent_temperature", "humidity", "heat_index", "uv_index", "wind_speed",
             "wind_direction", "rain_prob", "precipitation", "weather_code", "condition", "icon", "pm25", "pm10", "aqi",
             "aqi_category")


def impact_grid(lat: float, lon: float, sensitivity: dict, n: int = 5, step_km: float = 6.0) -> dict:
    """Area conditions around a point (the map before a route is planned)."""
    half = step_km * n / 2
    dlat = half / 111.0
    dlon = half / (111.0 * max(0.2, math.cos(math.radians(lat))))
    out = area_conditions(lat - dlat, lon - dlon, lat + dlat, lon + dlon, sensitivity)
    out["step_km"] = out["cell_km"]
    return out


# ─── ROUTES ──────────────────────────────────────────────────────────────
VALHALLA_URL = "https://valhalla1.openstreetmap.de/route"
VALHALLA_COSTING = {"routed-foot": "pedestrian", "routed-bike": "bicycle", "routed-car": "auto"}


def _osrm(server: str, pts: list, alternatives: bool, timeout: float) -> dict:
    url = (f"https://routing.openstreetmap.de/{server}/route/v1/driving/"
           + ";".join(f"{p[1]:.6f},{p[0]:.6f}" for p in pts))
    params = {"alternatives": "true" if alternatives else "false", "overview": "full", "geometries": "geojson"}
    try:
        try:
            return _get_json(url, params, timeout=timeout)
        except urllib.error.HTTPError as exc:     # the free router is sometimes briefly busy: try once more
            if exc.code not in (429, 500, 502, 503, 504):
                raise
            time.sleep(1.5)
            return _get_json(url, params, timeout=timeout)
    except (urllib.error.URLError, OSError) as exc:
        # routing.openstreetmap.de runs each mode on its own server, and one can be down for days
        # (e.g. the walking one answering 502). Fall back to FOSSGIS Valhalla on the same OSM data.
        if isinstance(exc, urllib.error.HTTPError) and exc.code not in (429, 500, 502, 503, 504):
            raise
        try:
            return _valhalla(server, pts, alternatives, timeout)
        except Exception:
            raise exc from None


def _valhalla(server: str, pts: list, alternatives: bool, timeout: float) -> dict:
    """Same request on Valhalla, asking for its OSRM-compatible reply so nothing else changes."""
    locs = [{"lat": p[0], "lon": p[1], "type": "break" if i in (0, len(pts) - 1) else "through"}
            for i, p in enumerate(pts)]
    req = {"locations": locs, "costing": VALHALLA_COSTING.get(server, "pedestrian"),
           "format": "osrm", "shape_format": "geojson"}
    if alternatives and len(pts) == 2:
        req["alternates"] = 2
    return _get_json(VALHALLA_URL, {"json": json.dumps(req, separators=(",", ":"))}, timeout=timeout)


def _cells(coords: list, size: float = 0.001) -> list:
    """Route coordinates as ~100 m grid cells (lon/lat order, as OSRM returns them)."""
    return [(round(c[1] / size), round(c[0] / size)) for c in coords]


def _is_distinct(cand: dict, others: list, max_overlap: float = 0.75) -> bool:
    """A real alternative: mostly on different roads, and no out-and-back detour (a via point
    on a dead end makes the router go there and come back the same way)."""
    cc = _cells(cand["geometry"]["coordinates"])
    if not cc:
        return False
    seen, back = set(), 0
    for i, c in enumerate(cc):
        if c in seen and cc[i - 1] != c:
            back += 1
        seen.add(c)
    if back / len(cc) > 0.05:
        return False
    near = lambda c: any((c[0] + dx, c[1] + dy) in o for dx in (-1, 0, 1) for dy in (-1, 0, 1))
    for o in [set(_cells(r["geometry"]["coordinates"])) for r in others]:
        if sum(1 for c in cc if near(c)) / len(cc) > max_overlap:
            return False
    return True


def fetch_routes(mode: str, a: tuple, b: tuple) -> list[dict]:
    server = MODES[mode]["server"]
    data = _osrm(server, [a, b], True, 30)
    if data.get("code") == "NoRoute":
        raise NoRoute("no road route")
    if data.get("code") != "Ok":
        raise ValueError(data.get("message") or data.get("code") or "routing failed")
    # The router moves each end to the nearest road it can reach. If that is far away (e.g. an
    # island with no road link), the "route" would end somewhere else entirely, so refuse it.
    if any(w.get("distance", 0) > MAX_SNAP_M for w in data.get("waypoints", [])):
        raise NoRoute("nearest reachable road is too far from the point")
    routes = data["routes"][:3]
    if len(routes) < 3:
        routes += _via_alternatives(server, a, b, routes, 3 - len(routes))
    return routes


def _via_alternatives(server: str, a: tuple, b: tuple, have: list, want: int) -> list:
    """The router often returns a single route. Ask it for real roads passing a point to the left
    and to the right of the straight line, and keep only results that are genuinely different
    and not much slower (≤ 1.5 × the fastest)."""
    crow = haversine_km(a[0], a[1], b[0], b[1])
    if crow < 0.8:
        return []
    off_km = min(25.0, max(0.4, 0.18 * crow))
    mlat, mlon = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    kx = 111.0 * max(0.2, math.cos(math.radians(mlat)))
    dx, dy = (b[1] - a[1]) * kx, (b[0] - a[0]) * 111.0           # km east, km north
    n = math.hypot(dx, dy) or 1
    px, py = -dy / n, dx / n                                     # unit perpendicular
    best = min(r["duration"] for r in have)
    out = []
    for side in (1, -1):
        via = (mlat + side * py * off_km / 111.0, mlon + side * px * off_km / kx)
        try:
            d = _osrm(server, [a, via, b], False, 15)
        except Exception:
            continue
        if d.get("code") != "Ok" or not d.get("routes"):
            continue
        if d.get("waypoints") and d["waypoints"][1].get("distance", 0) > off_km * 500:
            continue                                             # no road near the via point
        r = d["routes"][0]
        if r["duration"] <= 1.5 * best and _is_distinct(r, have + out):
            r["via"] = True
            out.append(r)
        if len(out) >= want:
            break
    return out


def _sample(coords: list, max_samples: int = 60) -> list[dict]:
    """Split a [lat, lon] polyline into ~equal-length segments."""
    cum = [0.0]
    for p, q in zip(coords, coords[1:]):
        cum.append(cum[-1] + haversine_km(p[0], p[1], q[0], q[1]))
    total = cum[-1] or 1e-9
    n = max(1, min(max_samples, math.ceil(total / 0.15)))
    segs, start = [], 0
    for k in range(1, n + 1):
        target = total * k / n
        end = next((i for i in range(start + 1, len(cum)) if cum[i] >= target), len(cum) - 1)
        part = coords[start:end + 1]
        if len(part) >= 2:
            mid = part[len(part) // 2]
            segs.append({"coords": part, "mid": mid,
                         "frac_start": cum[start] / total, "frac_end": cum[end] / total})
        start = end
    return segs


# ─── TRIP EXPOSURE (calculated from the live forecast with standard constants) ──
# Breathing rates: US EPA Exposure Factors Handbook (2011), ch. 6 — adults, moderate activity
# ≈ 1.6 m³/h (walking), high activity ≈ 2.9 m³/h (cycling). Not calculated in a vehicle: what
# gets inside depends on windows, AC and filters, which the app can't know.
BREATH_M3_H = {"foot": 1.6, "bike": 2.9}
HEAT_STRESS_C = 32        # NOAA heat index "extreme caution" threshold


def _prepare(routes: list, feats: list, by_cell: dict, cell) -> list:
    """Per route, per segment: the places touching it and its hourly forecast."""
    out = []
    for r in routes:
        segs = []
        for s in r["segments"]:
            ser = by_cell.get(cell(s["mid"]), {})
            if ser:
                segs.append({**s, "series": ser,
                             "hits": osm.segment_effects(s["coords"], feats) if feats else []})
        out.append(segs)
    return out


def _exposure(r: dict, segs: list, depart_local, sensitivity: dict, mode: str) -> tuple[float, float | None]:
    """Score × hours along the trip (lower = healthier) and PM2.5 breathed in (µg)."""
    dur_h = r["duration"] / 3600
    exp_ = pm = 0.0
    for s in segs:
        t = depart_local + timedelta(hours=dur_h * (s["frac_start"] + s["frac_end"]) / 2)
        cond = _at(s["series"], t)
        if not cond:
            continue
        hours = dur_h * (s["frac_end"] - s["frac_start"])
        exp_ += scoring.impact_score(cond, sensitivity)["total_score"] * hours
        if mode in BREATH_M3_H and cond["pm25"] is not None:
            pm += cond["pm25"] * BREATH_M3_H[mode] * hours
    return exp_, (pm if mode in BREATH_M3_H else None)


def departure_sweep(routes: list, prepared: list, now_local, mode: str, sensitivity: dict,
                    step_min: int = 30, horizon_min: int = 720) -> dict:
    """Departure Time Machine: the same trip for every departure in the next 12 hours."""
    slots = []
    for dep in range(0, horizon_min + 1, step_min):
        t0 = now_local + timedelta(minutes=dep)
        res = [_exposure(r, segs, t0, sensitivity, mode) for r, segs in zip(routes, prepared)]
        best = min(range(len(res)), key=lambda i: res[i][0])
        mid = prepared[best][len(prepared[best]) // 2] if prepared[best] else None
        cond = _at(mid["series"], t0) if mid else None
        slots.append({"depart_in": dep, "label": t0.strftime("%I:%M %p").lstrip("0"), "hour": t0.hour,
                      "cost": round(res[best][0], 1),
                      "pm25_ug": None if res[best][1] is None else round(res[best][1]),
                      "route": best, "icon": cond and cond["icon"], "temp": cond and cond["temperature"],
                      "rain_prob": cond and cond["rain_prob"]})
    # Only suggest sensible times to leave (5 AM – 10 PM), unless the whole window is at night.
    awake = [s for s in slots if 5 <= s["hour"] < 22] or slots
    best = min(awake, key=lambda s: s["cost"])
    worst = max(slots, key=lambda s: s["cost"])
    now = slots[0]
    saving = round((1 - best["cost"] / now["cost"]) * 100) if now["cost"] > 0 else 0
    return {"slots": slots, "best": best, "worst": worst, "now": now, "saving_pct": max(0, saving)}


SAFETY_LABELS: dict = {}      # filled once SAFETY_RULES is defined (below)


def _rate_departure(r: dict, segs: list, t0, mode: str) -> dict:
    """One route, one departure time: km to avoid / needing caution and km-weighted PM2.5, using the
    official limits and the forecast for the hour you'd pass each stretch."""
    dur_h, total = r["duration"] / 3600, r["distance"] / 1000
    km = {"safe": 0.0, "caution": 0.0, "avoid": 0.0}
    pm_sum = pm_km = unknown = 0.0
    why: dict = {}
    for sg in segs:
        cond = _at(sg["series"], t0 + timedelta(hours=dur_h * (sg["frac_start"] + sg["frac_end"]) / 2))
        k = total * (sg["frac_end"] - sg["frac_start"])
        if not cond:
            unknown += k
            continue
        level, found, _ = segment_safety(cond, mode)
        km[level] += k
        for f in found:
            why[f[0]] = why.get(f[0], 0) + k
        if cond.get("pm25") is not None:
            pm_sum += cond["pm25"] * k
            pm_km += k
    return {"avoid_km": round(km["avoid"], 1), "caution_km": round(km["caution"], 1),
            "pm25": round(pm_sum / pm_km, 1) if pm_km else None, "unknown_km": round(unknown, 1),
            "why": [w for w, _ in sorted(why.items(), key=lambda x: -x[1])]}


def _narrow(items: list, key, tol: float) -> list:
    vals = [key(x) for x in items if key(x) is not None]
    if not vals:
        return items
    m = min(vals)
    return [x for x in items if key(x) is not None and key(x) - m < tol]


PM_WAIT_TOL = 5          # µg/m³: smaller differences in route PM2.5 aren't worth waiting for


def best_times(routes: list, prepared: list, now_local, mode: str, step_min: int = 30,
               horizon_min: int = 720) -> dict | None:
    """Best time to leave in the next 12 hours, judged like the route analysis: least distance to avoid,
    then least needing caution, then cleanest air. A difference must be meaningful to count, and among
    equally good times the earliest wins (no point waiting for nothing)."""
    if not routes:
        return None
    tol = max(0.5, 0.1 * min(r["distance"] for r in routes) / 1000)
    slots = []
    first = step_min - now_local.minute % step_min                 # next :00 / :30 after "now"
    for dep in [0] + list(range(first, horizon_min + 1, step_min)):
        t0 = now_local + timedelta(minutes=dep)
        rated = [{**_rate_departure(r, segs, t0, mode), "route": i, "min": r["duration"] / 60}
                 for i, (r, segs) in enumerate(zip(routes, prepared))]
        rated = [x for x in rated if x["unknown_km"] < 0.5 * routes[x["route"]]["distance"] / 1000]
        if not rated:
            continue                                     # beyond the forecast: not assessed
        c = _narrow(_narrow(_narrow(rated, lambda x: x["avoid_km"], tol), lambda x: x["caution_km"], tol),
                    lambda x: x["pm25"], 2)
        b = min(c, key=lambda x: x["min"])
        b.pop("min")
        level = "avoid" if b["avoid_km"] >= 0.1 else "caution" if b["caution_km"] >= 0.1 else "safe"
        arrive = t0 + timedelta(seconds=routes[b["route"]]["duration"])
        slots.append({**b, "depart_in": dep, "label": t0.strftime("%I:%M %p").lstrip("0"), "hour": t0.hour,
                      "arrive": arrive.strftime("%I:%M %p").lstrip("0"), "level": level,
                      "why_text": [SAFETY_LABELS.get(w, w) for w in b["why"][:2]]})
    if not slots:
        return None
    awake = [x for x in slots if 5 <= x["hour"] < 22] or slots
    c = _narrow(_narrow(awake, lambda x: x["avoid_km"], tol), lambda x: x["caution_km"], tol)
    best = min(c, key=lambda x: (x["pm25"] if x["pm25"] is not None else 1e9, x["depart_in"]))
    now = slots[0]
    # leaving now is as good unless the best time is meaningfully safer or cleaner
    same = now is best or (now["avoid_km"] - best["avoid_km"] < tol and now["caution_km"] - best["caution_km"] < tol
                           and (now["pm25"] is None or best["pm25"] is None or now["pm25"] - best["pm25"] < PM_WAIT_TOL))
    def desc(x):
        if x["level"] == "safe":
            return "safe all the way" + (f" (PM2.5 about {x['pm25']} µg/m³)" if x["pm25"] is not None else "")
        bad = x["avoid_km"] if x["level"] == "avoid" else x["caution_km"]
        return (f"{bad} km {'to avoid' if x['level'] == 'avoid' else 'needing caution'}"
                + (f" ({', '.join(x['why_text']).lower()})" if x["why_text"] else ""))
    if same:
        text = f"Now is a good time to leave: {desc(now)}. Waiting in the next 12 hours won't make the trip safer."
    else:
        text = (f"Best time to leave: {best['label']} (arrive about {best['arrive']}): {desc(best)}. "
                f"Leaving now: {desc(now)}.")
    return {"slots": slots, "best": best, "now": now, "now_is_best": same, "text": text, "step_min": step_min}


def route_impact(origin: tuple, dest: tuple, mode: str, sensitivity: dict,
                 skin_med: float, depart_in_min: int = 0, extra_feats: list | None = None,
                 stations: list | None = None) -> dict:
    if mode not in MODES:
        raise ValueError("mode must be foot, bike or car")
    m = MODES[mode]
    key = ("route", mode, round(origin[0], 4), round(origin[1], 4), round(dest[0], 4), round(dest[1], 4))
    raw = _cached(key, lambda: fetch_routes(mode, origin, dest))

    routes = []
    for r in raw:
        coords = [[c[1], c[0]] for c in r["geometry"]["coordinates"]]
        routes.append({"coords": coords, "distance": r["distance"], "duration": r["duration"],
                       "segments": _sample(coords)})

    if max(r["distance"] for r in routes) / 1000 > STREET_DETAIL_KM:
        feats, street_status = [], "too_large"
    else:
        feats, street_status = osm.features_for_route([r["coords"] for r in routes])
    feats = list(feats) + list(extra_feats or [])

    # Live conditions for every segment midpoint, deduplicated to ~2 km cells.
    cell = lambda p: (round(p[0] / 0.02) * 0.02, round(p[1] / 0.02) * 0.02)
    cells = sorted({cell(s["mid"]) for r in routes for s in r["segments"]})
    series, offset, fetched = _cached(("pts", tuple(cells)), lambda: (*fetch_points(cells), time.time()))
    by_cell = dict(zip(cells, series))
    prepared = _prepare(routes, feats, by_cell, cell)

    now_local = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=offset)
    depart_local = now_local + timedelta(minutes=depart_in_min)
    outdoors = mode in BREATH_M3_H
    out = []
    for idx, (r, segs) in enumerate(zip(routes, prepared)):
        dur_h = r["duration"] / 3600
        exp_ = uv = weighted = pm_ug = heat_min = 0.0
        peak = 0
        drivers: dict = {}
        segs_out, seg_hits = [], []
        worst = None
        vals = {k: [] for k in ("temperature", "apparent_temperature", "pm25", "aqi", "rain_prob", "uv_index", "wind_speed")}
        for s in segs:
            t_mid = depart_local + timedelta(hours=dur_h * (s["frac_start"] + s["frac_end"]) / 2)
            cond = _at(s["series"], t_mid)
            if not cond:
                continue
            hits = s["hits"]
            imp = scoring.impact_score(cond, sensitivity)
            score = imp["total_score"]
            hours = dur_h * (s["frac_end"] - s["frac_start"])
            km0 = r["distance"] / 1000 * s["frac_start"]
            tlabel = t_mid.strftime("%I:%M %p").lstrip("0")
            seg_hits.append({"km": km0, "seg_km": r["distance"] / 1000 * (s["frac_end"] - s["frac_start"]),
                             "time": tlabel, "mid": s["mid"], "score": score, "hits": hits})
            exp_ += score * hours
            weighted += score * hours
            if outdoors:
                uv += scoring.SED_PER_UVI_HOUR * (cond["uv_index"] or 0) * hours
                if cond["pm25"] is not None:
                    pm_ug += cond["pm25"] * BREATH_M3_H[mode] * hours
                if (cond["heat_index"] or 0) >= HEAT_STRESS_C:
                    heat_min += hours * 60
            for k in vals:
                if cond.get(k) is not None:
                    vals[k].append(cond[k])
            peak = max(peak, score)
            drivers[imp["main_driver"]] = drivers.get(imp["main_driver"], 0) + hours
            seg = {"coords": [[round(p[0], 5), round(p[1], 5)] for p in s["coords"]],
                   "mid": [round(s["mid"][0], 5), round(s["mid"][1], 5)],
                   "score": score, "risk": imp["risk_level"], "main_driver": imp["main_driver"],
                   **{k: cond[k] for k in CELL_KEYS},
                   "time": tlabel, "km": round(km0, 2),
                   "features": [osm.KINDS[k]["icon"] + " " + osm.KINDS[k]["label"]
                                for k in sorted({h["kind"] for h in hits})]}
            segs_out.append(seg)
            if worst is None or score > worst["score"]:
                worst = {"score": score, "lat": seg["mid"][0], "lon": seg["mid"][1], "time": tlabel,
                         "km": seg["km"], "main_driver": imp["main_driver"], "features": seg["features"]}
        along = merge_along(seg_hits)
        rng = lambda k: [min(vals[k]), max(vals[k])] if vals[k] else None
        out.append({
            "id": idx, "distance_km": round(r["distance"] / 1000, 2),
            "duration_min": max(1, round(r["duration"] / 60)),
            "avg_score": round(weighted / dur_h) if dur_h else 0, "peak_score": peak,
            "risk": scoring.risk_level(round(weighted / dur_h) if dur_h else 0),
            "exposure": round(exp_, 1),
            "main_driver": max(drivers, key=drivers.get) if drivers else None,
            "weather": {"temp": rng("temperature"), "feels": rng("apparent_temperature"),
                        "pm25": rng("pm25"), "aqi": rng("aqi"), "rain_prob_max": max(vals["rain_prob"], default=None),
                        "uv_max": max(vals["uv_index"], default=None), "wind_max": max(vals["wind_speed"], default=None)},
            "receipt": {"outdoors": outdoors,
                        "pm25_ug": round(pm_ug, 1) if outdoors else None,
                        "uv_sed": round(uv, 2) if outdoors else None,
                        "uv_pct": round(uv / skin_med * 100) if outdoors else None,
                        "heat_min": round(heat_min) if outdoors else None,
                        "relief_spots": sum(1 for a in along if a["good"]),
                        "reported": sum(1 for a in along if a["kind"].startswith("r_"))},
            "checkpoints": _checkpoints(segs_out),
            "alerts": route_alerts(segs_out, r["distance"] / 1000),
            "sections": route_sections(attach_stations(segs_out, stations), round(r["distance"] / 1000, 2), mode),
            "segments": segs_out, "along": along,
            "counts": {k: sum(1 for a in along if a["kind"] == k) for k in osm.KINDS
                       if any(a["kind"] == k for a in along)},
            "worst": worst,
        })

    for r in out:
        r["safety"] = assess_route(r, mode)
    rec = recommend(out)
    if out:
        fastest = min(out, key=lambda r: r["duration_min"])
        healthiest = out[rec["route"]]
        pms = [r["receipt"]["pm25_ug"] for r in out if r["receipt"]["pm25_ug"] is not None]
        for r in out:
            r["fastest"] = r is fastest
            r["recommended"] = r is healthiest
            if pms and r["receipt"]["pm25_ug"] is not None:
                r["receipt"]["avoided_ug"] = round(max(pms) - r["receipt"]["pm25_ug"], 1)
    return {"mode": mode, "mode_label": m["label"],
            "depart_local": depart_local.strftime("%I:%M %p").lstrip("0"),
            "depart_in_min": depart_in_min, "routes": out, "recommendation": rec,
            "time_machine": departure_sweep(routes, prepared, now_local, mode, sensitivity) if out else None,
            "best_time": best_times(routes, prepared, now_local, mode) if out else None,
            "street_level": street_status,
            "updated_utc": datetime.fromtimestamp(fetched, timezone.utc).isoformat(timespec="seconds"),
            "note": ("Values are the outdoor conditions along the road; inside a vehicle depends on "
                     "windows and AC." if mode == "car" else
                     "Each stretch uses the live forecast for the hour you'd pass it."),
            "resolution_note": RESOLUTION_NOTE}


# ─── RISK ALERTS ─────────────────────────────────────────────────────────
# Only official thresholds, applied to the live values. Nothing is guessed.
RISK_RULES = [
    # key, icon, title, test, why (the threshold and who sets it)
    ("storm", "⛈️", "Thunderstorm", lambda c: (c.get("weather_code") or 0) >= 95,
     "Thunderstorm forecast (WMO weather code 95+)."),
    ("rain", "🌧️", "Rain likely",
     lambda c: (c.get("rain_prob") or 0) >= 70 or (c.get("precipitation") or 0) >= 4,
     "Rain chance ≥ 70 % or ≥ 4 mm in the hour."),
    ("air", "😷", "Unhealthy air", lambda c: c.get("aqi") is not None and c["aqi"] > 100,
     "India NAQI above 100: breathing discomfort for people with asthma, lung or heart disease (CPCB)."),
    ("pm", "🌫️", "PM2.5 above the national limit", lambda c: c.get("pm25") is not None and c["pm25"] > 60,
     "PM2.5 above 60 µg/m³, India's 24-hour limit (NAAQS), at this hour."),
    ("heat", "🥵", "Heat stress", lambda c: c.get("heat_index") is not None and c["heat_index"] >= 32,
     "Heat index ≥ 32 °C: 'extreme caution' on the NOAA scale (≥ 41 °C is 'danger')."),
    ("uv", "☀️", "Very high UV", lambda c: (c.get("uv_index") or 0) >= 8,
     "UV index ≥ 8: 'very high' on the WHO scale — skin can burn in 15–25 minutes."),
    ("wind", "💨", "Strong wind", lambda c: (c.get("wind_speed") or 0) >= 50,
     "Wind ≥ 50 km/h ('strong gale' on the Beaufort scale starts at 75)."),
]
RISK_VALUE = {"storm": ("weather_code", ""), "rain": ("rain_prob", "%"), "air": ("aqi", " NAQI"),
              "pm": ("pm25", " µg/m³"), "heat": ("heat_index", "°C"), "uv": ("uv_index", ""),
              "wind": ("wind_speed", " km/h")}


def _peak_text(key: str, c: dict) -> str:
    if key == "storm":
        return c.get("condition") or "Thunderstorm"
    f, unit = RISK_VALUE[key]
    return f"{c.get(f)}{unit}"


def route_alerts(segs: list, total_km: float) -> list:
    """Stretches of a route where a live value crosses an official threshold, plus stretches whose
    PM2.5 is clearly higher than the rest of the route (≥ 1.5 × the route median and ≥ 35 µg/m³)."""
    pms = sorted(s["pm25"] for s in segs if s.get("pm25") is not None)
    median = pms[len(pms) // 2] if pms else None
    rules = list(RISK_RULES)
    if median:
        rules.append(("hot", "📍", "Pollution hot spot on this route",
                      lambda c: c.get("pm25") is not None and c["pm25"] >= max(35, 1.5 * median),
                      f"PM2.5 here is at least 1.5 × the route's typical {round(median)} µg/m³."))
    out = []
    for key, icon, title, test, why in rules:
        run = None
        for i, sg in enumerate(segs):
            end = segs[i + 1]["km"] if i + 1 < len(segs) else total_km
            if test(sg):
                f = RISK_VALUE.get(key, ("pm25", ""))[0]
                if run is None:
                    run = {"type": key, "icon": icon, "title": title, "why": why, "from_km": sg["km"],
                           "to_km": round(end, 2), "time": sg["time"], "i0": i, "i1": i, "peak": sg}
                else:
                    run["to_km"], run["i1"] = round(end, 2), i
                    if (sg.get(f) or 0) > (run["peak"].get(f) or 0):
                        run["peak"] = sg
            elif run:
                out.append(run); run = None
        if run:
            out.append(run)
    for a in out:
        pk = a.pop("peak")
        a["value"] = _peak_text(a["type"] if a["type"] != "hot" else "pm", pk)
        a["lat"], a["lon"] = pk["mid"]
    return sorted(out, key=lambda a: a["from_km"])


def area_alerts(cells: list) -> list:
    """Grid points in the surrounding area where a live value crosses an official threshold."""
    out = []
    for c in cells:
        hit = [(k, ic, t) for k, ic, t, test, _ in RISK_RULES if test(c)]
        if hit:
            out.append({"lat": c["lat"], "lon": c["lon"], "types": [h[0] for h in hit],
                        "icons": "".join(h[1] for h in hit), "titles": [h[2] for h in hit],
                        "values": [_peak_text(h[0], c) for h in hit]})
    return out


# ─── ROUTE SAFETY ANALYSIS ───────────────────────────────────────────────
# Every stretch is rated Safe / Caution / Avoid from its live values, using official scales only.
# A factor without data is "not assessed"; it never counts as safe and is never guessed.
#   key: (label, value field, unit, caution test, avoid test, caution text, avoid text, outdoor-only?)
SAFETY_RULES = [
    ("air", "Air quality", "aqi", " AQI",
     lambda v: v > 100, lambda v: v > 200,
     "AQI above 100 — uncomfortable for people with asthma, lung or heart disease (CPCB NAQI)",
     "AQI above 200 ('Poor') — breathing discomfort for most people (CPCB NAQI)", False),
    ("pm", "PM2.5", "pm25", " µg/m³",
     lambda v: v > 60, lambda v: v > 120,
     "PM2.5 above India's 60 µg/m³ limit (NAAQS)", "PM2.5 more than twice India's 60 µg/m³ limit (NAAQS)", False),
    ("heat", "Heat index", "heat_index", " °C",
     lambda v: v >= 32, lambda v: v >= 41,
     "Heat index 32 °C or more — 'extreme caution' (NOAA)", "Heat index 41 °C or more — 'danger' (NOAA)", True),
    ("uv", "UV", "uv_index", "",
     lambda v: v >= 8, lambda v: v >= 11,
     "UV 8 or more — 'very high', skin burns in 15–25 min (WHO)", "UV 11 or more — 'extreme' (WHO)", True),
    ("rain", "Rain", "precipitation", " mm/h",
     lambda v: v >= 2.5, lambda v: v >= 7.6,
     "Moderate rain (2.5 mm/h or more)", "Heavy rain (7.6 mm/h or more) — poor visibility and waterlogging", False),
    ("rainp", "Rain chance", "rain_prob", "%",
     lambda v: v >= 70, lambda v: False, "Rain likely (70 % chance or more)", "", False),
    ("storm", "Thunderstorm", "weather_code", "",
     lambda v: v >= 95, lambda v: v >= 95, "", "Thunderstorm forecast (WMO code 95+)", False),
    ("wind", "Wind", "wind_speed", " km/h",
     lambda v: v >= 39, lambda v: v >= 62,
     "Strong wind (39 km/h or more, Beaufort 6+)", "Gale (62 km/h or more, Beaufort 8+)", False),
]
SAFETY_LABELS.update({r[0]: r[1] for r in SAFETY_RULES})
SAFETY_LABELS.update({"station": "Measured unhealthy air", "hot": "Pollution hot spot"})
LEVEL_ORDER = {"safe": 0, "caution": 1, "avoid": 2}
STATION_KM = 3.0          # a monitoring station counts for a stretch if it is this close


def attach_stations(segs: list, stations: list | None) -> list:
    """Link each stretch to the nearest official monitoring station within STATION_KM (measured now)."""
    if not stations:
        return segs
    for sg in segs:
        best = min(stations, key=lambda st: haversine_km(sg["mid"][0], sg["mid"][1], st["lat"], st["lon"]))
        d = haversine_km(sg["mid"][0], sg["mid"][1], best["lat"], best["lon"])
        if d <= STATION_KM:
            sg["station"] = {**best, "km": round(d, 1)}
    return segs


def segment_safety(c: dict, mode: str, pm_median: float | None = None) -> tuple[str, list, list]:
    """('safe'|'caution'|'avoid', [(key, level, text, value)], [factors without data])."""
    found, missing = [], []
    for key, label, field, unit, cau, avo, cau_t, avo_t, outdoor_only in SAFETY_RULES:
        if outdoor_only and mode == "car":
            continue                       # inside a vehicle depends on AC — not assessed
        v = c.get(field)
        if v is None:
            if key in ("air", "heat", "rain"):
                missing.append(label)
            continue
        if avo(v):
            found.append((key, "avoid", avo_t, v, unit))
        elif cau(v):
            found.append((key, "caution", cau_t, v, unit))
    st = c.get("station")
    if st:     # measured data from an official station (US EPA AQI scale)
        where = f"measured at {st['name'] or 'a monitoring station'} ({st['km']} km away)"
        if st["aqi"] > 200:
            found.append(("station", "avoid", f"Very unhealthy air {where} — US EPA AQI above 200", st["aqi"], " AQI (US)"))
        elif st["aqi"] > 150:
            found.append(("station", "caution", f"Unhealthy air {where} — US EPA AQI above 150", st["aqi"], " AQI (US)"))
    pm = c.get("pm25")
    if pm_median and pm is not None and pm >= max(35, 1.5 * pm_median) and not any(f[0] in ("pm", "air") for f in found):
        found.append(("hot", "caution", f"Pollution hot spot — PM2.5 at least 1.5 × this route's typical "
                      f"{round(pm_median)} µg/m³", pm, " µg/m³"))
    level = max((f[1] for f in found), key=LEVEL_ORDER.get, default="safe")
    return level, found, missing


def route_sections(segs: list, total_km: float, mode: str) -> list:
    """Consecutive stretches with the same rating and the same reasons."""
    pms = sorted(sg["pm25"] for sg in segs if sg.get("pm25") is not None)
    med = pms[len(pms) // 2] if pms else None
    out = []
    for i, sg in enumerate(segs):
        lvl, found, missing = segment_safety(sg, mode, med)
        keys = tuple(sorted((f[0], f[1]) for f in found))
        end = segs[i + 1]["km"] if i + 1 < len(segs) else total_km
        last = out[-1] if out else None
        if last and last["level"] == lvl and last["_keys"] == keys:
            last["to_km"], last["i1"] = round(end, 2), i
            for f in found:                                    # keep the worst value per reason
                if f[3] > last["_peak"][f[0]][3]:
                    last["_peak"][f[0]] = f
            last["_vals"].append(sg)
            last["_missing"] |= set(missing)
        else:
            out.append({"level": lvl, "from_km": sg["km"], "to_km": round(end, 2), "time": sg["time"],
                        "i0": i, "i1": i, "_keys": keys, "_peak": {f[0]: f for f in found},
                        "_vals": [sg], "_missing": set(missing)})
    for sec in out:
        v = sec.pop("_vals")
        rng = lambda k: [min(x[k] for x in v if x.get(k) is not None), max(x[k] for x in v if x.get(k) is not None)] \
            if any(x.get(k) is not None for x in v) else None
        sec["reasons"] = [{"key": f[0], "level": f[1], "text": f[2], "value": f"{round(f[3], 1)}{f[4]}"}
                          for f in sorted(sec.pop("_peak").values(), key=lambda f: -LEVEL_ORDER[f[1]])]
        sec["missing"] = sorted(sec.pop("_missing"))
        sec.pop("_keys")
        sec["km"] = round(sec["to_km"] - sec["from_km"], 2)
        sec["values"] = {"aqi": rng("aqi"), "pm25": rng("pm25"), "feels": rng("apparent_temperature"),
                         "rain_prob": rng("rain_prob"), "uv": rng("uv_index"), "wind": rng("wind_speed")}
    return out


def _rng_txt(a, unit=""):
    if not a:
        return None
    a = [round(x) if abs(x) >= 10 else round(x, 1) for x in a]
    return f"{a[0]}{unit}" if a[0] == a[1] else f"{a[0]}–{a[1]}{unit}"


def assess_route(r: dict, mode: str) -> dict:
    """Overall verdict for one route, with the reasons behind it (all from the live values)."""
    secs, total = r["sections"], r["distance_km"] or 1
    km = {lv: round(sum(x["km"] for x in secs if x["level"] == lv), 2) for lv in LEVEL_ORDER}
    level = "avoid" if km["avoid"] > 0 else "caution" if km["caution"] > 0 else "safe"
    reasons = []
    worst = {}
    for x in secs:
        for rs in x["reasons"]:
            k = rs["key"]
            worst.setdefault(k, {"level": rs["level"], "text": rs["text"], "km": 0, "from": x["from_km"],
                                 "time": x["time"], "value": rs["value"]})
            w = worst[k]
            w["km"] += x["km"]
            if LEVEL_ORDER[rs["level"]] > LEVEL_ORDER[w["level"]]:
                w.update(level=rs["level"], text=rs["text"], value=rs["value"])
    for k, w in sorted(worst.items(), key=lambda kv: (-LEVEL_ORDER[kv[1]["level"]], -kv[1]["km"])):
        reasons.append({"level": w["level"],
                        "text": f"{w['text']}: {round(w['km'], 1)} km ({round(w['km'] / total * 100)} % of the route), "
                                f"from {w['from']} km around {w['time']} · peak {w['value']}"})
    wx = r["weather"]
    good = []
    if "air" not in worst and "pm" not in worst and wx["aqi"]:
        good.append(f"Air quality within limits all the way (AQI {_rng_txt(wx['aqi'])}, PM2.5 {_rng_txt(wx['pm25'], ' µg/m³')})")
    if mode != "car" and "heat" not in worst and wx["feels"]:
        good.append(f"No heat stress (feels like {_rng_txt(wx['feels'], ' °C')})")
    if mode != "car" and "uv" not in worst and wx["uv_max"] is not None:
        good.append(f"UV not above 'high' (max {wx['uv_max']})")
    if not ({"rain", "rainp", "storm"} & worst.keys()) and wx["rain_prob_max"] is not None:
        good.append(f"No rain or storm risk (rain chance up to {wx['rain_prob_max']} %)")
    if "wind" not in worst and wx["wind_max"] is not None:
        good.append(f"Wind is not a concern (up to {round(wx['wind_max'])} km/h)")
    reasons += [{"level": "safe", "text": t} for t in good]
    st_seen = {}
    for sg in r.get("segments", []):
        if sg.get("station"):
            st_seen[sg["station"]["name"]] = sg["station"]
    for st in st_seen.values():
        if 100 < st["aqi"] <= 150:
            reasons.append({"level": "info", "text": f"Monitoring station {st['name']} measures AQI {st['aqi']} "
                            f"(US EPA '{st['category']}') — sensitive people should take care; the forecast model "
                            "may be underestimating pollution there."})
    if st_seen and all(st["aqi"] <= 100 for st in st_seen.values()):
        reasons.append({"level": "safe", "text": f"{len(st_seen)} monitoring station(s) along the route confirm acceptable "
                        f"air (measured AQI {min(s['aqi'] for s in st_seen.values())}–{max(s['aqi'] for s in st_seen.values())}, US EPA)."})
    missing = sorted({m for x in secs for m in x["missing"]})
    if missing:
        reasons.append({"level": "unknown", "text": f"No live data for: {', '.join(missing)} on part of the route — "
                                                   "not assessed (not counted as safe)."})
    if mode == "car":
        reasons.append({"level": "info", "text": "In a vehicle, heat and UV inside depend on AC and windows, so they "
                                                 "aren't assessed. Outdoor air, rain, storms and wind are."})
    headline = {"safe": "Safe to travel", "caution": "Travel with caution", "avoid": "Avoid if possible"}[level]
    if missing and level == "safe":
        headline = "Safe, based on the data available"
    return {"level": level, "headline": headline, "km": km,
            "share": {lv: round(km[lv] / total * 100) for lv in km}, "reasons": reasons}


def recommend(routes: list) -> dict | None:
    """Pick the safer route from the analysis; explain the choice with the numbers behind it."""
    if not routes:
        return None
    def pm_avg(r):
        v = [(s["pm25"], (s2 - s["km"])) for s, s2 in zip(r["segments"],
             [x["km"] for x in r["segments"][1:]] + [r["distance_km"]]) if s.get("pm25") is not None]
        tot = sum(w for _, w in v)
        return sum(p * w for p, w in v) / tot if tot else None
    for r in routes:
        r["pm25_avg"] = None if pm_avg(r) is None else round(pm_avg(r), 1)
    fastest = min(routes, key=lambda r: r["duration_min"])
    if len(routes) == 1:
        return {"route": routes[0]["id"], "text": f"Only one route was found. {routes[0]['safety']['headline']}."}
    # Narrow down step by step; a difference only counts if it is meaningful
    # (≥ 0.5 km and ≥ 10 % of the route for distances, ≥ 2 µg/m³ for PM2.5 — about the model's precision).
    pool, why = list(routes), []
    for lv, label in (("avoid", "to avoid"), ("caution", "needing caution")):
        lo = min(r["safety"]["km"][lv] for r in pool)
        keep = [r for r in pool if r["safety"]["km"][lv] - lo < max(0.5, 0.1 * r["distance_km"])]
        for o in pool:
            if o not in keep:
                why.append(f"{lo} km {label} vs {o['safety']['km'][lv]} km on Route {o['id'] + 1}")
        pool = keep
    with_pm = [r for r in pool if r["pm25_avg"] is not None]
    if len(with_pm) == len(pool) and len(pool) > 1:
        lo = min(r["pm25_avg"] for r in pool)
        keep = [r for r in pool if r["pm25_avg"] - lo < 2]
        for o in pool:
            if o not in keep:
                why.append(f"cleaner air: average PM2.5 {lo} vs {o['pm25_avg']} µg/m³ on Route {o['id'] + 1}")
        pool = keep
    best = min(pool, key=lambda r: r["duration_min"])
    if not why:
        return {"route": best["id"], "text": "Conditions are about the same on all routes "
                f"({best['safety']['headline'].lower()}), so take the fastest — Route {best['id'] + 1}."}
    extra = best["duration_min"] - fastest["duration_min"]
    cost = f" It takes {extra} min longer than Route {fastest['id'] + 1}." if extra > 0 else ""
    return {"route": best["id"], "text": f"Route {best['id'] + 1} is the safer choice: " + "; ".join(why) + "." + cost}


def _checkpoints(segs: list, n: int = 8) -> list:
    """A few evenly spaced weather stops along the route, for map labels."""
    if not segs:
        return []
    idx = sorted({round(i * (len(segs) - 1) / max(1, n - 1)) for i in range(n)})
    return [{"lat": segs[i]["mid"][0], "lon": segs[i]["mid"][1], "km": segs[i]["km"], "time": segs[i]["time"],
             **{k: segs[i][k] for k in ("icon", "condition", "temperature", "apparent_temperature", "rain_prob",
                                         "pm25", "aqi", "uv_index", "wind_speed", "wind_direction")}}
            for i in idx]


def _entry(kind: str, sh: dict, name: str, at) -> dict:
    k = osm.KINDS[kind]
    return {"kind": kind, "icon": k["icon"], "label": k["label"], "name": name,
            "why": k["why"], "good": k["good"], "km": sh["km"], "time": sh["time"],
            "lat": round(at[0], 5), "lon": round(at[1], 5), "score_here": sh["score"],
            "radius_m": k["r"], "length_km": None}


def merge_along(seg_hits: list[dict], min_road_km: float = 0.2, gap_km: float = 0.3) -> list[dict]:
    """Turn raw per-segment feature hits into a clean, ordered 'along this route' list:
    consecutive main-road segments become one stretch; nearby features of the same kind
    (e.g. several park polygons) become one entry."""
    out = []
    # main-road stretches
    cur, gap = None, 0.0
    for sh in seg_hits:
        roads = [f for f in sh["hits"] if f["kind"] == "major_road"]
        if roads:
            if cur is None:
                cur = {**_entry("major_road", sh, "", sh["mid"]), "length_km": 0.0, "_names": {}}
            cur["length_km"] += sh["seg_km"] + gap      # short breaks belong to the stretch
            gap = 0.0
            cur["score_here"] = max(cur["score_here"], sh["score"])
            for f in roads:
                if f["name"]:
                    cur["_names"][f["name"]] = cur["_names"].get(f["name"], 0) + 1
        elif cur is not None:
            gap += sh["seg_km"]
            if gap > 0.6:
                out.append(cur)
                cur, gap = None, 0.0
    if cur is not None:
        out.append(cur)
    out = [r for r in out if r["length_km"] >= min_road_km]
    for r in out:
        names = sorted(r.pop("_names").items(), key=lambda kv: -kv[1])
        r["name"] = ", ".join(n for n, _ in names[:2])
        r["length_km"] = round(r["length_km"], 2)

    # point / area features, grouped per kind when close together
    last: dict = {}
    seen = set()
    for sh in seg_hits:
        for f in sh["hits"]:
            if f["kind"] == "major_road" or f["id"] in seen:
                continue
            seen.add(f["id"])
            g = last.get(f["kind"])
            if g and sh["km"] - g["_km_end"] <= gap_km:
                g["_km_end"] = sh["km"]
                if not g["name"] and f["name"]:
                    g["name"] = f["name"]
                continue
            g = {**_entry(f["kind"], sh, f["name"], (f["lat"], f["lon"])), "_km_end": sh["km"]}
            last[f["kind"]] = g
            out.append(g)
    for g in out:
        g.pop("_km_end", None)
        g["km"] = round(g["km"], 2)
    return sorted(out, key=lambda a: a["km"])


# ─── PLACE SEARCH ────────────────────────────────────────────────────────
# How far each travel mode can plan. Searching works worldwide; only routing is limited.
MAX_KM = {"foot": 100, "bike": 300, "car": 3000}
NEAR_KM = 150            # places this close are listed first in search
STREET_DETAIL_KM = 200   # longer routes skip street-level places (too big for one map query)


MAX_SNAP_M = 10_000       # an end moved further than this to reach a road = no real route


class NoRoute(ValueError):
    """No road connects the two points (e.g. across the sea)."""


def place_search(q: str, near: tuple | None = None, limit: int = 8) -> list[dict]:
    """Search places anywhere in the world. With `near`, places within NEAR_KM come first
    (nearest first, so "Salem" finds Salem, Tamil Nadu before Salem, Oregon), then the best
    matches worldwide. Every result carries its distance from `near`."""
    def fetch(extra, n):
        params = {"format": "json", "limit": n, "q": q, "accept-language": "en", **extra}
        key = ("place", q.lower(), n, tuple(sorted(extra.items())))
        return _cached(key, lambda: _get_json("https://nominatim.openstreetmap.org/search", params))

    def item(d, km=None):
        r = {"name": d.get("display_name", ""), "lat": float(d["lat"]), "lon": float(d["lon"])}
        if km is not None:
            r["km"] = round(km, 1)
        return r

    world = fetch({}, 10)
    if not near:
        return [item(d) for d in world][:limit]

    lat, lon = near
    dlat = NEAR_KM / 111.0
    dlon = NEAR_KM / (111.0 * max(math.cos(math.radians(lat)), 0.1))
    box = f"{lon-dlon:.4f},{lat+dlat:.4f},{lon+dlon:.4f},{lat-dlat:.4f}"
    try:
        local = fetch({"viewbox": box, "bounded": 1}, 10)
    except Exception:
        local = []
    # Nominatim's "importance" (0–1) says how well-known a place is. A nearby place goes first only
    # if it is about as good a match as the best worldwide one: "Salem" → Salem, Tamil Nadu first,
    # but "London" → London, UK first, not a shop called "London Curry House" down the road.
    imp = lambda d: float(d.get("importance") or 0)
    best = max([imp(d) for d in world] or [0])
    seen, strong, worldwide, weak = set(), [], [], []
    for d in list(local) + list(world):
        plat, plon = float(d["lat"]), float(d["lon"])
        key = (round(plat, 3), round(plon, 3))
        if key in seen:
            continue
        seen.add(key)
        km = haversine_km(lat, lon, plat, plon)
        r = item(d, km)
        if km <= NEAR_KM:
            (strong if imp(d) >= 0.6 * best else weak).append((r, imp(d)))
        else:
            worldwide.append((r, imp(d)))
    strong.sort(key=lambda x: x[0]["km"])                 # good nearby matches: nearest first
    worldwide.sort(key=lambda x: -x[1])                   # then the best-known places worldwide
    weak.sort(key=lambda x: x[0]["km"])                   # then other nearby matches
    return [r for r, _ in strong + worldwide + weak][:limit]


def place_name(lat: float, lon: float) -> str | None:
    """Short area name for a point ("Hasthampatti, Salem"), from OpenStreetMap Nominatim. None if unknown."""
    params = {"format": "json", "lat": round(lat, 3), "lon": round(lon, 3), "zoom": 14,
              "addressdetails": 1, "accept-language": "en"}
    key = ("rev", params["lat"], params["lon"])
    d = _cached(key, lambda: _get_json("https://nominatim.openstreetmap.org/reverse", params)) or {}
    a = d.get("address") or {}
    local = next((a[k] for k in ("suburb", "neighbourhood", "village", "town", "hamlet") if a.get(k)), None)
    city = next((a[k] for k in ("city", "town", "county", "state_district") if a.get(k)), None)
    parts = [p for p in (local, city) if p]
    parts = list(dict.fromkeys(parts))
    return ", ".join(parts) or (d.get("display_name") or "").split(",")[0] or None
