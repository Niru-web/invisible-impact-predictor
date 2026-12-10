# 🌿 Invisible Impact Predictor

Your personal environmental-health GPS: live weather and air quality where you are, and **along and
around any route you plan**, from real forecast sources. It never shows made-up numbers.

![Python](https://img.shields.io/badge/Python-3.9+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Leaflet](https://img.shields.io/badge/Leaflet-199900?logo=leaflet&logoColor=white)
![Tests](https://github.com/Niru-web/invisible-impact-predictor/actions/workflows/tests.yml/badge.svg)
![License](https://img.shields.io/badge/license-MIT-blue)

| Dashboard | Route safety analysis |
|---|---|
| ![Dashboard](docs/screenshots/1-dashboard.png) | ![Route analysis](docs/screenshots/2-route-analysis.png) |

<details>
<summary>More screenshots</summary>

| Train | Flight | Architecture |
|---|---|---|
| ![Train](docs/screenshots/3-train.png) | ![Flight](docs/screenshots/4-flight.png) | ![Architecture](docs/screenshots/6-architecture.png) |

</details>

## Quick Start

### Windows
Double-click `run.bat`

### Mac / Linux
```bash
chmod +x run.sh
./run.sh
```

Then open: **http://localhost:8000**

## Manual Start

```bash
cd backend
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

## Data: real sources only

| What | Source |
|------|--------|
| Temperature, feels-like, humidity, wind, rain chance, sky condition, UV, sunrise/sunset | [Open-Meteo](https://open-meteo.com) forecast (national weather-service models, ~2–11 km grid; free, no key) |
| PM2.5 / PM10 | CAMS air-quality forecast via Open-Meteo (a model with a ~10–45 km grid, not a street sensor) |
| Air Quality Index | Converted to **India NAQI** (CPCB breakpoints, 24-h averages) |
| Heat index | NOAA Rothfusz formula from temperature + humidity |
| Measured station AQI (optional) | Official monitoring stations via [aqicn.org](https://aqicn.org). Paste a free token (aqicn.org/data-platform/token) into `backend/waqi_token.txt`; no restart needed. Stations within 3 km of a stretch are used in the safety analysis: measured US AQI > 150 = Caution, > 200 = Avoid |
| Routes, places, search | OSRM (routing.openstreetmap.de), OpenStreetMap Overpass, Nominatim |

**Honesty rules built into the app:**
- **No simulated data.** If the live source can't be reached, the app says "Live data unavailable".
  If a real snapshot from the last 3 hours exists, it is shown and clearly marked "Last known data".
- **No estimated noise or crowd numbers.** No public live feed exists, so they are not shown or scored.
- **Places don't change numbers.** Main roads, signals, markets, parks and so on are shown as context
  along the route. They never alter the measured values.
- **Community reports are reports.** They are shown on the map and in lists, and never change the data.
- **Resolution is stated.** Model grids are a few km wide, so neighbouring streets often share a value.
  The map says so rather than inventing street-level detail.

Data is cached for 10 minutes per location so every screen shows the same numbers.

## How the impact score works

A single 0–100 index built **only from live data**:
1. Each factor is scored 0–100: UV index / 11, heat index 27 → 54 °C (NOAA bands), NAQI / 300.
2. Base weights: heat 40 %, UV 30 %, air 30 %.
3. Your sensitivity profile scales each weight 0.5×–1.5× (then re-normalised).
4. An optional check-in (fatigue, mood, heart rate) adds −10 … +15 for the next 12 hours.

## Dashboard: a normal weather app

- **Current weather:** temperature, feels-like, condition, today's high/low, humidity, wind (speed and direction),
  rain chance, sunrise/sunset.
- **Next 12 hours** and **3-day forecast**.
- **Air quality** (NAQI, PM2.5, PM10), **UV** (now and today's peak), **heat index**, **wind**.
- **Alerts** from live values: high UV, heat stress, poor air, rain likely, risk rising.
- **📢 Live Near You:** community reports nearby.

## Live Map 🗺️ — route safety analysis

Search a destination and the app analyses **the whole route from start to destination**, point by point,
with the live forecast for the time you reach each point.

- **🛡️ Safe / Caution / Avoid sections:** the route line is coloured by section. Stretches to avoid get a pulsing
  red outline. Each section is rated **only with official limits**:

  | Factor | Caution | Avoid | Scale |
  |---|---|---|---|
  | Air quality | NAQI > 100 | NAQI > 200 | CPCB |
  | PM2.5 | > 60 µg/m³ | > 120 µg/m³ | India NAAQS 24-h limit |
  | Heat index (walk/cycle) | ≥ 32 °C | ≥ 41 °C | NOAA |
  | UV (walk/cycle) | ≥ 8 | ≥ 11 | WHO |
  | Rain | ≥ 2.5 mm/h or ≥ 70 % chance | ≥ 7.6 mm/h | rain intensity |
  | Thunderstorm | — | WMO code 95+ | WMO |
  | Wind | ≥ 39 km/h | ≥ 62 km/h | Beaufort |
  | Pollution hot spot | PM2.5 ≥ 1.5 × route median and ≥ 35 | — | relative |

  A factor with no live data is listed as **not assessed**. It is never counted as safe.
- **Overall verdict:** "Safe to travel", "Travel with caution" or "Avoid if possible", with km and % in each
  class and **reasons** built from the numbers (what, where, when, peak value), including what is fine.
- **Recommendation:** which route is safer and why ("0 km to avoid vs 3.2 km on Route 2; 4 min longer").
  A difference only counts if it is meaningful (≥ 0.5 km and ≥ 10 % of the route, or ≥ 2 µg/m³ PM2.5).
  If routes are about the same, it says so and picks the fastest.
- **Compare routes:** a table with verdict, km to avoid, km needing caution, time, distance, average PM2.5, highest AQI,
  feels-like, rain, UV, wind and PM2.5 breathed. Only clearly better values are marked.
- **Real alternative routes:** when the router returns only one route, the app asks it for real roads passing
  left and right of the straight line. It keeps only ones that are mostly on different roads, have no out-and-back
  detours, and take at most 1.5 × the fastest time.
- **Section by section:** tap a section to zoom to it. The journey chart and ▶ play show each point's live values and reasons.
- The map stays clean: weather stops, places, stations and the surrounding heatmap are optional layers (off once a route is shown).

- **🌈 Surrounding heatmap (optional layer):** a continuous colour overlay over the route **and** the area around it, built
  from a grid of up to 9 × 9 live data points. Colours use the official bands (India NAQI, NOAA heat index,
  WHO UV) and blend between points (bilinear interpolation). The real data points are shown as small dots.
  Tapping anywhere shows the **actual values of the nearest data point**, never an interpolated number.
- **Show:** 🌫️ PM2.5 · 🎯 Impact · 🌡️ Feels like · ☔ Rain chance · ☀️ UV · 💨 Wind. The heatmap and route both change.
- **⚠️ Risk alerts:** stretches of the route and areas around it where a live value crosses an **official
  threshold**: NAQI > 100 (CPCB), PM2.5 > 60 µg/m³ (India NAAQS 24-h limit), heat index ≥ 32 °C (NOAA),
  UV ≥ 8 (WHO), rain ≥ 70 % / ≥ 4 mm, thunderstorm (WMO code 95+), wind ≥ 50 km/h, plus **pollution hot spots**
  (PM2.5 ≥ 1.5 × the route's median and ≥ 35). They're drawn as pulsing red outlines and listed above the map.
- **🌦️ Weather on the way:** up to 8 stops along the route with the sky, temperature and rain chance at the time you'll pass.
- **📡 Monitoring stations:** measured AQI markers, if a WAQI token is set.
- **⚖️ Compare routes:** one table with travel time, distance, average PM2.5, highest AQI, hottest feels-like,
  rain, UV, wind, risk alerts, high-impact share and PM2.5 breathed. The best value in each row is marked.
- **📈 Historical trends:** for any point, the past 7 / 30 / 90 days of daily PM2.5 (NAQI colours, with the
  60 µg/m³ national limit line) and max/min temperature, plus days with AQI > 100, the 7-day trend and total rain.
  Days with incomplete data are left blank, not filled in.
- **ℹ️ Data sources & accuracy:** each indicator's source, resolution, update frequency, confidence and
  limitations, plus "Updated hh:mm (x min ago)" under the map and in every popup.
- **Route:** real routes (walk ≤ 100 km, cycle ≤ 300 km, vehicle ≤ 3,000 km). Each stretch uses the forecast
  for the hour you'd pass it. Tap any stretch for its full live readings.
- **Places along the route** (signals, markets, bus stands, industry, parks, water, reports) are pins on the map,
  with a one-line summary and a printable 📄 Report.
- **🧾 Trip exposure** (walking and cycling), *calculated* from the live forecast with published constants,
  each line showing its formula:
  - PM2.5 breathed in = PM2.5 along the way × breathing rate (US EPA Exposure Factors Handbook:
    1.6 m³/h walking, 2.9 m³/h cycling) × time.
  - Sun dose in SED (1 UV-index hour = 0.9 SED), as a % of the burn dose for your skin type.
  - Minutes with heat index ≥ 32 °C (NOAA "extreme caution").
  - In a vehicle these are not calculated, because they depend on windows and AC. Outdoor values are shown instead.
- **⏰ Departure Time Machine:** the same trip for every 30-minute departure in the next 12 hours,
  with the weather at each time.
- **👪 Family mode, 🔊 voice guide** (English, Hindi, Tamil, with on-screen captions), **🧭 live GPS guidance**.

## AI Assistant 🤖

With an Anthropic API key, the **Assistant** tab answers any question with Claude (`claude-opus-5-5`), given the live
conditions for your place, the 24-hour forecast, your sensitivity profile and the route on screen, so answers about
"here and now" use the app's real numbers. Without a key (or if the API is unreachable) it falls back to the built-in
rule-based assistant and labels the answer as basic.

- Local: paste the key into `backend/anthropic_key.txt` (git-ignored) and run `python -m pip install -r backend/requirements.txt`.
- Online: add `ANTHROPIC_API_KEY` in Render → Environment.

## Best time to leave ⏱

In the **Analysis** tab, every departure time in the next 12 hours (every 30 min) is rated with the same official
limits as the route itself, using the forecast for when you'd pass each stretch. The app suggests the time with the least
distance to avoid, then the least needing caution, then the cleanest air. It says "now is a good time" unless waiting is
meaningfully better (a different rating, or at least 5 µg/m³ less PM2.5). Tap any bar to plan for that time.

## Rain radar 🌧️ and fires 🔥

In **🗂️ Layers** on the map:
- **🌧️ Rain radar (live):** real radar images from the last ~2 hours, animated ([RainViewer](https://www.rainviewer.com/api.html), no key).
  Blank means no rain seen, or no radar covers the area.
- **🔥 Fires (NASA satellite, 24 h):** hot spots seen by the VIIRS sensors on NOAA-20 / NOAA-21
  ([NASA FIRMS](https://firms.modaps.eosdis.nasa.gov) public files, no key).

Every road route is checked automatically. The analysis says whether any fire was seen within 10 km in the last
24 hours, and whether it is **upwind** (the forecast wind blows from the fire toward the road, so smoke may drift over it).
Smoke itself isn't measured, so fires never change the Safe / Caution / Avoid rating.

For trains, the app compares conditions where you board and get off and marks the **🌿 Healthiest** and **⚡ Fastest**
train. If the trains are about the same, it says so.

## Train 🚆 and Flight ✈️

Pick **🚆 Train** or **✈️ Flight** above the search box (places more than 3,000 km away switch to Flight).

| | Data | Source |
|---|---|---|
| 🚆 Train times | Real scheduled connections, with train numbers, changes, platforms and the real rail line on the map | [Transitous](https://transitous.org) (open GTFS timetables, including Indian Railways) |
| 🚉 Stations | Nearest railway stations with official station codes (e.g. SA, MAS) | OpenStreetMap |
| ✈️ Airports | Nearest airports with scheduled passenger flights, which you can switch | OurAirports (public domain, `backend/airports.csv`) |
| ✈️ Flights | Today's real flights, times, terminal, status | AviationStack, **only if a free key** is in `backend/aviationstack_key.txt` |
| Conditions | Weather + air quality where you board and get off, rated Safe / Caution / Avoid | Open-Meteo + CAMS, same official limits |

Train times are scheduled times (no live delays). If no open timetable covers a trip, or no flight key is set,
the app says so and shows no times. It never guesses. For India it links to NTES / IRCTC.

## For reviews and demos

- **📱 Open on your phone:** `run.bat` makes the app reachable on your Wi-Fi. Go to Profile → "Open on your phone"
  and scan the QR code. Allow Python through Windows Firewall when asked. Phone GPS needs HTTPS, so on the local
  network search your start place; the online version has HTTPS.
- **📊 Accuracy check:** with a WAQI token, the forecast is compared every hour with the nearest official monitoring
  station (both on the US EPA AQI scale). Profile shows the average error, bias and % same category, with a chart.
- **💾 Saved trips (offline):** "Save for offline" keeps a route analysis on the device. Opening it shows a clear
  "📼 Saved trip — not live" banner with the time it was saved. Map tiles you've viewed are cached for offline use.
- **🔗 Links:** `http://localhost:8000/#map?to=11.341,77.717&name=Erode&mode=car` opens the map with that trip planned.
- **🌐 Online:** see `DEPLOY.md` (Docker, Render / Railway).
- **📄 Report material:** `docs/PROJECT_REPORT.md` covers architecture diagrams, methods, results, limitations, the demo script and viva Q&A.

## Other features

- **🌍 Worldwide search:** good nearby matches first, then the best-known places worldwide.
- **📢 Community Pulse:** report burning, dust, sewage smell, flooding, shade or drinking water. Reports expire;
  "👍 Still there / 👎 It's gone" voting; max 6 reports per person per hour.
- **📅 Body Log:** trips you took, with PM2.5 breathed and avoided and heat-stress minutes, on a 5-week calendar.
- **👤 Profiles**, **🌙 dark mode**, **🖥️ desktop layout**, **📱 installable app (PWA)**.

## API Endpoints (auto-docs at /docs)

| Endpoint | Description |
|----------|-------------|
| GET `/api/impact-score?lat=&lon=` | Current weather and air, score, alerts, 24-h hourly and 3-day forecast |
| GET `/api/environment` | Current live conditions |
| GET `/api/forecast` | Hourly score forecast + best hour to go out |
| GET `/api/area?s=&w=&n=&e=&in_minutes=` | Live conditions on a grid covering an area (e.g. around a route) |
| GET `/api/impact-grid?lat=&lon=` | The same, around a point |
| GET `/api/history?lat=&lon=&days=7..92` | Daily weather and PM2.5/AQI for past days (completed days only) |
| GET `/api/stations?s=&w=&n=&e=` | Measured AQI at monitoring stations (needs `IIP_WAQI_TOKEN`) |
| GET `/api/fires?s=&w=&n=&e=` | NASA satellite fire detections, last 24 h |
| GET `/api/radar` | Live rain-radar frames (RainViewer) |
| GET `/api/places?lat=&lon=` | OpenStreetMap places around a point (📍 Places layer) |
| GET `/api/train?from_lat=&from_lon=&to_lat=&to_lon=&depart_in=` | Train connections + nearby stations + conditions |
| GET `/api/flights?from_lat=&from_lon=&to_lat=&to_lon=&dep=&arr=` | Airports, real flights (with key), conditions |
| GET `/api/route-impact?from_lat=&from_lon=&to_lat=&to_lon=&mode=foot\|bike\|car&depart_in=0&members=` | Real routes with live conditions per stretch, weather stops, trip exposure, time machine |
| GET `/api/place-search?q=&lat=&lon=` | Worldwide place search |
| GET `/api/geocode?q=` | City search |
| GET / POST `/api/reports`, POST `/api/reports/{id}/confirm` · `/gone` | Community Pulse |
| GET `/api/hotspots?lat=&lon=` | Live community reports near a point |
| POST `/api/trips`, GET `/api/trips/{user_id}` | Body Log |
| GET / PUT `/api/profile/{user_id}`, GET `/api/users` | Profiles |
| POST `/api/checkin` | Save fatigue / mood / heart rate |
| GET `/api/family`, GET `/api/skin-types` | Family-mode presets, skin types |
| POST `/api/ai-chat` | Rule-based assistant using live data only |
| POST `/api/preload?lat=&lon=` | Pre-download street details around a point |
| GET `/api/validation?days=`, POST `/api/validation/sample?lat=&lon=` | Accuracy check: forecast vs measured stations |
| GET `/api/lan` | This PC's network address + QR code for phones |

## Frontend files
`frontend/index.html` (page structure) · `frontend/static/css/app.css` · `frontend/static/js/`:
`core.js` (utils, navigation, location) · `dashboard.js` (weather, forecast, live reports) · `map.js` (map, area grid,
routes, stations) · `features.js` (trip exposure, time machine, community pulse, voice, family, report, dark mode) ·
`profile.js` · `chat.js` (+ start-up) · `frontend/sw.js` + `manifest.webmanifest` (installable app).

## Tests

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest tests
```

The tests replace network calls with realistic Open-Meteo-shaped responses, and check that nothing made-up
is returned: no simulation when offline, no noise or crowd values, places and reports never change the numbers.

## Requirements
- Python 3.9+
- Internet (for live data and Google Fonts)
