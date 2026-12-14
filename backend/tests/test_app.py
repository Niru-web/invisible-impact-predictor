"""Tests. Network calls are replaced by realistic Open-Meteo / OSRM-shaped responses, so the real
parsing code runs. A key rule is checked throughout: the app never shows invented numbers."""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["IIP_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ.pop("IIP_WAQI_TOKEN", None)

import pytest
from fastapi.testclient import TestClient

import env_data
import geo
import osm
import scoring

OFFSET = 19800                         # IST, seconds


# ─── fake live sources ───────────────────────────────────
WX = {"temp": 36.0, "rh": 40, "feels": 39.0, "uv": 9.0, "wind": 10.0, "wdir": 90, "rain": 10,
      "code": 1, "pm25": 60.0, "pm10": 90.0}


def _hours(off=OFFSET):
    now = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=off)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    return [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(24 * 4)]


def _one(lat, kind, wx, pm_by_lat, off=OFFSET):
    t = _hours(off)
    if kind == "air":
        pm = wx["pm25"] + (lat - 11.6) * 100 if pm_by_lat else wx["pm25"]
        return {"utc_offset_seconds": off, "hourly": {"time": t, "pm2_5": [pm] * len(t), "pm10": [wx["pm10"]] * len(t)},
                "current": {"pm2_5": pm, "pm10": wx["pm10"]}}
    n = len(t)
    return {"utc_offset_seconds": off,
            "hourly": {"time": t, "temperature_2m": [wx["temp"]] * n, "relative_humidity_2m": [wx["rh"]] * n,
                       "apparent_temperature": [wx["feels"]] * n, "uv_index": [wx["uv"]] * n,
                       "wind_speed_10m": [wx["wind"]] * n, "wind_direction_10m": [wx["wdir"]] * n,
                       "precipitation_probability": [wx["rain"]] * n, "precipitation": [0.0] * n,
                       "weather_code": [wx["code"]] * n, "is_day": [1] * n},
            "current": {"time": t[30], "temperature_2m": wx["temp"], "relative_humidity_2m": wx["rh"],
                        "apparent_temperature": wx["feels"], "is_day": 1, "precipitation": 0,
                        "weather_code": wx["code"], "wind_speed_10m": wx["wind"], "wind_direction_10m": wx["wdir"],
                        "uv_index": wx["uv"]},
            "daily": {"time": [t[0][:10], t[24][:10], t[48][:10], t[72][:10]],
                      "weather_code": [wx["code"]] * 4, "temperature_2m_max": [wx["temp"] + 2] * 4,
                      "temperature_2m_min": [wx["temp"] - 8] * 4,
                      "sunrise": [d[:10] + "T06:10" for d in (t[0], t[24], t[48], t[72])],
                      "sunset": [d[:10] + "T17:55" for d in (t[0], t[24], t[48], t[72])],
                      "uv_index_max": [wx["uv"]] * 4, "precipitation_probability_max": [wx["rain"]] * 4,
                      "precipitation_sum": [0.0] * 4}}


REAL_GET_JSON = env_data._get_json


def fake_get_json(wx=None, pm_by_lat=False):
    wx = {**WX, **(wx or {})}

    def get(url, params, timeout=None):
        kind = "air" if "air-quality" in url else "wx"
        lats = [float(x) for x in str(params["latitude"]).split(",")]
        off = 0 if params.get("timezone") == "GMT" else OFFSET          # like the real API
        res = [_one(la, kind, wx, pm_by_lat, off) for la in lats]
        return res if "," in str(params["latitude"]) else res[0]
    return get


def _fake_routes(mode, a, b):
    short = [[a[1], a[0]], [b[1], b[0]]]
    long_ = [[a[1], a[0]], [a[1] + 0.01, a[0] + 0.01], [b[1], b[0]]]
    return [{"geometry": {"coordinates": short}, "distance": 3000, "duration": 2400},
            {"geometry": {"coordinates": long_}, "distance": 6000, "duration": 4800}]


@pytest.fixture()
def live(monkeypatch):
    """Use fake live sources; returns a function to change the weather."""
    def set_wx(wx=None, pm_by_lat=False):
        g = fake_get_json(wx, pm_by_lat)
        monkeypatch.setattr(env_data, "_get_json", g)
        monkeypatch.setattr(geo, "_get_json", g)
        env_data._cache.clear()
        geo._cache.clear()
    set_wx()
    monkeypatch.setattr(geo, "fetch_routes", _fake_routes)
    monkeypatch.setattr(osm, "features_for_route", lambda *a: ([], "ready"))
    return set_wx


@pytest.fixture()
def client(live):
    import main
    return TestClient(main.app)


# ─── scoring ─────────────────────────────────────────────
def test_heat_index_matches_noaa_table():
    assert scoring.heat_index_c(32.2, 70) == pytest.approx(41.1, abs=0.6)   # 90 °F, 70 % → 106 °F
    assert scoring.heat_index_c(24.0, 95) == 24.0


def test_naqi_breakpoints():
    assert scoring.naqi(45, 20) == {"aqi": 75, "category": "Satisfactory", "dominant": "PM2.5"}
    assert scoring.naqi(10, 300)["aqi"] == 250
    assert scoring.naqi(400, 0)["category"] == "Severe"


def test_only_real_factors_are_scored():
    assert set(scoring.BASE_WEIGHTS) == {"uv", "heat", "air"}
    assert not hasattr(scoring, "estimate_noise_crowd")
    imp = scoring.impact_score({"uv_index": 9, "heat_index": 44, "aqi": 120})
    assert set(imp["factors"]) == {"uv", "heat", "air"}
    # old profiles may still contain noise/crowd sliders — they must be ignored, not crash
    assert set(scoring.personal_weights({"noise": 100, "heat": 100})) == {"uv", "heat", "air"}


def test_sensitivity_shifts_weights():
    assert scoring.personal_weights(None) == pytest.approx(scoring.BASE_WEIGHTS)
    hot = {"uv_index": 3, "heat_index": 45, "aqi": 40}
    assert scoring.impact_score(hot, {"heat": 100})["total_score"] > scoring.impact_score(hot)["total_score"]


def test_checkin_adjustment_bounds():
    assert scoring.checkin_adjustment(None) == 0
    assert scoring.checkin_adjustment({"fatigue": 10, "mood": 0, "heart_rate": 200}) == 15


def test_weather_codes():
    assert env_data.describe_weather(0) == ("Clear sky", "☀️")
    assert env_data.describe_weather(0, is_day=False)[1] == "🌙"
    assert env_data.describe_weather(95)[0] == "Thunderstorm"


# ─── live snapshot & dashboard ───────────────────────────
def test_dashboard_is_a_real_weather_report(client):
    d = client.get("/api/impact-score?lat=11.66&lon=78.15").json()
    e = d["environment"]
    assert e["source"] == "live" and e["stale"] is False
    assert e["temperature"] == 36 and e["apparent_temperature"] == 39 and e["condition"] == "Mainly clear"
    assert e["pm25"] == 60 and e["aqi"] == 100 and e["aqi_category"] == "Satisfactory"
    assert "noise_db" not in e and "crowd_density" not in e            # no invented values
    assert len(d["weather"]["hourly"]) == 24 and d["weather"]["daily"][0]["sunrise"] == "06:10"
    assert "routes" not in d                                            # no made-up example routes


def test_no_simulated_data_when_offline(client, monkeypatch):
    def down(*a, **k):
        raise OSError("no internet")
    monkeypatch.setattr(env_data, "_get_json", down)
    env_data._cache.clear()
    r = client.get("/api/impact-score?lat=11.66&lon=78.15")
    assert r.status_code == 503 and "unavailable" in r.json()["detail"]


def test_recent_real_data_shown_as_stale_when_source_drops(client, monkeypatch):
    client.get("/api/impact-score?lat=11.66&lon=78.15")                 # fetch once
    for v in env_data._cache.values():
        v["_ts"] -= env_data.CACHE_TTL + 1                               # make it old
    monkeypatch.setattr(env_data, "_get_json", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    e = client.get("/api/impact-score?lat=11.66&lon=78.15").json()["environment"]
    assert e["stale"] is True and e["temperature"] == 36


def test_forecast_and_alerts(client, live):
    live({"rain": 80, "code": 61})
    d = client.get("/api/impact-score?lat=11.66&lon=78.15").json()
    titles = " ".join(a["title"] for a in d["alerts"])
    assert "Rain likely" in titles and "UV Index 9" in titles
    f = client.get("/api/forecast?lat=11.66&lon=78.15").json()
    assert len(f["hours"]) == 12 and f["hours"][0]["rain_prob"] == 80


def test_profile_changes_score_weights(client):
    client.put("/api/profile/default", json={"sensitivity": {"heat": 100, "uv": 0}})
    w = client.get("/api/impact-score?lat=11.66&lon=78.15").json()["impact"]["weights"]
    assert w["heat"] > 0.4 and w["uv"] < 0.3
    assert set(client.get("/api/profile/default").json()["sensitivity"]) == {"uv", "heat", "air"}


def test_checkin_validation(client):
    assert client.post("/api/checkin", json={"heart_rate": 999}).status_code == 422
    assert client.post("/api/checkin", json={"fatigue": 9, "mood": 2}).json()["personal_adjustment"] > 0


def test_chat_uses_live_numbers_and_never_guesses(client, live):
    ask = lambda q: client.post("/api/ai-chat", json={"message": q, "lat": 11.66, "lon": 78.15}).json()["response"]
    assert "9.0" in ask("how strong is the sun?")
    assert "don't have live noise" in ask("is it noisy?")
    assert "No rain is likely" in ask("will it rain?")
    live({"code": 63, "rain": 90})
    assert "raining" in ask("will it rain?")
    assert client.post("/api/ai-chat", json={"message": "  "}).status_code == 400


def test_parse_hour():
    import assistant
    assert assistant._parse_hour("at 3pm") == 15
    assert assistant._parse_hour("pm2.5 levels") is None


# ─── map: area and routes ────────────────────────────────
def test_area_grid_uses_live_values_per_cell(client, live):
    live(pm_by_lat=True)
    a = client.get("/api/area?s=11.55&w=78.05&n=11.75&e=78.25").json()
    assert a["rows"] == 4 and a["cols"] == 4 and len(a["cells"]) == 16
    pms = sorted({c["pm25"] for c in a["cells"]})
    assert len(pms) == 4                                  # one value per row of latitude
    assert all(c["temperature"] == 36 and c["icon"] for c in a["cells"])
    assert "grid" in a["note"]
    assert client.get("/api/area?s=12&w=78&n=11&e=79").status_code == 400
    g = client.get("/api/impact-grid?lat=11.66&lon=78.15").json()
    assert g["cells"] and "noise" not in str(g)


def test_stations_off_without_token(client, monkeypatch):
    import main
    monkeypatch.setattr(main, "waqi_token", lambda: "")      # independent of a local waqi_token.txt
    s = client.get("/api/stations?s=11&w=78&n=12&e=79").json()
    assert s["available"] is False and "aqicn.org" in s["note"]


def test_haversine_and_sampling():
    assert geo.haversine_km(11.0, 78.0, 12.0, 78.0) == pytest.approx(111.2, abs=0.5)
    segs = geo._sample([[11.0, 78.0 + i * 0.001] for i in range(60)])
    assert 2 <= len(segs) <= 60 and segs[-1]["frac_end"] == pytest.approx(1)


Q = "/api/route-impact?from_lat=11.65&from_lon=78.15&to_lat=11.67&to_lon=78.11"


def test_route_values_are_live_forecast(client):
    r = client.get(Q + "&mode=foot").json()
    route = r["routes"][0]
    seg = route["segments"][0]
    assert seg["temperature"] == 36 and seg["pm25"] == 60 and seg["condition"] == "Mainly clear"
    assert "noise_db" not in seg and "crowd_density" not in seg
    assert route["weather"]["temp"] == [36, 36] and route["weather"]["rain_prob_max"] == 10
    assert 1 <= len(route["checkpoints"]) <= 8 and route["checkpoints"][0]["icon"]
    assert route["recommended"] and route["fastest"]       # shorter = less exposure


def test_trip_exposure_is_calculated_not_invented(client):
    walk = client.get(Q + "&mode=foot").json()["routes"][0]["receipt"]
    # 60 µg/m³ × 1.6 m³/h (EPA moderate activity) × 40 min = 64 µg
    assert walk["pm25_ug"] == pytest.approx(64, abs=0.5)
    # UV 9 × 0.9 SED per UVI-hour × 40 min = 5.4 SED; skin type IV burns at 4.5 SED
    assert walk["uv_pct"] == 120 and walk["heat_min"] == 40
    for k in ("cigarettes", "water_ml", "noise_pct"):
        assert k not in walk
    bike = client.get(Q + "&mode=bike").json()["routes"][0]["receipt"]
    assert bike["pm25_ug"] == pytest.approx(60 * 2.9 * 40 / 60, abs=0.5)
    car = client.get(Q + "&mode=car").json()
    assert car["routes"][0]["receipt"]["pm25_ug"] is None             # depends on windows/AC: not guessed
    assert "windows" in car["note"]


def test_time_machine(client):
    tm = client.get(Q).json()["time_machine"]
    assert len(tm["slots"]) == 25 and tm["slots"][0]["depart_in"] == 0
    assert tm["best"]["cost"] <= tm["now"]["cost"] and tm["slots"][0]["icon"]
    assert client.get(Q + "&mode=plane").status_code == 422


SIGNAL = {"id": "n1", "kind": "signal", "name": "Five Roads", "lat": 11.6600, "lon": 78.1300}
PARK = {"id": "w2", "kind": "park", "name": "Anna Park", "lat": 11.6600, "lon": 78.1450}
ROAD = {"id": "w3", "kind": "major_road", "name": "NH44", "line": [[11.6600, 78.1200], [11.6600, 78.1350]]}


def test_places_are_context_and_never_change_numbers(client, monkeypatch):
    monkeypatch.setattr(geo, "fetch_routes", lambda m, a, b: [{"geometry": {"coordinates":
        [[78.1200, 11.66], [78.1300, 11.66], [78.1450, 11.66], [78.1500, 11.66]]},
        "distance": 3300, "duration": 2700}])
    monkeypatch.setattr(osm, "features_for_route", lambda *a: ([SIGNAL, PARK, ROAD], "ready"))
    route = client.get("/api/route-impact?from_lat=11.66&from_lon=78.12&to_lat=11.66&to_lon=78.15").json()["routes"][0]
    assert {a["kind"] for a in route["along"]} >= {"signal", "park", "major_road"}
    assert {s["pm25"] for s in route["segments"]} == {60}                # same live value everywhere
    assert {s["uv_index"] for s in route["segments"]} == {9}             # park doesn't fake shade
    assert not hasattr(osm, "apply_effects")


def test_segment_effects_and_merge_along():
    hits = osm.segment_effects([[11.6600, 78.1290], [11.6600, 78.1310]], [SIGNAL, PARK, ROAD])
    assert {h["kind"] for h in hits} == {"signal", "major_road"}

    def sh(km, hits, score=30):
        return {"km": km, "seg_km": 0.15, "time": "10:00 AM", "mid": [11.66, 78.13], "score": score, "hits": hits}
    along = geo.merge_along([sh(0.0, [ROAD]), sh(0.15, [ROAD, {**ROAD, "id": "w4"}]), sh(0.3, [ROAD, SIGNAL]),
                             sh(0.45, []), sh(0.6, [PARK], 15), sh(0.75, [{**PARK, "id": "w5", "name": ""}], 15)])
    kinds = [a["kind"] for a in along]
    assert kinds.count("major_road") == 1 and kinds.count("park") == 1


def test_family_mode(client):
    alone, kids = client.get(Q).json(), client.get(Q + "&members=child,asthma").json()
    assert alone["group"] is None and kids["group"]["lead"]["id"] in ("child", "asthma")
    assert kids["routes"][0]["receipt"]["uv_pct"] > alone["routes"][0]["receipt"]["uv_pct"]
    assert client.get(Q + "&members=CHILD!").status_code == 422


def test_route_limits_and_no_road(client, monkeypatch):
    far = "/api/route-impact?from_lat=11.65&from_lon=78.15&to_lat=13.08&to_lon=80.27"   # ~280 km
    assert client.get(far + "&mode=foot").status_code == 400
    assert client.get(far + "&mode=car").status_code == 200
    assert "fly" in client.get("/api/route-impact?from_lat=11.65&from_lon=78.15&to_lat=51.5&to_lon=-0.1&mode=car").json()["detail"]

    def no_road(mode, a, b):
        raise geo.NoRoute("no road")
    monkeypatch.setattr(geo, "fetch_routes", no_road)
    geo._cache.clear()
    sea = client.get("/api/route-impact?from_lat=11.65&from_lon=78.15&to_lat=7.29&to_lon=80.63&mode=car")
    assert sea.status_code == 400 and "sea" in sea.json()["detail"]


def test_worldwide_search_nearby_first(monkeypatch):
    salem_in = {"display_name": "Salem, Tamil Nadu, India", "lat": "11.66", "lon": "78.15", "importance": 0.6}
    salem_us = {"display_name": "Salem, Oregon, United States", "lat": "44.94", "lon": "-123.03", "importance": 0.65}
    london = {"display_name": "London, United Kingdom", "lat": "51.51", "lon": "-0.13", "importance": 0.9}
    shop = {"display_name": "London Curry House, Bengaluru", "lat": "12.97", "lon": "77.60", "importance": 0.1}

    def fake(url, params, timeout=None):
        if params.get("bounded"):
            return [salem_in] if params["q"] == "salem" else [shop]
        return [salem_us, salem_in] if params["q"] == "salem" else [london]
    monkeypatch.setattr(geo, "_get_json", fake)
    geo._cache.clear()
    res = geo.place_search("salem", (12.74, 77.82))
    assert res[0]["name"].startswith("Salem, Tamil") and any("Oregon" in r["name"] for r in res)
    far = geo.place_search("london", (12.74, 77.82))
    assert far[0]["name"].startswith("London, United") and far[1]["name"].startswith("London Curry")


# ─── community, body log, profiles, app files ────────────
def test_reports_are_listed_but_never_change_numbers(client):
    before = client.get(Q).json()["routes"][0]
    rep = client.post("/api/reports", json={"kind": "r_burning", "lat": 11.66, "lon": 78.13}).json()
    assert rep["icon"] == "🔥"
    assert client.post(f"/api/reports/{rep['id']}/confirm").json()["confirms"] == 1
    after = client.get(Q).json()["routes"][0]
    assert after["receipt"]["pm25_ug"] == before["receipt"]["pm25_ug"]
    assert client.post("/api/reports", json={"kind": "r_nope", "lat": 1, "lon": 1}).status_code == 400


def test_reports_rate_limit_gone_and_live_hotspots(client):
    body = {"user_id": "spammer", "kind": "r_dust", "lat": 12.5, "lon": 79.5}
    ids = [client.post("/api/reports", json=body).json()["id"] for _ in range(6)]
    assert client.post("/api/reports", json=body).status_code == 429
    assert client.get("/api/hotspots?lat=12.5&lon=79.5").json()["hazards"] >= 6
    client.post(f"/api/reports/{ids[0]}/gone")
    assert client.post(f"/api/reports/{ids[0]}/gone").json()["hidden"] is True
    left = {r["id"] for r in client.get("/api/reports?lat=12.5&lon=79.5").json()["reports"]}
    assert ids[0] not in left and ids[1] in left


def test_body_log(client):
    trip = {"user_id": "logtest", "dest": "Bus stand", "mode": "foot", "distance_km": 2.1,
            "duration_min": 25, "avg_score": 40, "pm25_ug": 30, "avoided_ug": 12, "uv_pct": 20, "heat_min": 10}
    client.post("/api/trips", json=trip)
    client.post("/api/trips", json={**trip, "mode": "car", "pm25_ug": None, "avoided_ug": None,
                                     "uv_pct": None, "heat_min": None})
    d = client.get("/api/trips/logtest").json()
    assert d["totals"]["trips"] == 2 and d["totals"]["pm25_ug"] == 30 and d["totals"]["heat_min"] == 10
    assert "cigarettes" not in d["totals"]
    assert client.post("/api/trips", json={**trip, "mode": "plane"}).status_code == 422


def test_users_and_app_files(client):
    client.put("/api/profile/asha-x1", json={"name": "Asha"})
    assert any(u["name"] == "Asha" for u in client.get("/api/users").json()["users"])
    assert client.get("/sw.js").status_code == 200
    assert client.get("/static/js/core.js").headers["cache-control"] == "no-cache"
    assert client.get("/api/budget").status_code == 404                # indoor/outdoor budget removed


# ─── risk alerts, history, data transparency ─────────────
def test_risk_alerts_use_official_thresholds_only(client, live):
    r = client.get(Q + "&mode=foot").json()
    route = r["routes"][0]
    types = {a["type"] for a in route["alerts"]}
    # UV 9 (WHO very high) and heat index ~38 °C (NOAA extreme caution); PM2.5 60 = exactly the limit, AQI 100
    assert types == {"uv", "heat"}
    a = route["alerts"][0]
    assert a["from_km"] == 0 and a["to_km"] == route["distance_km"] and a["why"] and a["value"]
    assert r["updated_utc"].endswith("+00:00")
    live({"pm25": 130.0, "uv": 2.0, "temp": 25.0, "feels": 25.0})
    types = {a["type"] for a in client.get(Q + "&mode=foot").json()["routes"][0]["alerts"]}
    assert types == {"air", "pm"}
    live({"pm25": 10.0, "uv": 2.0, "temp": 25.0, "feels": 25.0})
    assert client.get(Q + "&mode=foot").json()["routes"][0]["alerts"] == []


def test_pollution_hot_spot_relative_to_route():
    segs = [{"km": i, "time": "1 PM", "mid": [11.6, 78.1 + i / 100], "pm25": v}
            for i, v in enumerate([20, 20, 20, 50, 52, 20])]
    al = geo.route_alerts(segs, 6.0)
    assert len(al) == 1 and al[0]["type"] == "hot" and (al[0]["from_km"], al[0]["to_km"]) == (3, 5)
    assert al[0]["value"] == "52 µg/m³" and al[0]["lon"] == 78.14


def test_area_has_alerts_and_update_time(client):
    a = client.get("/api/area?s=11.55&w=78.05&n=11.75&e=78.25").json()
    assert len(a["alerts"]) == 16 and all("uv" in x["types"] for x in a["alerts"])
    assert a["box"] == [[11.55, 78.05], [11.75, 78.25]] and a["updated_utc"]


def test_history_is_real_daily_data_only(client, live, monkeypatch):
    env_data._hist_cache.clear()
    h = client.get("/api/history?lat=11.66&lon=78.15&days=30").json()
    today = (datetime.now(timezone.utc) + timedelta(seconds=OFFSET)).strftime("%Y-%m-%d")
    assert h["days"] and all(d["date"] < today for d in h["days"])     # completed days only
    d = h["days"][0]
    assert d["pm25"] == 60 and d["aqi"] == 100 and d["temp_max"] == 38 and h["pm25_mean"] == 60
    assert "model" in h["sources"]["air"]
    env_data._hist_cache.clear()
    def down(*a, **k):
        raise OSError("no internet")
    monkeypatch.setattr(env_data, "_get_json", down)
    assert client.get("/api/history?lat=11.66&lon=78.15").status_code == 503


# ─── route safety analysis ───────────────────────────────
def test_route_safety_verdict_with_reasons(client, live):
    r = client.get(Q + "&mode=foot").json()
    sf = r["routes"][0]["safety"]
    assert sf["level"] == "caution" and sf["headline"] == "Travel with caution"
    assert sf["km"]["caution"] == r["routes"][0]["distance_km"] and sf["km"]["avoid"] == 0
    texts = " ".join(x["text"] for x in sf["reasons"])
    assert "WHO" in texts and "NOAA" in texts and "Air quality within limits" in texts
    sec = r["routes"][0]["sections"]
    assert len(sec) == 1 and {x["key"] for x in sec[0]["reasons"]} == {"uv", "heat"}
    # in a vehicle heat and UV aren't assessed, so the same weather is safe
    car = client.get(Q + "&mode=car").json()["routes"][0]["safety"]
    assert car["level"] == "safe" and any("vehicle" in x["text"] for x in car["reasons"])
    live({"pm25": 130.0})
    sf = client.get(Q + "&mode=car").json()["routes"][0]["safety"]
    assert sf["level"] == "avoid" and sf["headline"] == "Avoid if possible"


def test_missing_data_is_never_counted_as_safe():
    seg = {"km": 0, "time": "1 PM", "mid": [11.6, 78.1], "pm25": None, "aqi": None, "heat_index": 25,
           "uv_index": 1, "precipitation": 0, "rain_prob": 0, "weather_code": 1, "wind_speed": 5,
           "apparent_temperature": 25}
    sec = geo.route_sections([seg], 2.0, "foot")
    assert sec[0]["level"] == "safe" and sec[0]["missing"] == ["Air quality"]
    r = {"sections": sec, "distance_km": 2.0, "weather": {"aqi": None, "pm25": None, "feels": [25, 25],
         "uv_max": 1, "rain_prob_max": 0, "wind_max": 5}}
    a = geo.assess_route(r, "foot")
    assert a["headline"] == "Safe, based on the data available"
    assert any(x["level"] == "unknown" and "Air quality" in x["text"] for x in a["reasons"])


def test_sections_split_safe_and_avoid_parts():
    base = {"time": "1 PM", "mid": [11.6, 78.1], "aqi": 50, "heat_index": 28, "uv_index": 2,
            "precipitation": 0, "rain_prob": 10, "weather_code": 1, "wind_speed": 5, "apparent_temperature": 28}
    segs = [{**base, "km": 0, "pm25": 20}, {**base, "km": 1, "pm25": 20},
            {**base, "km": 2, "pm25": 20, "weather_code": 95}, {**base, "km": 3, "pm25": 20}]
    sec = geo.route_sections(segs, 4.0, "bike")
    assert [(x["level"], x["from_km"], x["to_km"]) for x in sec] == [("safe", 0, 2), ("avoid", 2, 3), ("safe", 3, 4.0)]
    assert sec[1]["reasons"][0]["key"] == "storm"


def test_recommendation_prefers_safer_route_and_explains():
    def R(i, avoid, caution, dur, pm):
        return {"id": i, "duration_min": dur, "distance_km": 5, "safety": {"km": {"avoid": avoid, "caution": caution, "safe": 0}, "headline": "x"},
                "segments": [{"km": 0, "pm25": pm}]}
    rec = geo.recommend([R(0, 2.0, 1.0, 20, 30), R(1, 0, 1.0, 26, 30)])
    assert rec["route"] == 1 and "0 km to avoid vs 2.0 km on Route 1" in rec["text"] and "6 min longer" in rec["text"]
    rec = geo.recommend([R(0, 0, 0, 20, 40), R(1, 0, 0, 22, 25)])
    assert rec["route"] == 1 and "average PM2.5 25" in rec["text"]
    rec = geo.recommend([R(0, 0, 0, 20, 30), R(1, 0, 0, 22, 30)])
    assert rec["route"] == 0 and "fastest" in rec["text"]


def test_via_alternatives_only_keep_real_different_roads(monkeypatch):
    a, b = (11.60, 78.10), (11.70, 78.20)
    straight = {"geometry": {"coordinates": [[78.10 + i / 1000, 11.60 + i / 1000] for i in range(101)]},
                "distance": 15000, "duration": 1000}
    calls = []
    def fake(url, params, timeout=None):
        calls.append(url)
        pts = url.split("/driving/")[1].split(";")
        if len(pts) == 2:
            return {"code": "Ok", "routes": [straight], "waypoints": [{"distance": 5}, {"distance": 5}]}
        vlon, vlat = map(float, pts[1].split(","))
        if vlat > 11.65:          # left side: a genuinely different road, a bit slower
            coords = [[78.10, 11.60 + i / 1000] for i in range(101)] + [[78.10 + i / 1000, 11.70] for i in range(1, 101)]
            return {"code": "Ok", "routes": [{"geometry": {"coordinates": coords}, "distance": 20000, "duration": 1300}],
                    "waypoints": [{"distance": 5}, {"distance": 50}, {"distance": 5}]}
        # right side: an out-and-back detour on the same road
        coords = straight["geometry"]["coordinates"][:60] + straight["geometry"]["coordinates"][60:30:-1] + straight["geometry"]["coordinates"][30:]
        return {"code": "Ok", "routes": [{"geometry": {"coordinates": coords}, "distance": 17000, "duration": 1200}],
                "waypoints": [{"distance": 5}, {"distance": 50}, {"distance": 5}]}
    monkeypatch.setattr(geo, "_get_json", fake)
    routes = geo.fetch_routes("car", a, b)
    assert len(routes) == 2 and routes[1].get("via") and routes[1]["duration"] == 1300
    assert len(calls) == 3


# ─── measured station data ───────────────────────────────
def test_station_token_file_and_off_state(client, tmp_path, monkeypatch):
    import main
    monkeypatch.setattr(main, "TOKEN_FILE", str(tmp_path / "t.txt"))
    assert main.waqi_token() == "" and client.get("/api/stations?s=11&w=78&n=12&e=79").json()["available"] is False
    (tmp_path / "t.txt").write_text("# comment\n\n  abc123  \n", encoding="utf-8")
    assert main.waqi_token() == "abc123"
    r = client.get(Q + "&mode=foot").json()
    assert r["stations"]["status"] in ("on", "error")       # the token is fake, so the call can't succeed here


def test_measured_station_upgrades_safety_and_is_explained(client, monkeypatch):
    import main
    monkeypatch.setattr(main, "fetch_stations", lambda *a: [
        {"lat": 11.668, "lon": 78.12, "aqi": 175, "category": "Unhealthy", "name": "Salem - CPCB", "time": "2026-11-28 20:00"}])
    r = client.get(Q + "&mode=car").json()                    # car: only air/rain/storm/wind assessed
    route = r["routes"][0]
    assert r["stations"]["status"] == "on" and r["stations"]["count"] == 1
    assert route["safety"]["level"] == "caution"
    keys = {x["key"] for sec in route["sections"] for x in sec["reasons"]}
    assert "station" in keys
    assert any("Salem - CPCB" in x["text"] for sec in route["sections"] for x in sec["reasons"])
    assert any(sg.get("station") for sg in route["segments"])
    monkeypatch.setattr(main, "fetch_stations", lambda *a: [
        {"lat": 11.668, "lon": 78.12, "aqi": 40, "category": "Good", "name": "Salem - CPCB", "time": ""}])
    sf = client.get(Q + "&mode=car").json()["routes"][0]["safety"]
    assert sf["level"] == "safe" and any("confirm acceptable" in x["text"] for x in sf["reasons"])
    monkeypatch.setattr(main, "fetch_stations", lambda *a: None)
    r = client.get(Q + "&mode=car").json()
    assert r["stations"]["status"] == "off" and "waqi_token.txt" in r["stations"]["note"]


# ─── accuracy check ──────────────────────────────────────
def test_us_aqi_conversion_matches_epa_2024():
    import validation
    assert validation.us_aqi_pm25(9.0) == 50 and validation.us_aqi_pm25(35.4) == 100
    assert validation.us_aqi_pm25(55.4) == 150 and validation.us_aqi_pm25(0) == 0
    assert validation.us_aqi_pm25(20.0) == 71        # (100-51)/(35.4-9.1)*(20-9.1)+51 = 71.3
    assert validation.us_cat(120) == "Unhealthy for sensitive groups"


def test_validation_samples_and_reports(client, monkeypatch):
    import main, validation
    now = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=OFFSET)
    t = now.strftime("%Y-%m-%d %H:00:00")
    def fake(url, params, timeout=None):
        if "waqi" in url:
            return {"status": "ok", "data": {"idx": 7, "city": {"name": "Salem - TNPCB", "geo": [11.66, 78.15]},
                    "iaqi": {"pm25": {"v": 80}}, "time": {"s": t}}}
        hours = [(now - timedelta(hours=h)).strftime("%Y-%m-%dT%H:00") for h in range(3)]
        return {"utc_offset_seconds": OFFSET, "hourly": {"time": hours, "pm2_5": [20.0, 30.0, 40.0]}}
    monkeypatch.setattr(validation, "_get_json", fake)
    monkeypatch.setattr(main, "waqi_token", lambda: "tok")
    r = client.post("/api/validation/sample?lat=11.66&lon=78.15").json()
    assert r["ok"] and r["station_aqi"] == 80 and r["model_aqi"] == 71
    assert client.post("/api/validation/sample?lat=11.66&lon=78.15").json().get("duplicate")
    rep = client.get("/api/validation?days=7").json()
    assert rep["n"] >= 1 and rep["token"] and "Salem - TNPCB" in rep["stations"]
    assert rep["mae"] == 9 and rep["bias"] == -9 and rep["same_category_pct"] == 100
    # old readings are not used
    old = (now - timedelta(hours=5)).strftime("%Y-%m-%d %H:00:00")
    monkeypatch.setattr(validation, "_get_json", lambda url, params, timeout=None: {"status": "ok", "data": {
        "idx": 8, "city": {"name": "X", "geo": [1, 2]}, "iaqi": {"pm25": {"v": 50}}, "time": {"s": old}}}
        if "waqi" in url else fake(url, params))
    assert client.post("/api/validation/sample?lat=1&lon=2").json()["ok"] is False
    monkeypatch.setattr(main, "waqi_token", lambda: "")
    assert client.post("/api/validation/sample?lat=1&lon=2").status_code == 400


# ─── train & flight ──────────────────────────────────────
import travel


def _enc(coords, precision=7):
    """Encode a polyline (reference implementation) to test the decoder."""
    out, plat, plon, f = [], 0, 0, 10 ** precision
    for la, lo in coords:
        for v, prev in ((round(la * f), plat), (round(lo * f), plon)):
            d = v - prev
            d = ~(d << 1) if d < 0 else d << 1
            while d >= 0x20:
                out.append(chr((0x20 | (d & 0x1F)) + 63))
                d >>= 5
            out.append(chr(d + 63))
        plat, plon = round(la * f), round(lo * f)
    return "".join(out)


def test_polyline_and_great_circle():
    pts = [[11.66431, 78.14601], [12.0, 79.5], [13.08268, 80.27072]]
    assert travel.decode_polyline(_enc(pts)) == pts
    arc = travel.great_circle((12.99, 80.17), (28.556, 77.095), 32)
    assert arc[0] == [12.99, 80.17] and arc[-1] == [28.556, 77.095] and len(arc) == 33


def test_nearest_airports_only_scheduled_service():
    aps = travel.nearest_airports(11.6643, 78.1460)
    assert aps and all(a["km"] <= travel.AIRPORT_RADIUS_KM for a in aps)
    assert aps[0]["iata"] in ("TRZ", "CJB") and aps[0]["size"] in ("large", "medium")
    assert travel.nearest_airports(-60.0, -150.0) == []          # open ocean: none, not invented


def test_flights_without_key_show_no_flights(client, live, monkeypatch):
    monkeypatch.setattr(travel, "aviation_key", lambda: "")
    travel._mem.clear()
    d = client.get("/api/flights?from_lat=11.6643&from_lon=78.146&to_lat=28.6139&to_lon=77.209").json()
    assert d["flight_status"] == "off" and d["flights"] == [] and "No flights are guessed" in d["note"]
    assert d["dep"]["iata"] != d["arr"]["iata"] and d["air_km"] > 1500
    assert d["conditions"]["dep"]["available"] and "level" in d["conditions"]["dep"]
    same = client.get("/api/flights?from_lat=11.66&from_lon=78.14&to_lat=11.70&to_lon=78.10").json()
    assert "same airport" in same["note"] and "arc" not in same


def test_flights_with_key_list_real_flights_only(client, live, monkeypatch):
    monkeypatch.setattr(travel, "aviation_key", lambda: "k")
    travel._mem.clear()
    real = lambda url, params, timeout=None: {"data": [
        {"flight_date": "2026-11-29", "flight_status": "scheduled", "airline": {"name": "IndiGo"},
         "flight": {"iata": "6E2041", "codeshared": None},
         "departure": {"scheduled": "2026-11-29T06:05:00+00:00", "terminal": "1"},
         "arrival": {"scheduled": "2026-11-29T09:10:00+00:00"}},
        {"flight_date": "2026-11-29", "flight_status": "scheduled", "airline": {"name": "Other"},
         "flight": {"iata": "XX1", "codeshared": {"flight_iata": "6e2041"}},
         "departure": {"scheduled": "2026-11-29T06:05:00+00:00"}, "arrival": {"scheduled": "2026-11-29T09:10:00+00:00"}}]}
    monkeypatch.setattr(travel, "_get_json", real)
    d = client.get("/api/flights?from_lat=11.6643&from_lon=78.146&to_lat=28.6139&to_lon=77.209").json()
    assert d["flight_status"] == "on" and [f["flight"] for f in d["flights"]] == ["6E2041"]   # codeshare dropped
    assert d["flights"][0]["dep_time"] == "6:05 AM"


def test_train_uses_real_timetable_or_says_none(client, live, monkeypatch):
    monkeypatch.setattr(travel, "nearby_stations", lambda pts: ([[{"name": "Salem Junction", "code": "SA",
        "lat": 11.67, "lon": 78.11, "km": 3.2}], [{"name": "Chennai Central", "code": "MAS", "lat": 13.08,
        "lon": 80.27, "km": 0.5}]], "ready"))
    plan = {"itineraries": [{"duration": 21600, "transfers": 0, "startTime": "2026-11-29T10:00:00Z",
        "endTime": "2026-11-29T16:00:00Z", "legs": [
            {"mode": "WALK", "duration": 600, "from": {"name": "START", "lat": 11.66, "lon": 78.14},
             "to": {"name": "SALEM JN", "lat": 11.67, "lon": 78.11, "tz": "Asia/Kolkata"}},
            {"mode": "REGIONAL_RAIL", "duration": 20400, "displayName": "12244", "agencyName": "Indian Railways",
             "from": {"name": "SALEM JN", "lat": 11.67, "lon": 78.11, "tz": "Asia/Kolkata", "departure": "2026-11-29T10:10:00Z"},
             "to": {"name": "MGR CENTRAL", "lat": 13.08, "lon": 80.27, "tz": "Asia/Kolkata", "arrival": "2026-11-29T15:50:00Z"},
             "legGeometry": {"points": _enc([[11.67, 78.11], [13.08, 80.27]]), "precision": 7}}]}]}
    travel._mem.clear()
    monkeypatch.setattr(travel, "_get_json", lambda url, params, timeout=None: plan)
    d = client.get("/api/train?from_lat=11.66&from_lon=78.14&to_lat=13.08&to_lon=80.27").json()
    assert d["timetable"] == "found" and len(d["itineraries"]) == 1
    it = d["itineraries"][0]
    assert it["first_station"]["at"]["time"] == "3:40 PM"          # 10:10 UTC shown in IST
    assert it["legs"][1]["name"] == "12244" and it["legs"][1]["coords"] == [[11.67, 78.11], [13.08, 80.27]]
    assert "scheduled times" in d["note"] and d["links"]
    monkeypatch.setattr(travel, "_get_json", lambda url, params, timeout=None: {"itineraries": []})
    d = client.get("/api/train?from_lat=11.66&from_lon=78.14&to_lat=13.08&to_lon=80.27").json()
    assert d["timetable"] == "none" and d["itineraries"] == [] and d["stations"]["from"][0]["code"] == "SA"
    assert d["station_conditions"]["board"]["available"]
    def down(*a, **k): raise OSError("offline")
    monkeypatch.setattr(travel, "_get_json", down)
    d = client.get("/api/train?from_lat=11.66&from_lon=78.14&to_lat=13.08&to_lon=80.27").json()
    assert d["timetable"] == "error" and d["itineraries"] == []


def test_places_layer_endpoint(client, monkeypatch):
    monkeypatch.setattr(osm, "features_near", lambda lat, lon: ([
        {"id": "n1", "kind": "park", "name": "Anna Park", "lat": 11.665, "lon": 78.15},
        {"id": "w2", "kind": "major_road", "name": "NH44", "line": [[11.6, 78.1], [11.7, 78.2]]}], "ready"))
    d = client.get("/api/places?lat=11.66&lon=78.14").json()
    assert d["status"] == "ready" and [p["name"] for p in d["places"]] == ["Anna Park"]
    assert d["places"][0]["icon"] == "🌳" and d["places"][0]["good"] is True


# ─── fires & radar ───────────────────────────────────────
import fires


def test_fires_are_real_detections_in_box_only(client, monkeypatch):
    now = datetime.now(timezone.utc)
    csv_text = ("latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight\n"
                f"11.70,78.20,330,0.4,0.4,{now:%Y-%m-%d},{now:%H%M},N20,nominal,2.0NRT,290,12.5,D\n"
                f"11.71,78.21,310,0.4,0.4,{now:%Y-%m-%d},{now:%H%M},N20,low,2.0NRT,290,3.0,D\n"      # low confidence: dropped
                f"28.60,77.20,340,0.4,0.4,{now:%Y-%m-%d},{now:%H%M},N20,high,2.0NRT,290,40.0,D\n")   # outside the box
    def dl(url, timeout=60):
        if "J2_" in url:
            raise OSError("one satellite file missing")          # the other file is still used
        return csv_text
    monkeypatch.setattr(fires, "_download", dl)
    fires._fires.update(rows=None, fetched=0.0, files=[])
    d = client.get("/api/fires?s=11.5&w=78&n=11.9&e=78.4").json()
    assert d["count"] == 1 and "NOAA-21" not in d["source"]
    assert d["count"] == 1 and d["fires"][0]["frp"] == 12.5 and d["fires"][0]["hours_ago"] < 1
    assert "NASA FIRMS" in d["source"] and "never change" in d["note"]


def test_fires_unavailable_says_so(client, monkeypatch):
    def down(url, timeout=60): raise OSError("offline")
    monkeypatch.setattr(fires, "_download", down)
    fires._fires.update(rows=None, fetched=0.0, files=[])
    r = client.get("/api/fires?s=11.5&w=78&n=11.9&e=78.4")
    assert r.status_code == 503 and "No fires are shown" in r.json()["detail"]


def test_radar_frames(client, monkeypatch):
    import json
    monkeypatch.setattr(fires, "_download", lambda url, timeout=60: json.dumps(
        {"host": "https://tilecache.rainviewer.com", "radar": {"past": [{"time": 1, "path": "/v2/radar/a"}]}}))
    fires._radar.update(data=None, fetched=0.0)
    d = client.get("/api/radar").json()
    assert d["host"].startswith("https://") and d["frames"][0]["path"] == "/v2/radar/a"


def test_best_time_to_leave_uses_official_limits():
    now = datetime(2026, 11, 29, 9, 10)
    def cond(rain):
        return {"aqi": 60, "pm25": 30, "heat_index": 28, "uv_index": 4, "precipitation": 8.0 if rain else 0,
                "rain_prob": 90 if rain else 5, "weather_code": 63 if rain else 1, "wind_speed": 10}
    ser = {env_data._hour_key(now.replace(minute=0) + timedelta(hours=h)): cond(h < 3) for h in range(0, 16)}
    routes = [{"distance": 10000, "duration": 1800}]
    prepared = [[{"frac_start": 0, "frac_end": 1, "series": ser}]]
    b = geo.best_times(routes, prepared, now, "foot")
    assert b["now"]["level"] == "avoid" and not b["now_is_best"]
    assert b["best"]["level"] == "safe" and b["best"]["label"] == "12:00 PM"      # first dry hour, on the half hour
    assert "Best time to leave: 12:00 PM" in b["text"] and "Leaving now: 10.0 km to avoid" in b["text"]
    dry = {k: cond(False) for k in ser}
    b = geo.best_times(routes, [[{"frac_start": 0, "frac_end": 1, "series": dry}]], now, "foot")
    assert b["now_is_best"] and b["text"].startswith("Now is a good time")


def test_phone_link_uses_public_url_when_deployed(client, monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://iip-demo.onrender.com/")
    d = client.get("/api/lan").json()
    assert d["urls"] == ["https://iip-demo.onrender.com"] and d["public"] and "<svg" in d["qr_svg"]
    monkeypatch.delenv("RENDER_EXTERNAL_URL")
    assert not client.get("/api/lan").json().get("public")


def test_token_from_env_is_cleaned(monkeypatch):
    import main
    monkeypatch.setenv("IIP_WAQI_TOKEN", ' "https://api.waqi.info/feed/here/?token=abc123" ')
    assert main.waqi_token() == "abc123"
    monkeypatch.setenv("IIP_WAQI_TOKEN", "'abc123'\n")
    assert main.waqi_token() == "abc123"


# ─── AI assistant (Claude) ───────────────────────────────
import llm


def test_chat_without_key_uses_rules_and_says_so(client, monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: False)
    d = client.post("/api/ai-chat", json={"message": "what is photosynthesis?", "lat": 11.66, "lon": 78.15}).json()
    assert d["source"] == "rules" and d["ai"] == "off" and d["response"]


def test_chat_with_claude_gets_live_data_history_and_route(client, monkeypatch):
    seen = {}
    def fake_ask(message, history, snap, impact, fc, profile, route):
        seen.update(message=message, history=history, route=route,
                    live=llm.live_block(snap, impact, fc, profile, route))
        return "Photosynthesis is how plants turn light into sugar."
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "ask", fake_ask)
    d = client.post("/api/ai-chat", json={"message": "what is photosynthesis?", "lat": 11.66, "lon": 78.15,
        "history": [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "Hello!"}],
        "route": {"destination": "Erode", "verdict": "Safe to travel"}}).json()
    assert d["source"] == "claude" and d["response"].startswith("Photosynthesis")
    assert seen["history"][1]["text"] == "Hello!" and seen["route"]["verdict"] == "Safe to travel"
    assert "LIVE DATA" in seen["live"] and "PM2.5 60.0" in seen["live"] and "Erode" in seen["live"]


def test_chat_falls_back_when_ai_fails(client, monkeypatch):
    def broken(*a, **k): raise ConnectionError("down")
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "ask", broken)
    d = client.post("/api/ai-chat", json={"message": "uv now?", "lat": 11.66, "lon": 78.15}).json()
    assert d["source"] == "rules" and "AI service didn't answer" in d["response"]


def test_where_names_gps_position(client, monkeypatch):
    import geo
    monkeypatch.setattr(geo, "_get_json", lambda url, params: {"address": {"suburb": "Hasthampatti", "city": "Salem"}})
    geo_cache = getattr(geo, "_mem", None)
    if hasattr(geo_cache, "clear"): geo_cache.clear()
    r = client.get("/api/where?lat=11.66&lon=78.15")
    assert r.status_code == 200 and r.json()["name"] == "Hasthampatti, Salem"


def test_where_without_network_returns_none(client, monkeypatch):
    import geo
    def boom(url, params): raise OSError("offline")
    monkeypatch.setattr(geo, "_get_json", boom)
    r = client.get("/api/where?lat=1.234&lon=5.678")
    assert r.status_code == 200 and r.json()["name"] is None



def _rate_limited(monkeypatch):
    """Open-Meteo answers 429 to the server (shared-IP daily limit), like on Render."""
    import io, urllib.error, urllib.request
    def urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {},
                                     io.BytesIO(b'{"reason":"Daily API request limit exceeded"}'))
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(env_data, "_get_json", REAL_GET_JSON)
    monkeypatch.setattr(geo, "_get_json", REAL_GET_JSON)
    monkeypatch.setattr(env_data, "_om_blocked_until", 0.0)
    env_data._relay.clear()


def test_rate_limited_server_gets_weather_through_browser(client, monkeypatch):
    from urllib.parse import parse_qsl, urlsplit
    _rate_limited(monkeypatch)
    browser = fake_get_json()                      # what Open-Meteo gives the visitor's browser
    h = {"X-IIP-Client": "test-browser"}
    for _ in range(6):                             # the same loop the frontend runs
        r = client.get("/api/environment?lat=11.66&lon=78.15", headers=h)
        if r.status_code != 503:
            break
        urls = r.json()["fetch"]
        assert urls and all("open-meteo.com" in u for u in urls)
        items = []
        for u in urls:
            q = dict(parse_qsl(urlsplit(u).query))
            items.append({"url": u, "data": {"latitude": float(q["latitude"]), "longitude": float(q["longitude"]),
                                             **browser(u.split("?")[0], q)}})
        assert client.post("/api/relay", json=items, headers=h).json()["stored"] == len(items)
    assert r.status_code == 200 and r.json()["temperature"] is not None


def test_rate_limited_without_browser_says_unavailable(client, monkeypatch):
    _rate_limited(monkeypatch)
    r = client.get("/api/environment?lat=11.66&lon=78.15")
    assert r.status_code == 503 and "fetch" not in r.json() and "429" in r.json()["reason"]


def test_relay_accepts_only_open_meteo_data(client):
    h = {"X-IIP-Client": "x"}
    bad = client.post("/api/relay", json=[{"url": "https://evil.example/v1/forecast?latitude=1", "data": {"latitude": 1, "longitude": 1, "hourly": {}}}], headers=h)
    junk = client.post("/api/relay", json=[{"url": "https://api.open-meteo.com/v1/forecast?x=1", "data": {"hello": 1}}], headers=h)
    assert bad.status_code == 400 and junk.status_code == 400


def test_walking_router_down_falls_back_to_valhalla(monkeypatch):
    import urllib.error
    calls = []

    def fake(url, params, timeout=None):
        calls.append(url)
        if "routing.openstreetmap.de" in url:
            raise urllib.error.HTTPError(url, 502, "Bad Gateway", {}, None)
        assert '"costing":"pedestrian"' in params["json"]
        return {"code": "Ok", "routes": [{"distance": 1000, "duration": 700}]}

    monkeypatch.setattr(geo, "_get_json", fake)
    monkeypatch.setattr(geo.time, "sleep", lambda s: None)
    d = geo._osrm("routed-foot", [(13.08, 80.27), (13.05, 80.28)], True, 5)
    assert d["code"] == "Ok" and calls[-1] == geo.VALHALLA_URL
