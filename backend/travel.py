"""
Train and flight options between two places: real data only.

Train
  * Timetables: Transitous (transitous.org), a free, community-run journey planner built on open
    timetable data (GTFS), including Indian Railways. These are scheduled times (no live delays).
    Where no open timetable covers a trip, no train times are shown and the app says so.
  * Stations: real railway stations near each end, from OpenStreetMap (with official station codes).

Flight
  * Airports: OurAirports (public domain), only airports with scheduled passenger service.
  * Flights: AviationStack, only if a free key is set (IIP_AVIATIONSTACK_KEY or
    backend/aviationstack_key.txt). Without a key the app shows no flights and says why.

Conditions at the departure and arrival point use the same live Open-Meteo / CAMS forecast and the
same official limits as the road analysis, for the hour you'd be there.
"""
from __future__ import annotations

import csv
import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import geo
import osm
from env_data import _get_json

HERE = os.path.dirname(os.path.abspath(__file__))
TRANSITOUS_URL = "https://api.transitous.org/api/v1/plan"
AVIATIONSTACK_URL = "http://api.aviationstack.com/v1/flights"   # the free plan is HTTP only
AIRPORTS_CSV = os.path.join(HERE, "airports.csv")
AVIATION_KEY_FILE = os.path.join(HERE, "aviationstack_key.txt")
STATION_RADIUS_KM = 25
AIRPORT_RADIUS_KM = 300
STATION_WAIT_S = 40                  # how long one request waits for OpenStreetMap before "loading"
STATION_CACHE_DAYS = 30

_lock = threading.Lock()
_mem: dict = {}


def read_secret(env: str, path: str) -> str:
    """A key from the environment, or the first non-comment line of a local file."""
    v = os.environ.get(env, "").strip()
    if v:
        return v
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except OSError:
        pass
    return ""


def _cached(key, ttl, fn):
    with _lock:
        hit = _mem.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _mem[key] = (time.time(), val)
    return val


# ─── SHARED HELPERS ──────────────────────────────────────────────────────
def decode_polyline(s: str, precision: int = 7) -> list:
    """Google encoded polyline → [[lat, lon], ...]."""
    out, i, lat, lon, f = [], 0, 0, 0, 10 ** precision
    while i < len(s):
        vals = []
        for _ in range(2):
            shift = result = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            vals.append(~(result >> 1) if result & 1 else result >> 1)
        lat += vals[0]
        lon += vals[1]
        out.append([round(lat / f, 5), round(lon / f, 5)])
    return out


def thin(coords: list, max_pts: int = 300) -> list:
    if len(coords) <= max_pts:
        return coords
    step = len(coords) / (max_pts - 1)
    return [coords[int(k * step)] for k in range(max_pts - 1)] + [coords[-1]]


def great_circle(a: tuple, b: tuple, n: int = 64) -> list:
    """Points on the shortest path over the Earth's surface (the path planes roughly follow)."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    d = 2 * math.asin(math.sqrt(math.sin((la2 - la1) / 2) ** 2
                                + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))
    if d == 0:
        return [list(a), list(b)]
    pts = []
    for k in range(n + 1):
        f = k / n
        A, B = math.sin((1 - f) * d) / math.sin(d), math.sin(f * d) / math.sin(d)
        x = A * math.cos(la1) * math.cos(lo1) + B * math.cos(la2) * math.cos(lo2)
        y = A * math.cos(la1) * math.sin(lo1) + B * math.cos(la2) * math.sin(lo2)
        z = A * math.sin(la1) + B * math.sin(la2)
        pts.append([round(math.degrees(math.atan2(z, math.hypot(x, y))), 4),
                    round(math.degrees(math.atan2(y, x)), 4)])
    return pts


def _local(iso_utc: str | None, tz: str | None) -> dict | None:
    """'2026-11-30T06:34:00Z' → {'time': '7:34 AM', 'date': 'Mon 30 Nov', 'iso': ...} in the stop's time zone."""
    if not iso_utc:
        return None
    t = datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
    try:
        from zoneinfo import ZoneInfo
        t = t.astimezone(ZoneInfo(tz)) if tz else t
    except Exception:
        pass
    return {"time": t.strftime("%I:%M %p").lstrip("0"), "date": t.strftime("%a %d %b"), "iso": iso_utc}


# ─── CONDITIONS AT A STATION / AIRPORT ───────────────────────────────────
def conditions_many(points: list) -> list:
    """Live forecast at several (lat, lon, when_utc) points for the hour you're there, in one batched call
    (UTC hours, so points in different time zones line up), rated with the app's official limits.
    Outdoor rules: you walk or wait outside to get to and from a station or airport."""
    if not points:
        return []
    now = datetime.now(timezone.utc)
    try:
        uniq = sorted({(round(la, 3), round(lo, 3)) for la, lo, _ in points})
        series, _ = _cached(("pts", tuple(uniq)), geo.CACHE_TTL, lambda: geo.fetch_points(uniq, tz="GMT"))
        by_pt = dict(zip(uniq, series))
    except Exception:
        return [{"available": False, "note": "Live conditions couldn't be loaded right now."} for _ in points]
    out = []
    for la, lo, when in points:
        c = geo._at(by_pt[(round(la, 3), round(lo, 3))], (when or now).astimezone(timezone.utc).replace(tzinfo=None))
        if not c:
            out.append({"available": False, "note": "That time is beyond the 3-day forecast, so conditions aren't assessed."})
            continue
        level, found, missing = geo.segment_safety(c, "foot")
        out.append({"available": True, "level": level, "missing": missing,
                    "reasons": [{"key": k, "level": lv, "text": t, "value": f"{v}{u}"} for k, lv, t, v, u in found],
                    "values": {k: c.get(k) for k in ("temperature", "apparent_temperature", "rain_prob", "precipitation",
                                                      "wind_speed", "uv_index", "pm25", "aqi", "aqi_category",
                                                      "condition", "icon")}})
    return out


# ─── TRAIN: STATIONS FROM OPENSTREETMAP ──────────────────────────────────
_st_status: dict = {}


def _st_path(lat, lon):
    return os.path.join(osm.CACHE_DIR, f"rail_{lat:.2f}_{lon:.2f}.json")


def _st_load(lat, lon):
    try:
        with open(_st_path(lat, lon), encoding="utf-8") as f:
            d = json.load(f)
        if time.time() - d["fetched"] < STATION_CACHE_DAYS * 86400:
            return d["stations"]
    except (OSError, ValueError, KeyError):
        pass
    return None


def _st_parse(elements: list, lat: float, lon: float) -> list:
    out, seen = [], set()
    for e in elements:
        t = e.get("tags", {})
        if t.get("station") in ("subway", "light_rail", "monorail", "funicular", "miniature") \
                or t.get("disused") == "yes" or not t.get("name"):
            continue
        la, lo = e.get("lat") or e.get("center", {}).get("lat"), e.get("lon") or e.get("center", {}).get("lon")
        if la is None or t["name"] in seen:
            continue
        seen.add(t["name"])
        out.append({"name": t["name"], "code": t.get("railway:ref") or t.get("ref") or "",
                    "lat": round(la, 5), "lon": round(lo, 5),
                    "km": round(geo.haversine_km(lat, lon, la, lo), 1)})
    return sorted(out, key=lambda s: s["km"])[:4]


def _st_download(points: list):
    try:
        q = "".join(f'nwr["railway"="station"](around:{STATION_RADIUS_KM * 1000},{la:.4f},{lo:.4f});'
                    for la, lo in points)
        els = osm.overpass(f"[out:json][timeout:60];({q});out center tags;").get("elements", [])
        os.makedirs(osm.CACHE_DIR, exist_ok=True)
        for la, lo in points:
            near = [e for e in els if geo.haversine_km(la, lo, e.get("lat") or e.get("center", {}).get("lat", 0),
                                                        e.get("lon") or e.get("center", {}).get("lon", 0))
                    <= STATION_RADIUS_KM]
            with open(_st_path(la, lo), "w", encoding="utf-8") as f:
                json.dump({"fetched": time.time(), "stations": _st_parse(near, la, lo)}, f)
        st = "ready"
    except Exception:
        st = "error"
    with _lock:
        for p in points:
            _st_status[p] = (st, time.time())


def nearby_stations(points: list) -> tuple[list, str]:
    """Railway stations near each point: ([stations per point], 'ready' | 'loading' | 'error')."""
    pts = [(round(la, 2), round(lo, 2)) for la, lo in points]
    todo = [p for p in pts if _st_load(*p) is None]
    if todo:
        with _lock:
            busy = [p for p in todo if _st_status.get(p, ("", 0))[0] == "loading"]
            failed = [p for p in todo if _st_status.get(p, ("", 0))[0] == "error"
                      and time.time() - _st_status[p][1] < 120]
            start = [p for p in todo if p not in busy and p not in failed]
            for p in start:
                _st_status[p] = ("loading", time.time())
        if start:
            th = threading.Thread(target=_st_download, args=(start,), daemon=True)
            th.start()
            th.join(STATION_WAIT_S)
        if any(_st_load(*p) is None for p in pts):
            states = [_st_status.get(p, ("loading", 0))[0] for p in pts if _st_load(*p) is None]
            status = "loading" if "loading" in states else "error"
            return [_st_load(*p) or [] for p in pts], status
    return [_st_load(*p) for p in pts], "ready"


# ─── TRAIN: TIMETABLES FROM TRANSITOUS ───────────────────────────────────
TRAIN_KINDS = {"HIGHSPEED_RAIL": "High-speed train", "LONG_DISTANCE": "Long-distance train",
               "NIGHT_RAIL": "Night train", "REGIONAL_FAST_RAIL": "Regional express", "REGIONAL_RAIL": "Regional train",
               "RAIL": "Train", "SUBURBAN": "Suburban train", "METRO": "Metro", "SUBWAY": "Metro", "TRAM": "Tram",
               "BUS": "Bus", "COACH": "Coach", "FERRY": "Ferry", "WALK": "Walk"}


def _place(p: dict, key: str) -> dict:
    return {"name": p.get("name") if p.get("name") not in ("START", "END") else None,
            "lat": p.get("lat"), "lon": p.get("lon"), "track": p.get("track") or p.get("scheduledTrack"),
            "at": _local(p.get(key), p.get("tz"))}


def train_plan(a: tuple, b: tuple, depart_utc: datetime) -> list:
    d = _get_json(TRANSITOUS_URL, {
        "fromPlace": f"{a[0]:.5f},{a[1]:.5f}", "toPlace": f"{b[0]:.5f},{b[1]:.5f}",
        "time": depart_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "transitModes": "RAIL", "numItineraries": 5,
        "maxPreTransitTime": 3600, "maxPostTransitTime": 3600}, timeout=25)
    out = []
    for it in d.get("itineraries", [])[:5]:
        legs = []
        for l in it.get("legs", []):
            g = l.get("legGeometry") or {}
            coords = decode_polyline(g.get("points", ""), g.get("precision", 7)) if g.get("points") else []
            legs.append({"mode": l["mode"], "kind": TRAIN_KINDS.get(l["mode"], l["mode"].title()),
                         "name": l.get("displayName") or l.get("routeShortName") or "",
                         "agency": l.get("agencyName") or "", "headsign": l.get("headsign") or "",
                         "from": _place(l["from"], "departure"), "to": _place(l["to"], "arrival"),
                         "minutes": round(l.get("duration", 0) / 60), "km": round(l.get("distance", 0) / 1000, 1) or None,
                         "stops": len(l.get("intermediateStops") or []), "realtime": bool(l.get("realTime")),
                         "coords": thin(coords, 300 if l["mode"] != "WALK" else 40)})
        transit = [x for x in legs if x["mode"] != "WALK"]
        if not transit:
            continue
        out.append({"minutes": round(it["duration"] / 60), "transfers": it.get("transfers", 0),
                    "depart": _local(it["startTime"], it["legs"][0]["from"].get("tz")),
                    "arrive": _local(it["endTime"], it["legs"][-1]["to"].get("tz")),
                    "first_station": transit[0]["from"], "last_station": transit[-1]["to"],
                    "start_utc": it["startTime"], "end_utc": it["endTime"], "legs": legs})
    return out


def _in_india(lat, lon):
    return 6 <= lat <= 36 and 68 <= lon <= 98


def train_options(a: tuple, b: tuple, depart_in: int = 0) -> dict:
    depart = datetime.now(timezone.utc) + timedelta(minutes=depart_in)
    crow = round(geo.haversine_km(*a, *b), 1)
    with ThreadPoolExecutor(2) as ex:
        fut_plan = ex.submit(train_plan, a, b, depart)
        fut_st = ex.submit(nearby_stations, [a, b])
        try:
            its, tt = fut_plan.result(), "found"
            if not its:
                tt = "none"
        except Exception:
            its, tt = [], "error"
        (st_a, st_b), st_status = fut_st.result()
    # conditions where you board and leave the train, at the time you'd be there
    its.sort(key=lambda it: it["start_utc"])
    pts = [(p["lat"], p["lon"], _utc(p)) for it in its for p in (it["first_station"], it["last_station"])]
    station_cond = None
    if not its and st_a and st_b:
        pts = [(st_a[0]["lat"], st_a[0]["lon"], depart), (st_b[0]["lat"], st_b[0]["lon"], depart)]
    cond = conditions_many(pts)
    for k, it in enumerate(its):
        it["conditions"] = {"board": cond[2 * k], "alight": cond[2 * k + 1]}
    if not its and st_a and st_b:
        station_cond = {"board": cond[0], "alight": cond[1]}
    links = []
    if _in_india(*a) and _in_india(*b):
        links = [{"label": "NTES: live train running & timetable (Indian Railways)", "url": "https://enquiry.indianrail.gov.in/mntes/"},
                 {"label": "IRCTC: trains between stations & booking", "url": "https://www.irctc.co.in/nget/train-search"}]
    note = {"found": f"{len(its)} train connection(s) from open timetable data (via Transitous). These are scheduled "
                     "times without live delays, so confirm on the operator's site before you travel.",
            "none": "No open timetable data covers this trip at this time, so no train times are shown. "
                    + ("Check NTES or IRCTC for exact trains, using the station codes below." if links else
                       "The rail operator here may not publish open timetable data."),
            "error": "The timetable service (Transitous) couldn't be reached right now. No train times are shown."}[tt]
    return {"timetable": tt, "itineraries": its, "note": note, "crow_km": crow,
            "stations": {"status": st_status, "from": st_a, "to": st_b}, "station_conditions": station_cond,
            "links": links, "depart_utc": depart.isoformat(timespec="minutes"),
            "sources": "Timetables: Transitous (open GTFS timetable data) · Stations: OpenStreetMap · "
                       "Conditions: Open-Meteo + CAMS"}


def _utc(place: dict) -> datetime | None:
    at = place.get("at")
    return datetime.fromisoformat(at["iso"].replace("Z", "+00:00")) if at else None


# ─── FLIGHTS ─────────────────────────────────────────────────────────────
_airports: list | None = None


def airports() -> list:
    global _airports
    if _airports is None:
        with open(AIRPORTS_CSV, encoding="utf-8") as f:
            _airports = [{**r, "lat": float(r["lat"]), "lon": float(r["lon"])} for r in csv.DictReader(f)]
    return _airports


def nearest_airports(lat: float, lon: float, n: int = 4) -> list:
    near = []
    for ap in airports():
        if abs(ap["lat"] - lat) > 3 or abs(ap["lon"] - lon) > 4:
            continue
        km = geo.haversine_km(lat, lon, ap["lat"], ap["lon"])
        if km <= AIRPORT_RADIUS_KM:
            near.append({"iata": ap["iata"], "icao": ap["icao"], "name": ap["name"], "city": ap["city"],
                         "country": ap["country"], "size": ap["size"], "lat": ap["lat"], "lon": ap["lon"],
                         "km": round(km, 1)})
    big = sorted([x for x in near if x["size"] in ("large", "medium")], key=lambda x: x["km"])
    small = sorted([x for x in near if x["size"] == "small"], key=lambda x: x["km"])
    return (big + small)[:n]


def aviation_key() -> str:
    return read_secret("IIP_AVIATIONSTACK_KEY", AVIATION_KEY_FILE)


def fetch_flights(dep: str, arr: str, key: str) -> list:
    d = _cached(("fl", dep, arr), 1800, lambda: _get_json(
        AVIATIONSTACK_URL, {"access_key": key, "dep_iata": dep, "arr_iata": arr, "limit": 100}, timeout=20))
    if d.get("error"):
        raise ValueError(d["error"].get("message") or d["error"].get("code") or "flight API error")
    out, seen = [], set()
    for f in d.get("data", []):
        fl = f.get("flight") or {}
        if fl.get("codeshared"):          # the same plane sold under another airline's number
            continue
        code = fl.get("iata") or fl.get("number")
        dp, ar = f.get("departure") or {}, f.get("arrival") or {}
        k = (code, dp.get("scheduled"))
        if not code or k in seen:
            continue
        seen.add(k)
        out.append({"flight": code, "airline": (f.get("airline") or {}).get("name") or "",
                    "status": f.get("flight_status") or "", "date": f.get("flight_date"),
                    "dep_time": _hhmm(dp.get("scheduled")), "dep_est": _hhmm(dp.get("estimated")),
                    "dep_terminal": dp.get("terminal"), "dep_gate": dp.get("gate"), "dep_delay": dp.get("delay"),
                    "arr_time": _hhmm(ar.get("scheduled")), "arr_est": _hhmm(ar.get("estimated")),
                    "arr_terminal": ar.get("terminal"), "arr_delay": ar.get("delay")})
    return sorted(out, key=lambda x: (x["date"] or "", x["dep_time"] or ""))


def _hhmm(iso):
    """AviationStack times are the airport's local clock (the '+00:00' suffix is not real UTC)."""
    if not iso:
        return None
    t = datetime.fromisoformat(iso[:19])
    return t.strftime("%I:%M %p").lstrip("0")


def flight_options(a: tuple, b: tuple, dep: str | None = None, arr: str | None = None) -> dict:
    from_ap, to_ap = nearest_airports(*a), nearest_airports(*b)
    pick = lambda lst, code: next((x for x in lst if x["iata"] == code), lst[0] if lst else None)
    d_ap, a_ap = pick(from_ap, dep), pick(to_ap, arr)
    base = {"from_airports": from_ap, "to_airports": to_ap, "dep": d_ap, "arr": a_ap, "flights": [],
            "flight_status": "off", "sources": "Airports: OurAirports (scheduled passenger service) · "
            "Flights: AviationStack (if a key is set) · Conditions: Open-Meteo + CAMS"}
    if not d_ap or not a_ap:
        side = "your start" if not d_ap else "the destination"
        return {**base, "note": f"No airport with scheduled flights within {AIRPORT_RADIUS_KM} km of {side}."}
    if d_ap["iata"] == a_ap["iata"]:
        return {**base, "note": f"Both places are closest to the same airport ({d_ap['iata']}), so flying doesn't make sense. "
                                "Use the road or train options."}
    km = round(geo.haversine_km(d_ap["lat"], d_ap["lon"], a_ap["lat"], a_ap["lon"]))
    out = {**base, "air_km": km, "arc": great_circle((d_ap["lat"], d_ap["lon"]), (a_ap["lat"], a_ap["lon"])),
           "conditions": dict(zip(("dep", "arr"), conditions_many([(d_ap["lat"], d_ap["lon"], None),
                                                                   (a_ap["lat"], a_ap["lon"], None)]))),
           "search_url": f"https://www.google.com/travel/flights?q=Flights%20from%20{d_ap['iata']}%20to%20{a_ap['iata']}"}
    key = aviation_key()
    if not key:
        out["note"] = ("Live flight schedules are off. Add a free AviationStack key to backend/aviationstack_key.txt "
                       "(aviationstack.com, 100 requests/month) to list today's real flights. No flights are guessed.")
        return out
    try:
        fl = fetch_flights(d_ap["iata"], a_ap["iata"], key)
        out["flights"], out["flight_status"] = fl, "on"
        out["note"] = (f"{len(fl)} flight(s) from {d_ap['iata']} to {a_ap['iata']} found by AviationStack (real-time data)."
                       if fl else f"AviationStack lists no direct flights from {d_ap['iata']} to {a_ap['iata']} right now. "
                                  "Try another airport, or there may be no direct service.")
    except Exception as exc:
        out["flight_status"] = "error"
        out["note"] = f"Flight data couldn't be loaded ({type(exc).__name__}). No flights are shown."
    return out
