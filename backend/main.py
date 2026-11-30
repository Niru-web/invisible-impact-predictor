"""
Invisible Impact Predictor - Backend API
FastAPI + Python. Live data from Open-Meteo; see env_data.py.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import assistant
import env_data
import fires
import db
import geo
import llm
import osm
import scoring
import travel
import validation
from env_data import LiveDataUnavailable, geocode, get_snapshot, resolve_location

app = FastAPI(title="Invisible Impact Predictor API", version="2.0.0")

# The frontend is served from this same server, so CORS is only needed for local
# development from another port. Override with IIP_CORS_ORIGINS="https://a,https://b".
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get(
        "IIP_CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000,"
                            "http://localhost:5500,http://127.0.0.1:5500").split(","),
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Content-Type"],
)

@app.exception_handler(LiveDataUnavailable)
async def live_data_unavailable(request, exc):
    # Never show made-up numbers: if live data can't be fetched, say so.
    return JSONResponse(status_code=503, content={
        "detail": "Live weather and air-quality data are unavailable right now. Check the internet "
                  "connection and try again — the app doesn't show estimated or simulated values.",
        "reason": str(exc)[:300]})


@app.middleware("http")
async def open_meteo_relay(request, call_next):
    """If Open-Meteo refused this server (shared-IP rate limit), tell the browser which URLs to fetch itself."""
    cid = request.headers.get("x-iip-client", "")[:64]
    ctx = {"cid": cid, "need": []} if cid else None
    token = env_data.relay_ctx.set(ctx)
    try:
        response = await call_next(request)
    finally:
        env_data.relay_ctx.reset(token)
    if ctx and ctx["need"] and response.status_code >= 500:
        return JSONResponse(status_code=503, content={
            "detail": "Getting live weather through your browser…",
            "fetch": list(dict.fromkeys(ctx["need"]))[:4]})
    return response


class RelayItem(BaseModel):
    url: str = Field(..., max_length=8000)
    data: Any


@app.post("/api/relay")
def api_relay(items: list[RelayItem], request: Request):
    cid = request.headers.get("x-iip-client", "")[:64]
    ok = sum(env_data.relay_put(cid, it.url, it.data) for it in items[:4])
    if not ok:
        raise HTTPException(status_code=400, detail="Not Open-Meteo data")
    return {"stored": ok}


@app.middleware("http")
async def revalidate_app_files(request, call_next):
    """App files (CSS/JS/icons) must be re-checked on every load, or browsers keep running an old
    version after an update. Unchanged files still come back as a cheap '304 Not Modified'."""
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


frontend_path = os.path.join(os.path.dirname(__file__), "..", "frontend")
db.init_db()
validation.init()


@app.get("/", response_class=FileResponse)
def serve_frontend():
    return FileResponse(os.path.join(frontend_path, "index.html"), headers={"Cache-Control": "no-cache"})


# Installable app (PWA): the service worker must be served from the site root to control every page.
@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(os.path.join(frontend_path, "sw.js"), media_type="text/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    return FileResponse(os.path.join(frontend_path, "manifest.webmanifest"),
                        media_type="application/manifest+json")


app.mount("/static", StaticFiles(directory=os.path.join(frontend_path, "static")), name="static")


# ─── MODELS ──────────────────────────────────────────────
class Sensitivity(BaseModel):
    uv: int = Field(50, ge=0, le=100)
    heat: int = Field(50, ge=0, le=100)
    air: int = Field(50, ge=0, le=100)


class Profile(BaseModel):
    name: str = Field("", max_length=60)
    resting_heart_rate: int = Field(70, ge=35, le=120)
    skin_type: int = Field(4, ge=1, le=6)
    sensitivity: Sensitivity = Sensitivity()


class CheckIn(BaseModel):
    user_id: str = "default"
    fatigue: Optional[int] = Field(None, ge=0, le=10)
    mood: Optional[int] = Field(None, ge=0, le=10)
    heart_rate: Optional[int] = Field(None, ge=30, le=220)


class ChatTurn(BaseModel):
    role: str = Field(..., pattern="^(user|assistant)$")
    text: str = Field(..., max_length=4000)


class AIQuery(BaseModel):
    message: str = Field(..., max_length=1000)
    user_id: str = "default"
    lat: Optional[float] = None
    lon: Optional[float] = None
    location: Optional[str] = None
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)
    route: Optional[dict[str, str]] = None        # summary of the route on screen, if any


# ─── HELPERS ─────────────────────────────────────────────
def _context(lat, lon, location, user_id: str = "default"):
    """Everything an endpoint needs: location, snapshot, profile, personal score."""
    loc = resolve_location(lat, lon, location)
    snap = get_snapshot(loc)
    validation.remember(loc["lat"], loc["lon"])
    profile = db.get_profile(user_id)
    checkin = db.latest_checkin_today(user_id)
    adj = scoring.checkin_adjustment(checkin, profile["resting_heart_rate"])
    impact = scoring.impact_score(snap["current"], profile["sensitivity"], adj)
    return snap, profile, checkin, impact


def _env_payload(snap: dict) -> dict:
    return {**snap["current"], "location": snap["location"]["name"],
            "lat": snap["location"]["lat"], "lon": snap["location"]["lon"],
            "source": snap["source"], "fetched_at": snap.get("fetched_at"), "stale": snap.get("stale", False),
            "sources": snap.get("sources")}


def get_alerts(c: dict, impact: dict, fc: dict) -> list:
    alerts = []
    uv, hi, aqi = c["uv_index"], c["heat_index"], c["aqi"]
    if uv >= 6:
        alerts.append({"type": "danger" if uv >= 8 else "warn", "icon": "☀️",
                       "title": f"UV Index {uv} — {'Very High' if uv >= 8 else 'High'}",
                       "desc": "Apply SPF 50+ sunscreen, wear a hat and UV-blocking sunglasses. "
                               "Seek shade during the midday hours."})
    if hi >= 41:
        alerts.append({"type": "danger", "icon": "🔥",
                       "title": f"Dangerous heat — feels like {hi}°C",
                       "desc": "High risk of heat exhaustion. Avoid exertion outdoors, drink water "
                               "regularly and stay in shade or indoors."})
    elif hi >= 32:
        alerts.append({"type": "warn", "icon": "🌡️",
                       "title": f"Heat stress possible — feels like {hi}°C",
                       "desc": "Drink water every 20–30 minutes and take shade breaks."})
    if aqi is not None and aqi > 100:
        alerts.append({"type": "danger" if aqi > 200 else "warn", "icon": "😮‍💨",
                       "title": f"Air quality {c.get('aqi_category', '')} — AQI {aqi}",
                       "desc": f"Main pollutant: {c.get('aqi_dominant', 'PM2.5')}. Sensitive groups "
                               "should limit outdoor exertion; consider an N95 mask in traffic."})
    rain = next((h for h in fc["hours"][:6] if (h.get("rain_prob") or 0) >= 60), None)
    if rain:
        alerts.append({"type": "warn", "icon": "☔",
                       "title": f"Rain likely {'now' if rain['label'] == 'Now' else 'around ' + rain['label']} "
                                f"({rain['rain_prob']}%)",
                       "desc": "Carry an umbrella; roads may be slippery or waterlogged."})
    upcoming = [h for h in fc["hours"][1:4] if h["score"] >= 55]
    if upcoming and impact["total_score"] < 55:
        h = upcoming[0]
        alerts.append({"type": "warn", "icon": "⏱️",
                       "title": f"Risk rising — {h['risk']} by {h['label']}",
                       "desc": f"Predicted score {h['score']}, driven by "
                               f"{assistant.FACTOR_NAMES[h['main_driver']]}. Plan outdoor tasks earlier."})
    if impact["total_score"] >= 60:
        alerts.append({"type": "danger", "icon": "🧠",
                       "title": "High combined stress",
                       "desc": "Several factors are high together. Plan a 15-minute rest indoors soon."})
    if not alerts:
        alerts.append({"type": "safe", "icon": "✅", "title": "Conditions look good right now",
                       "desc": "All factors are within a comfortable range. Stay hydrated."})
    return alerts


# ─── ROUTES ──────────────────────────────────────────────
@app.get("/api/geocode")
def api_geocode(q: str = Query(..., min_length=2, max_length=80)):
    try:
        return {"results": geocode(q)}
    except Exception:
        raise HTTPException(status_code=503, detail="Location search unavailable")


@app.get("/api/where")
def api_where(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)):
    """Area name for the user's GPS position (so the header shows where they are, not just "My location")."""
    try:
        return {"name": geo.place_name(lat, lon)}
    except Exception:
        return {"name": None}


@app.get("/api/environment")
def api_environment(lat: Optional[float] = None, lon: Optional[float] = None,
                    location: Optional[str] = None):
    loc = resolve_location(lat, lon, location)
    return _env_payload(get_snapshot(loc))


@app.get("/api/impact-score")
def api_impact_score(lat: Optional[float] = None, lon: Optional[float] = None,
                     location: Optional[str] = None, user_id: str = "default"):
    snap, profile, checkin, impact = _context(lat, lon, location, user_id)
    c = snap["current"]
    fc = scoring.forecast(snap["hourly"], profile["sensitivity"])
    db.log_reading(user_id, impact["total_score"], c["uv_index"], c["heat_index"], c["aqi"])
    return {
        "environment": _env_payload(snap),
        "impact": impact,
        "checkin": checkin,
        "alerts": get_alerts(c, impact, fc),
        "weather": {"hourly": snap["hourly"][:24], "daily": snap.get("daily", [])},
    }


@app.get("/api/forecast")
def api_forecast(lat: Optional[float] = None, lon: Optional[float] = None,
                 location: Optional[str] = None, user_id: str = "default", hours: int = 12):
    snap, profile, _, _ = _context(lat, lon, location, user_id)
    fc = scoring.forecast(snap["hourly"], profile["sensitivity"], max(1, min(24, hours)))
    return {"location": snap["location"]["name"], "source": snap["source"], **fc,
            "timestamp": datetime.now().isoformat()}


@app.get("/api/impact-grid")
def api_impact_grid(lat: Optional[float] = None, lon: Optional[float] = None,
                    location: Optional[str] = None, user_id: str = "default",
                    n: int = Query(5, ge=3, le=7), step_km: float = Query(4.0, ge=1, le=20)):
    loc = resolve_location(lat, lon, location)
    profile = db.get_profile(user_id)
    osm.ensure_tile(osm.tile_of(loc["lat"], loc["lon"]))   # start street-level download early
    try:
        return {"center": loc, **geo.impact_grid(loc["lat"], loc["lon"], profile["sensitivity"], n, step_km)}
    except Exception:
        raise HTTPException(status_code=503, detail="Map data unavailable — check your internet connection")


@app.get("/api/area")
def api_area(s: float = Query(..., ge=-90, le=90), w: float = Query(..., ge=-180, le=180),
             n: float = Query(..., ge=-90, le=90), e: float = Query(..., ge=-180, le=180),
             in_minutes: int = Query(0, ge=0, le=2880), user_id: str = "default"):
    """Live conditions on a grid covering an area — e.g. the box around a planned route."""
    if n <= s or e <= w or (n - s) > 30 or (e - w) > 30:
        raise HTTPException(status_code=400, detail="Area must be a box up to 30° across")
    profile = db.get_profile(user_id)
    try:
        return geo.area_conditions(s, w, n, e, profile["sensitivity"], in_minutes)
    except Exception:
        raise LiveDataUnavailable("area grid")


@app.get("/api/history")
def api_history(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180),
                days: int = Query(30, ge=7, le=92)):
    """Daily weather and air quality for the past 7–92 days at one place."""
    try:
        h = env_data.history(lat, lon, days)
    except Exception:
        raise LiveDataUnavailable("history")
    return {k: v for k, v in h.items() if not k.startswith("_")}


# ─── MEASURED AIR QUALITY (monitoring stations) ──────────
# The World Air Quality Index project (aqicn.org) publishes real-time readings from official
# monitoring stations (in India: CPCB / state boards). It needs a free token:
# https://aqicn.org/data-platform/token/  → paste it into backend/waqi_token.txt
# (or set the environment variable IIP_WAQI_TOKEN). It is read on every request, so no restart is needed.
TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "waqi_token.txt")


def waqi_token() -> str:
    tok = os.environ.get("IIP_WAQI_TOKEN", "").strip().strip('"').strip("'").strip()
    if "token=" in tok:                       # a whole URL was pasted: keep only the token
        tok = tok.split("token=", 1)[1].split("&")[0].strip()
    if tok:
        return tok
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except OSError:
        pass
    return ""


def _us_aqi_category(v: int) -> str:
    return ("Good" if v <= 50 else "Moderate" if v <= 100 else "Unhealthy for sensitive groups" if v <= 150
            else "Unhealthy" if v <= 200 else "Very unhealthy" if v <= 300 else "Hazardous")


STATIONS_OFF_NOTE = ("Measured station data is off. Get a free token at aqicn.org/data-platform/token and paste it "
                     "into backend/waqi_token.txt to add real monitoring-station readings.")


def fetch_stations(s: float, w: float, n: float, e: float) -> list | None:
    """Current readings from official monitoring stations in a box. None = feature off (no token)."""
    tok = waqi_token()
    if not tok:
        return None
    d = geo._cached(("waqi", round(s, 2), round(w, 2), round(n, 2), round(e, 2)), lambda: env_data._get_json(
        "https://api.waqi.info/map/bounds/", {"token": tok, "latlng": f"{s},{w},{n},{e}"}))
    if d.get("status") != "ok":
        raise ValueError(str(d.get("data") or "station API error"))
    out = []
    for st in d.get("data", []):
        try:
            aqi = int(st["aqi"])
        except (KeyError, TypeError, ValueError):
            continue                      # station offline / no current reading
        stn = st.get("station", {})
        out.append({"lat": st["lat"], "lon": st["lon"], "aqi": aqi, "category": _us_aqi_category(aqi),
                    "name": stn.get("name", ""), "time": stn.get("time", "")})
    return out


# ─── OPEN ON A PHONE (same Wi-Fi) ───────────────────────
def lan_ips() -> list:
    """This PC's addresses on the local network, the one on the default route (Wi-Fi/LAN) first.
    A UDP "connect" only asks the OS which interface it would use; no packet is sent."""
    import socket
    main_ip, others = None, set()
    try:
        s_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s_.connect(("8.8.8.8", 80))
        main_ip = s_.getsockname()[0]; s_.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            others.add(info[4][0])
    except OSError:
        pass
    ok = lambda ip: ip and not ip.startswith(("127.", "169.254."))
    return ([main_ip] if ok(main_ip) else []) + sorted(ip for ip in others if ok(ip) and ip != main_ip)


@app.get("/api/lan")
def api_lan(port: int = Query(8000, ge=1, le=65535)):
    # Online (e.g. Render sets RENDER_EXTERNAL_URL) the phone link is the public website, not a private IP.
    public = (os.environ.get("IIP_PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
    urls = [public] if public else [f"http://{ip}:{port}" for ip in lan_ips()]
    qr = None
    if urls:
        try:
            import io
            import segno
            buf = io.BytesIO()
            segno.make(urls[0], error="m").save(buf, kind="svg", scale=5, border=2, dark="#1b3a2a")
            qr = buf.getvalue().decode("utf-8")
        except ImportError:
            qr = None
    if public:
        return {"urls": urls, "qr_svg": qr, "public": True,
                "note": "Scan with any phone camera to open the app. It works on mobile data or any Wi-Fi."}
    return {"urls": urls, "qr_svg": qr,
            "note": "Phones must be on the same Wi-Fi, and the server must be started with run.bat "
                    "(it listens on the network). Allow Python through Windows Firewall when asked. "
                    "On a phone, GPS needs HTTPS, so search your start place or use the saved location."}


# ─── ACCURACY CHECK (forecast vs measured) ──────────────
if "pytest" not in sys.modules and not os.environ.get("IIP_NO_LOGGER"):
    validation.start(lambda: waqi_token(), (env_data.DEFAULT_LOCATION["lat"], env_data.DEFAULT_LOCATION["lon"]))
    import threading
    threading.Thread(target=fires._load, daemon=True).start()   # warm the NASA fire cache


@app.get("/api/validation")
def api_validation(days: int = Query(7, ge=1, le=90)):
    rep = validation.report(days)
    rep["token"] = bool(waqi_token())
    rep["note"] = ("Each sample pairs the latest PM2.5 reading of the nearest official monitoring station with the "
                   "CAMS model's PM2.5 for the same place and hour. Both are on the US EPA AQI scale (the model value "
                   "is converted with the official 2024 EPA breakpoints). Samples are taken every hour.")
    return rep


@app.post("/api/validation/sample")
def api_validation_sample(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)):
    tok = waqi_token()
    if not tok:
        raise HTTPException(status_code=400, detail=STATIONS_OFF_NOTE)
    validation.remember(lat, lon)
    try:
        return validation.sample(lat, lon, tok)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Couldn't take a sample right now ({type(exc).__name__})")


@app.get("/api/stations")
def api_stations(s: float, w: float, n: float, e: float):
    try:
        out = fetch_stations(s, w, n, e)
    except Exception as exc:
        why = str(exc)[:80] if isinstance(exc, ValueError) else type(exc).__name__
        raise HTTPException(status_code=503, detail=f"Station data unavailable ({why}). Check the aqicn.org token.")
    if out is None:
        return {"available": False, "stations": [], "note": STATIONS_OFF_NOTE}
    return {"available": True, "stations": out,
            "note": "Measured at official monitoring stations (US EPA AQI scale) — via aqicn.org."}


@app.get("/api/places")
def api_places(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)):
    """Places from OpenStreetMap around a point (the map's 📍 Places layer). Context only."""
    feats, status = osm.features_near(lat, lon)
    pts = [f for f in feats if f["kind"] != "major_road"]
    pts.sort(key=lambda f: geo.haversine_km(lat, lon, f["lat"], f["lon"]))
    out = [{**f, **{k: osm.KINDS[f["kind"]][k] for k in ("icon", "label", "good", "why")}} for f in pts[:400]]
    return {"status": status, "places": out, "total": len(pts),
            "note": {"ready": "Places from OpenStreetMap (context only, never changes the numbers).",
                     "loading": "Downloading places from OpenStreetMap (first time in an area can take 1–2 minutes)…",
                     "error": "The OpenStreetMap server is busy, so places couldn't be loaded. Try again in a minute."}[status]}


@app.get("/api/fires")
def api_fires(s: float, w: float, n: float, e: float):
    """Active fires seen by NASA satellites in the last 24 hours (context only)."""
    try:
        return fires.fires_in_box(s, w, n, e)
    except Exception:
        raise HTTPException(status_code=503, detail="NASA fire data couldn't be reached right now. No fires are shown.")


@app.get("/api/radar")
def api_radar():
    """Recent rain-radar frames (RainViewer)."""
    try:
        return fires.radar_frames()
    except Exception:
        raise HTTPException(status_code=503, detail="Rain radar unavailable right now.")


@app.get("/api/train")
def api_train(from_lat: float, from_lon: float, to_lat: float, to_lon: float,
              depart_in: int = Query(0, ge=0, le=4320)):
    """Train connections (official open timetables via Transitous) and real stations near both ends."""
    return travel.train_options((from_lat, from_lon), (to_lat, to_lon), depart_in)


@app.get("/api/flights")
def api_flights(from_lat: float, from_lon: float, to_lat: float, to_lon: float,
                dep: Optional[str] = Query(None, pattern="^[A-Z0-9]{3}$"),
                arr: Optional[str] = Query(None, pattern="^[A-Z0-9]{3}$")):
    """Airports with scheduled service near both ends, and real flights if an AviationStack key is set."""
    return travel.flight_options((from_lat, from_lon), (to_lat, to_lon), dep, arr)


@app.get("/api/place-search")
def api_place_search(q: str = Query(..., min_length=2, max_length=120),
                     lat: Optional[float] = None, lon: Optional[float] = None):
    try:
        near = (lat, lon) if lat is not None and lon is not None else None
        return {"results": geo.place_search(q, near)}
    except Exception:
        raise HTTPException(status_code=503, detail="Place search unavailable")


@app.get("/api/route-impact")
def api_route_impact(from_lat: float, from_lon: float, to_lat: float, to_lon: float,
                     mode: str = Query("foot", pattern="^(foot|bike|car)$"),
                     depart_in: int = Query(0, ge=0, le=720), user_id: str = "default",
                     members: str = Query("", max_length=60, pattern="^[a-z,]*$")):
    km = geo.haversine_km(from_lat, from_lon, to_lat, to_lon)
    if km > geo.MAX_KM[mode]:
        if km > geo.MAX_KM["car"]:
            raise HTTPException(status_code=400, detail=f"This place is {km:,.0f} km away. Road routes work up "
                                f"to {geo.MAX_KM['car']:,} km — for longer trips you'd fly or take a train.")
        better = "bike" if km <= geo.MAX_KM["bike"] and mode == "foot" else "car"
        raise HTTPException(status_code=400, detail=f"{km:,.0f} km is too far to {'walk' if mode == 'foot' else 'cycle'} "
                            f"(max {geo.MAX_KM[mode]} km). Switch to {'🚲 Cycle' if better == 'bike' else '🚗 Vehicle'}.")
    loc = resolve_location(from_lat, from_lon, None)
    snap, profile, _, impact = _context(from_lat, from_lon, None, user_id)
    skin = profile.get("skin_type", 4)
    sens, skin_med, group = family_sensitivity(profile["sensitivity"], scoring.SKIN_TYPES[skin]["med"],
                                               [m for m in members.split(",") if m])
    try:
        pad = 0.25
        reports = db.active_reports(min(from_lat, to_lat) - pad, min(from_lon, to_lon) - pad,
                                    max(from_lat, to_lat) + pad, max(from_lon, to_lon) + pad)
        try:                              # measured readings are optional; the analysis works without them
            stations = fetch_stations(min(from_lat, to_lat) - pad, min(from_lon, to_lon) - pad,
                                      max(from_lat, to_lat) + pad, max(from_lon, to_lon) + pad)
            station_status = "off" if stations is None else "on"
        except Exception:
            stations, station_status = None, "error"
        out = geo.route_impact((from_lat, from_lon), (to_lat, to_lon), mode, sens, skin_med,
                               depart_in, [_report_feature(r) for r in reports], stations=stations)
        out["stations"] = {"status": station_status, "count": len(stations or []),
                           "note": STATIONS_OFF_NOTE if station_status == "off" else
                           "Station data couldn't be loaded right now — the analysis uses the forecast only."
                           if station_status == "error" else
                           f"{len(stations)} official monitoring station(s) near the route are included (measured now)."}
        out["group"] = group
        return out
    except LiveDataUnavailable:
        raise
    except geo.NoRoute:
        raise HTTPException(status_code=400, detail="There's no road route to this place — it may be across the "
                                                    "sea or on another continent.")
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Routing unavailable: {type(exc).__name__}")


# ─── FAMILY MODE ─────────────────────────────────────────
# Sensitivity presets for people you travel with. The route is scored for whoever is most at
# risk on each factor (element-wise maximum), and the sunburn limit of the most sun-sensitive.
FAMILY = {
    "child":    {"icon": "🧒", "label": "Child", "skin_x": 0.6,
                 "sens": {"uv": 90, "heat": 85, "air": 85},
                 "why": "breathes faster for their size, burns easily and overheats quickly"},
    "elder":    {"icon": "👵", "label": "Elderly", "skin_x": 0.9,
                 "sens": {"uv": 60, "heat": 95, "air": 80},
                 "why": "the body cools itself less well, so heat is the main risk"},
    "asthma":   {"icon": "😮‍💨", "label": "Asthma", "skin_x": 1.0,
                 "sens": {"uv": 50, "heat": 65, "air": 100},
                 "why": "smoke, dust and traffic fumes can trigger an attack"},
    "pregnant": {"icon": "🤰", "label": "Pregnant", "skin_x": 0.9,
                 "sens": {"uv": 65, "heat": 90, "air": 90},
                 "why": "heat stress and air pollution affect mother and baby"},
}


def family_sensitivity(own: dict, own_med: float, members: list[str]) -> tuple[dict, float, dict | None]:
    members = [m for m in dict.fromkeys(members) if m in FAMILY]
    if not members:
        return own, own_med, None
    sens = {k: max([own.get(k, 50)] + [FAMILY[m]["sens"][k] for m in members]) for k in scoring.BASE_WEIGHTS}
    med = min([own_med] + [own_med * FAMILY[m]["skin_x"] for m in members])
    # who sets the score: the member with the highest sensitivity on the factor that grew most
    factor = max(sens, key=lambda k: sens[k] - own.get(k, 50))
    lead = max(members, key=lambda m: FAMILY[m]["sens"][factor])
    return sens, med, {"members": [{"id": m, "icon": FAMILY[m]["icon"], "label": FAMILY[m]["label"]}
                                   for m in members],
                       "lead": {"id": lead, "icon": FAMILY[lead]["icon"], "label": FAMILY[lead]["label"],
                                "factor": factor, "why": FAMILY[lead]["why"]}}


@app.get("/api/family")
def api_family():
    return {"members": [{"id": k, "icon": v["icon"], "label": v["label"], "why": v["why"]}
                        for k, v in FAMILY.items()]}


# ─── STREET DATA PRELOAD ─────────────────────────────────
@app.post("/api/preload")
def api_preload(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)):
    return {"status": osm.preload_area(lat, lon)}


# ─── USERS (simple named profiles on this device/server) ─
@app.get("/api/users")
def api_users():
    return {"users": db.list_profiles()}


# ─── COMMUNITY PULSE ─────────────────────────────────────
REPORTS_PER_HOUR = 6
class Report(BaseModel):
    user_id: str = "default"
    kind: str = Field(..., pattern="^r_[a-z]+$")
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    note: str = Field("", max_length=120)


def _ago(ts: str) -> str:
    mins = int((datetime.now() - datetime.fromisoformat(ts)).total_seconds() // 60)
    return "just now" if mins < 1 else f"{mins} min ago" if mins < 60 else         f"{mins // 60} h ago" if mins < 1440 else f"{mins // 1440} d ago"


def _report_out(r: dict) -> dict:
    k = osm.REPORT_KINDS[r["kind"]]
    return {"id": r["id"], "kind": r["kind"], "icon": k["icon"], "label": k["label"],
            "good": k["good"], "why": k["why"], "lat": r["lat"], "lon": r["lon"],
            "note": r["note"], "ago": _ago(r["created"]), "confirms": r["confirms"], "gone": r.get("gone") or 0,
            "radius_m": k["r"], "expires": r["expires"]}


def _report_feature(r: dict) -> dict:
    """A report as a map feature, so it changes route scores like a real place would."""
    bits = [f"reported {_ago(r['created'])}"]
    if r["confirms"]:
        bits.append(f"{r['confirms']} confirmed")
    if r["note"]:
        bits.append(r["note"])
    return {"id": f"rep-{r['id']}", "kind": r["kind"], "lat": r["lat"], "lon": r["lon"],
            "name": " · ".join(bits)}


@app.get("/api/report-kinds")
def api_report_kinds():
    return {"kinds": [{"kind": k, "icon": v["icon"], "label": v["label"].replace(" (reported)", ""),
                       "good": v["good"], "ttl_h": v["ttl_h"]} for k, v in osm.REPORT_KINDS.items()]}


@app.get("/api/reports")
def api_reports(lat: float, lon: float, radius_deg: float = Query(0.5, gt=0, le=2)):
    rows = db.active_reports(lat - radius_deg, lon - radius_deg, lat + radius_deg, lon + radius_deg)
    return {"reports": [_report_out(r) for r in rows if r["kind"] in osm.REPORT_KINDS]}


@app.post("/api/reports")
def api_add_report(rep: Report):
    if rep.kind not in osm.REPORT_KINDS:
        raise HTTPException(status_code=400, detail="Unknown report type")
    if db.recent_report_count(rep.user_id) >= REPORTS_PER_HOUR:
        raise HTTPException(status_code=429,
                            detail=f"You can send up to {REPORTS_PER_HOUR} reports an hour. Try again later.")
    r = db.add_report(rep.user_id, rep.kind, rep.lat, rep.lon, rep.note.strip(),
                      osm.REPORT_KINDS[rep.kind]["ttl_h"])
    return _report_out(r)


@app.post("/api/reports/{rid}/confirm")
def api_confirm_report(rid: int):
    r = db.get_report(rid)
    if not r or r["kind"] not in osm.REPORT_KINDS:
        raise HTTPException(status_code=404, detail="Report not found")
    return _report_out(db.confirm_report(rid, osm.REPORT_KINDS[r["kind"]]["ttl_h"]))


@app.post("/api/reports/{rid}/gone")
def api_report_gone(rid: int):
    r = db.get_report(rid)
    if not r or r["kind"] not in osm.REPORT_KINDS:
        raise HTTPException(status_code=404, detail="Report not found")
    r = db.mark_gone(rid)
    return {**_report_out(r), "hidden": (r["gone"] or 0) >= r["confirms"] + 2}


# ─── BODY LOG ────────────────────────────────────────────
class Trip(BaseModel):
    user_id: str = "default"
    dest: str = Field("", max_length=120)
    mode: str = Field("foot", pattern="^(foot|bike|car)$")
    distance_km: float = Field(..., ge=0, le=500)
    duration_min: int = Field(..., ge=0, le=6000)
    avg_score: int = Field(..., ge=0, le=100)
    pm25_ug: Optional[float] = Field(None, ge=0)      # None in a vehicle (not calculated)
    avoided_ug: Optional[float] = Field(None, ge=0)
    uv_pct: Optional[int] = Field(None, ge=0)
    heat_min: Optional[int] = Field(None, ge=0)


@app.post("/api/trips")
def api_add_trip(trip: Trip):
    data = trip.model_dump()
    uid = data.pop("user_id")
    db.add_trip(uid, data)
    return {"saved": True}


@app.get("/api/trips/{user_id}")
def api_trips(user_id: str, days: int = Query(35, ge=1, le=366)):
    trips = db.trips_since(user_id, days)
    by_day: dict = {}
    for t in trips:
        d = by_day.setdefault(t["ts"][:10], {"date": t["ts"][:10], "trips": 0, "pm25_ug": 0.0,
                                              "avoided_ug": 0.0, "minutes": 0})
        d["trips"] += 1
        d["minutes"] += t["duration_min"]
        for k in ("pm25_ug", "avoided_ug"):
            d[k] = round(d[k] + (t.get(k) or 0), 2)
    tot = lambda k: round(sum(t.get(k) or 0 for t in trips), 2)
    return {"days": sorted(by_day.values(), key=lambda d: d["date"]),
            "recent": list(reversed(trips[-8:])),
            "totals": {"trips": len(trips), "km": tot("distance_km"), "minutes": int(tot("duration_min")),
                       "pm25_ug": tot("pm25_ug"), "avoided_ug": tot("avoided_ug"),
                       "heat_min": int(tot("heat_min"))}}


@app.get("/api/skin-types")
def api_skin_types():
    return {"skin_types": [{"id": k, **v} for k, v in scoring.SKIN_TYPES.items()]}


@app.get("/api/hotspots")
def get_hotspots(lat: float = 11.6538, lon: float = 78.1554, radius_deg: float = Query(0.3, gt=0, le=2)):
    """Live hazards and relief spots reported by people near you (Community Pulse)."""
    rows = [r for r in db.active_reports(lat - radius_deg, lon - radius_deg, lat + radius_deg, lon + radius_deg)
            if r["kind"] in osm.REPORT_KINDS]
    out = [{**_report_out(r), "km": round(geo.haversine_km(lat, lon, r["lat"], r["lon"]), 1)} for r in rows]
    out.sort(key=lambda r: (r["good"], r["km"]))           # hazards first, nearest first
    return {"note": "Live reports from people nearby. They expire on their own.",
            "hazards": sum(1 for r in out if not r["good"]),
            "relief": sum(1 for r in out if r["good"]), "hotspots": out[:20]}


@app.get("/api/profile/{user_id}")
def api_get_profile(user_id: str):
    return {**db.get_profile(user_id), "today": db.today_stats(user_id),
            "checkin": db.latest_checkin_today(user_id)}


@app.put("/api/profile/{user_id}")
def api_save_profile(user_id: str, profile: Profile):
    return db.save_profile(user_id, profile.model_dump())


@app.post("/api/checkin")
@app.post("/api/user-input")  # backwards-compatible name
def api_checkin(data: CheckIn):
    db.add_checkin(data.user_id, data.fatigue, data.mood, data.heart_rate)
    profile = db.get_profile(data.user_id)
    adj = scoring.checkin_adjustment(data.model_dump(), profile["resting_heart_rate"])
    return {"personal_adjustment": round(adj, 1),
            "message": "Check-in saved. It adjusts your score for the next 12 hours."}


@app.post("/api/ai-chat")
def ai_chat(query: AIQuery):
    if not query.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty")
    snap, profile, _, impact = _context(query.lat, query.lon, query.location, query.user_id)
    fc = scoring.forecast(snap["hourly"], profile["sensitivity"], 24)
    route = {k[:40]: str(v)[:300] for k, v in list((query.route or {}).items())[:12]} or None
    if llm.available():
        try:
            text = llm.ask(query.message, [t.model_dump() for t in query.history], snap, impact, fc, profile, route)
            return {"response": text, "source": "claude", "timestamp": datetime.now().isoformat()}
        except Exception as exc:
            note = (f"\n\n(The AI service didn't answer ({type(exc).__name__}), so this is the basic "
                    "built-in answer from live data.)")
            return {"response": assistant.reply(query.message, snap, impact, fc) + note, "source": "rules",
                    "timestamp": datetime.now().isoformat()}
    return {"response": assistant.reply(query.message, snap, impact, fc), "source": "rules",
            "ai": "off", "timestamp": datetime.now().isoformat()}
