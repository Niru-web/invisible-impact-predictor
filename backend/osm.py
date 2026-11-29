"""
Street-level impact features from OpenStreetMap (Overpass API).

Weather/air data is only ~2–11 km resolution, so on its own every street looks the
same. OpenStreetMap tells us WHERE along a route the local stressors and reliefs are:

    🚦 traffic signals   🛣️ main roads   🛒 markets   🚌 bus stands   🚉 stations
    🏭 industrial areas  🌳 parks / woods  💧 lakes

Each feature nudges the conditions of the route segments near it (e.g. +8 dB and
+15 % PM near a signal, half the UV and −2.5 °C in a park). These are estimates
based on typical effects, shown to the user as such.

Overpass is slow (often 30–60 s), so features are fetched per 0.1° tile (~11 km)
in a background thread, cached on disk for 7 days, and reused.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.parse
import urllib.request

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
# Public mirrors, tried in order when the main server is busy (502/429/504) or slow.
OVERPASS_MIRRORS = [OVERPASS_URL,
                    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
                    "https://overpass.kumi.systems/api/interpreter"]
ATTEMPT_SECONDS = 75          # hard limit per server attempt
RETRY_AFTER_ERROR = 120       # seconds before a failed area/route may be tried again
_error_at: dict = {}
TILE = 0.1
CACHE_DIR = os.path.join(os.path.dirname(os.environ.get(
    "IIP_DB_PATH", os.path.join(os.path.dirname(__file__), "data", "iip.db"))), "osm_cache")
CACHE_DAYS = 7

# kind → icon, label, effect radius (m), effect on conditions, explanation, good/bad
# Places near the route. They are shown as context ("what is along the way") and never change the
# measured numbers: no free, live data says how much a junction or a park changes PM2.5 or heat.
KINDS = {
    "signal":     {"icon": "🚦", "label": "Traffic signal", "r": 100, "good": False,
                   "why": "Vehicles queue and idle here — a common local source of exhaust"},
    "major_road": {"icon": "🛣️", "label": "Main road", "r": 35, "good": False,
                   "why": "Heavy traffic — a common local source of exhaust and noise"},
    "market":     {"icon": "🛒", "label": "Market", "r": 200, "good": False,
                   "why": "Often crowded at busy hours"},
    "bus":        {"icon": "🚌", "label": "Bus stand", "r": 200, "good": False,
                   "why": "Diesel buses idle here; often crowded"},
    "station":    {"icon": "🚉", "label": "Railway station", "r": 250, "good": False,
                   "why": "Often crowded around train times"},
    "industrial": {"icon": "🏭", "label": "Industrial area", "r": 350, "good": False,
                   "why": "Industrial land use — a possible source of air pollution"},
    "park":       {"icon": "🌳", "label": "Park / trees", "r": 150, "good": True,
                   "why": "Shade and greenery — a place to rest out of the sun"},
    "water":      {"icon": "💧", "label": "Lake / water", "r": 200, "good": True,
                   "why": "Open water nearby"},
}

# Hazards and relief spots reported by people on the ground (Community Pulse). Shown on the map
# and listed along routes as reports — they never alter the measured data.
REPORT_KINDS = {
    "r_burning": {"icon": "🔥", "label": "Garbage burning (reported)", "r": 250, "good": False, "ttl_h": 3,
                  "why": "Smoke from burning waste — cover nose and mouth"},
    "r_dust":    {"icon": "🚧", "label": "Construction dust (reported)", "r": 200, "good": False, "ttl_h": 24,
                  "why": "Dust and machinery"},
    "r_smell":   {"icon": "🤢", "label": "Sewage / bad smell (reported)", "r": 120, "good": False, "ttl_h": 8,
                  "why": "Open drain or garbage"},
    "r_flood":   {"icon": "🌊", "label": "Waterlogging (reported)", "r": 100, "good": False, "ttl_h": 12,
                  "why": "Standing water on the way"},
    "r_shade":   {"icon": "⛱️", "label": "Good shade (reported)", "r": 80, "good": True, "ttl_h": 24 * 30,
                  "why": "People say there's good shade here"},
    "r_water":   {"icon": "🚰", "label": "Drinking water (reported)", "r": 60, "good": True, "ttl_h": 24 * 30,
                  "why": "Refill your water bottle here"},
}
KINDS.update({k: {kk: vv for kk, vv in v.items() if kk != "ttl_h"} for k, v in REPORT_KINDS.items()})

_status: dict = {}      # tile → "loading" | "ready" | "error"
_mem: dict = {}         # tile → features
_lock = threading.Lock()


# ─── GEOMETRY (local flat-earth approximation, fine at city scale) ───────
def _xy(lat, lon, lat0):
    return (lon * 111320 * math.cos(math.radians(lat0)), lat * 110540)


def dist_point_seg_m(p, a, b) -> float:
    lat0 = p[0]
    px, py = _xy(p[0], p[1], lat0)
    ax, ay = _xy(a[0], a[1], lat0)
    bx, by = _xy(b[0], b[1], lat0)
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0 if L2 == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def dist_point_line_m(p, line) -> float:
    if len(line) == 1:
        return dist_point_seg_m(p, line[0], line[0])
    return min(dist_point_seg_m(p, a, b) for a, b in zip(line, line[1:]))


# ─── FETCH + CACHE ───────────────────────────────────────────────────────
def tile_of(lat, lon) -> tuple:
    return (round(math.floor(lat / TILE) * TILE, 1), round(math.floor(lon / TILE) * TILE, 1))


def _cache_path(tile):
    return os.path.join(CACHE_DIR, f"{tile[0]:.1f}_{tile[1]:.1f}.json")


def _query(tile) -> str:
    s, w = tile[0] - 0.005, tile[1] - 0.005
    n, e = tile[0] + TILE + 0.005, tile[1] + TILE + 0.005
    bb = f"({s:.3f},{w:.3f},{n:.3f},{e:.3f})"
    return (f'[out:json][timeout:90];('
            f'node["highway"="traffic_signals"]{bb};'
            f'nwr["amenity"~"^(marketplace|bus_station)$"]{bb};'
            f'nwr["shop"="mall"]{bb};'
            f'nwr["railway"="station"]{bb};'
            f'nwr["landuse"="industrial"]{bb};'
            f'nwr["leisure"~"^(park|garden)$"]{bb};'
            f'nwr["landuse"="forest"]{bb};nwr["natural"="wood"]{bb};'
            f'nwr["natural"="water"]{bb};'
            f');out center tags;'
            f'way["highway"~"^(motorway|trunk|primary)$"]{bb};out geom tags;')


def _classify(tags: dict) -> str | None:
    if tags.get("highway") == "traffic_signals":
        return "signal"
    if tags.get("highway") in ("motorway", "trunk", "primary"):
        return "major_road"
    if tags.get("amenity") == "marketplace" or tags.get("shop") == "mall":
        return "market"
    if tags.get("amenity") == "bus_station":
        return "bus"
    if tags.get("railway") == "station":
        return "station"
    if tags.get("landuse") == "industrial":
        return "industrial"
    if tags.get("leisure") in ("park", "garden") or tags.get("landuse") == "forest" \
            or tags.get("natural") == "wood":
        return "park"
    if tags.get("natural") == "water":
        return "water"
    return None


def parse(data: dict) -> list[dict]:
    feats, seen = [], set()
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        kind = _classify(tags)
        if not kind or (el["type"], el["id"]) in seen:
            continue
        seen.add((el["type"], el["id"]))
        name = tags.get("name:en") or tags.get("name") or tags.get("ref") or ""
        if kind == "major_road":
            geom = [[round(g["lat"], 6), round(g["lon"], 6)] for g in el.get("geometry", [])]
            if len(geom) >= 2:
                feats.append({"id": f"w{el['id']}", "kind": kind, "name": name, "line": geom})
            continue
        if "lat" in el:
            lat, lon = el["lat"], el["lon"]
        elif "center" in el:
            lat, lon = el["center"]["lat"], el["center"]["lon"]
        else:
            continue
        feats.append({"id": f"{el['type'][0]}{el['id']}", "kind": kind, "name": name,
                      "lat": round(lat, 6), "lon": round(lon, 6)})
    return feats


def overpass(query: str) -> dict:
    """POST a query to Overpass, trying mirrors. Each attempt has a hard time limit
    (urllib's timeout alone only limits each socket read, so a slow trickle never ends)."""
    body = urllib.parse.urlencode({"data": query}).encode()
    last = None
    for url in OVERPASS_MIRRORS:
        box: dict = {}

        def attempt():
            try:
                req = urllib.request.Request(url, data=body,
                                             headers={"User-Agent": "invisible-impact-predictor/2.0"})
                with urllib.request.urlopen(req, timeout=ATTEMPT_SECONDS) as r:
                    box["data"] = json.loads(r.read().decode("utf-8"))
            except Exception as exc:       # noqa: BLE001 — try the next mirror
                box["err"] = exc
        th = threading.Thread(target=attempt, daemon=True)
        th.start()
        th.join(ATTEMPT_SECONDS + 5)
        if "data" in box and not box["data"].get("remark", "").startswith("runtime error"):
            return box["data"]
        last = box.get("err") or TimeoutError(f"{url} too slow")
    raise last or RuntimeError("Overpass unavailable")


def _download(tile) -> None:
    try:
        feats = parse(overpass(_query(tile)))
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(_cache_path(tile), "w", encoding="utf-8") as f:
            json.dump({"fetched": time.time(), "features": feats}, f)
        with _lock:
            _mem[tile], _status[tile] = feats, "ready"
    except Exception:
        with _lock:
            _status[tile] = "error"
            _error_at[tile] = time.time()


def _load_disk(tile):
    try:
        with open(_cache_path(tile), encoding="utf-8") as f:
            d = json.load(f)
        if time.time() - d["fetched"] < CACHE_DAYS * 86400:
            return d["features"]
    except (OSError, ValueError, KeyError):
        pass
    return None


def ensure_tile(tile) -> str:
    """Return tile status; start a background download if needed."""
    with _lock:
        st = _status.get(tile)
        if st in ("ready", "loading"):
            return st
        if st == "error" and time.time() - _error_at.get(tile, 0) < RETRY_AFTER_ERROR:
            return "error"
    feats = _load_disk(tile)
    with _lock:
        if feats is not None:
            _mem[tile], _status[tile] = feats, "ready"
            return "ready"
        _status[tile] = "loading"
    threading.Thread(target=_download, args=(tile,), daemon=True).start()
    return "loading"


_preloading: set = set()


def preload_area(lat: float, lon: float) -> str:
    """Download street features for the 3×3 tiles (~30 km) around a point, one tile at a time,
    so the first route planned there is instant. Returns 'ready' or 'loading'."""
    c = tile_of(lat, lon)
    tiles = [(round(c[0] + dy * TILE, 1), round(c[1] + dx * TILE, 1))
             for dy in (0, -1, 1) for dx in (0, -1, 1)]
    todo = [t for t in tiles if _status.get(t) != "ready" and _load_disk(t) is None]
    for t in tiles:
        if t not in todo:
            ensure_tile(t)                                    # loads from disk into memory
    if not todo:
        return "ready"
    if c in _preloading:
        return "loading"
    _preloading.add(c)

    def run():
        try:
            for t in todo:
                with _lock:
                    if _status.get(t) in ("ready", "loading"):
                        continue
                    _status[t] = "loading"
                _download(t)
                time.sleep(2)                                 # be polite to the Overpass server
        finally:
            _preloading.discard(c)
    threading.Thread(target=run, daemon=True).start()
    return "loading"


def features_near(lat: float, lon: float) -> tuple[list[dict], str]:
    """Places in the 3×3 tiles (~30 km) around a point, for the map's Places layer.
    Status: 'ready', 'loading' (some tiles still downloading) or 'error'."""
    c = tile_of(lat, lon)
    tiles = [(round(c[0] + dy * TILE, 1), round(c[1] + dx * TILE, 1)) for dy in (-1, 0, 1) for dx in (-1, 0, 1)]
    status = preload_area(lat, lon)
    with _lock:
        feats = [f for t in tiles for f in _mem.get(t, [])]
        states = [_status.get(t) for t in tiles]
    if status == "loading" and "loading" not in states and c not in _preloading:
        status = "error" if "error" in states else status
    return feats, status


def features_for_bbox(s, w, n, e) -> tuple[list[dict], str]:
    """All cached features in the tiles covering the bbox + overall status."""
    tiles = {tile_of(la, lo)
             for la in _frange(s, n) for lo in _frange(w, e)}
    if len(tiles) > 6:
        return [], "too_large"
    statuses = [ensure_tile(t) for t in tiles]
    with _lock:
        feats = [f for t in tiles for f in _mem.get(t, [])]
    overall = ("ready" if all(s == "ready" for s in statuses)
               else "loading" if "loading" in statuses else "error")
    return feats, overall


def _frange(a, b):
    v = math.floor(a / TILE) * TILE
    while v <= b + 1e-9:
        yield v + TILE / 2
        v += TILE


# ─── PLACES TOUCHING A ROUTE SEGMENT ─────────────────────────────────────
def segment_effects(seg_coords: list, feats: list) -> list[dict]:
    """Features that affect this segment (points within radius; main road along ≥50 %)."""
    hits = []
    lats = [p[0] for p in seg_coords]
    lons = [p[1] for p in seg_coords]
    pad = 0.004
    s, n, w, e = min(lats) - pad, max(lats) + pad, min(lons) - pad, max(lons) + pad
    for f in feats:
        k = KINDS[f["kind"]]
        if f["kind"] == "major_road":
            # road pieces (consecutive vertex pairs) whose bounding box touches this segment
            pieces = [(a, b) for a, b in zip(f["line"], f["line"][1:])
                      if min(a[0], b[0]) <= n and max(a[0], b[0]) >= s
                      and min(a[1], b[1]) <= e and max(a[1], b[1]) >= w]
            if not pieces:
                continue
            close = sum(1 for p in seg_coords
                        if min(dist_point_seg_m(p, a, b) for a, b in pieces) <= k["r"])
            if close >= max(1, len(seg_coords) / 2):
                hits.append(f)
        elif s <= f["lat"] <= n and w <= f["lon"] <= e:
            if dist_point_line_m((f["lat"], f["lon"]), seg_coords) <= k["r"]:
                hits.append(f)
    return hits


# ─── ROUTE CORRIDOR (works for routes of any length) ─────────────────────
_corr_status: dict = {}
_corr_mem: dict = {}


def _thin(coords: list, max_pts: int = 120, min_gap_m: float = 500) -> list:
    """Keep a point every ~min_gap_m (max max_pts). Overpass 'around' follows the
    straight lines between points, so the corridor is still covered."""
    out = [coords[0]]
    for p in coords[1:-1]:
        if dist_point_seg_m(p, out[-1], out[-1]) >= min_gap_m:
            out.append(p)
    out.append(coords[-1])
    if len(out) > max_pts:
        step = len(out) / max_pts
        out = [out[int(i * step)] for i in range(max_pts)] + [coords[-1]]
    return out


def corridor_query(lines: list[list]) -> str:
    parts = []
    for line in lines:
        poly = ",".join(f"{p[0]:.5f},{p[1]:.5f}" for p in _thin(line))
        a = lambda r: f"(around:{r},{poly})"
        parts.append(
            f'node["highway"="traffic_signals"]{a(100)};'
            f'nwr["amenity"~"^(marketplace|bus_station)$"]{a(250)};'
            f'nwr["shop"="mall"]{a(250)};nwr["railway"="station"]{a(250)};'
            f'nwr["landuse"="industrial"]{a(400)};'
            f'nwr["leisure"~"^(park|garden)$"]{a(200)};'
            f'nwr["landuse"="forest"]{a(200)};nwr["natural"="wood"]{a(200)};'
            f'nwr["natural"="water"]{a(200)};')
    roads = "".join(
        f'way["highway"~"^(motorway|trunk|primary)$"](around:40,'
        f'{",".join(f"{p[0]:.5f},{p[1]:.5f}" for p in _thin(line))});' for line in lines)
    return f'[out:json][timeout:150];({"".join(parts)});out center tags;({roads});out geom tags;'


def _corr_key(lines) -> str:
    sig = "|".join(f"{l[0][0]:.4f},{l[0][1]:.4f},{l[-1][0]:.4f},{l[-1][1]:.4f},{len(l)}" for l in lines)
    import hashlib
    return hashlib.sha1(sig.encode()).hexdigest()[:16]


def _corr_download(key, lines):
    try:
        feats = parse(overpass(corridor_query(lines)))
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(os.path.join(CACHE_DIR, f"route_{key}.json"), "w", encoding="utf-8") as f:
            json.dump({"fetched": time.time(), "features": feats}, f)
        with _lock:
            _corr_mem[key], _corr_status[key] = feats, "ready"
    except Exception:
        with _lock:
            _corr_status[key] = "error"
            _error_at[key] = time.time()


def features_for_route(lines: list[list]) -> tuple[list[dict], str]:
    """Street features near the given route polylines.
    Fast path: if every 0.1° tile under the routes is already cached, use those.
    Otherwise query just a corridor around the routes (in the background)."""
    pts = [p for l in lines for p in l]
    tiles = {tile_of(p[0], p[1]) for p in pts}
    if len(tiles) <= 6:
        cached = all(_status.get(t) == "ready" or _load_disk(t) is not None for t in tiles)
        if cached:
            return features_for_bbox(min(p[0] for p in pts), min(p[1] for p in pts),
                                     max(p[0] for p in pts), max(p[1] for p in pts))
    key = _corr_key(lines)
    with _lock:
        st = _corr_status.get(key)
        if st == "ready":
            return _corr_mem[key], "ready"
        if st == "loading":
            return [], "loading"
        if st == "error" and time.time() - _error_at.get(key, 0) < RETRY_AFTER_ERROR:
            return [], "error"
    try:
        with open(os.path.join(CACHE_DIR, f"route_{key}.json"), encoding="utf-8") as f:
            d = json.load(f)
        if time.time() - d["fetched"] < CACHE_DAYS * 86400:
            with _lock:
                _corr_mem[key], _corr_status[key] = d["features"], "ready"
            return d["features"], "ready"
    except (OSError, ValueError, KeyError):
        pass
    with _lock:
        _corr_status[key] = "loading"
    threading.Thread(target=_corr_download, args=(key, lines), daemon=True).start()
    return [], "loading"
