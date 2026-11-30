# Invisible Impact Predictor: Project Report Material

Use these sections as a starting point for your report and slides.

- **Live website:** https://invisible-impact-predictor.onrender.com (Render, free plan: open it a few minutes early)
- **Source code:** https://github.com/Niru-web/invisible-impact-predictor (private)
- **Architecture page:** `docs/screenshots/6-architecture.png`
- **Feedback form for testers:** `docs/FEEDBACK_FORM.md`

---

## 1. Abstract

Invisible Impact Predictor is a web application that analyses the **environmental conditions along a
journey**. For a chosen start and destination it finds real road routes. It rates every section as
**Safe, Caution or Avoid** using **live** weather and air-quality data and **official health limits**
(CPCB NAQI, India NAAQS, NOAA heat index, WHO UV index, WMO weather codes, Beaufort wind). It then recommends
the safer route with clear reasons and the best time to leave. It also offers train and flight options from real
timetables and airport data, live rain radar and NASA satellite fire alerts. The system never shows simulated values. If data is missing it says
"not assessed", and an hourly accuracy check compares the forecast with real monitoring-station measurements.

## 2. Problem statement

Navigation apps optimise for **time and distance**. They ignore what the traveller breathes and feels on the
way: polluted stretches, heat stress, strong UV, heavy rain or storms. Walkers, cyclists, two-wheeler riders,
children, the elderly and people with asthma are exposed to these "invisible" impacts, yet nothing tells
them which part of a route is risky, or which route is healthier.

## 3. Objectives

1. Analyse the **whole route**, point by point, using the forecast for the time the traveller reaches each point.
2. Classify sections as **Safe / Caution / Avoid** using only official thresholds.
3. **Compare alternative routes** and recommend the safer one, explaining why.
4. Use **only real, verifiable data**. State the source, the update time and the limitations, and never invent values.
5. **Measure accuracy** against official monitoring stations.

## 4. System architecture

```mermaid
flowchart LR
  U[User: browser / phone] -->|HTTP| FE[Frontend<br/>HTML + JS + Leaflet map]
  FE -->|REST /api/*| BE[FastAPI backend<br/>Python]
  BE --> OM[(Open-Meteo<br/>weather forecast)]
  BE --> CAMS[(CAMS air quality<br/>via Open-Meteo)]
  BE --> OSRM[(OSRM<br/>road routing)]
  BE --> OSM[(OpenStreetMap<br/>Overpass + Nominatim)]
  BE --> WAQI[(aqicn.org<br/>monitoring stations)]
  BE --> TR[(Transitous<br/>train timetables)]
  BE --> AP[(OurAirports +<br/>AviationStack)]
  BE --> DB[(SQLite<br/>profiles, reports,<br/>trips, accuracy log)]
```

| Layer | Technology |
|---|---|
| Frontend | HTML, CSS, vanilla JavaScript, Leaflet 1.9 maps, PWA (service worker, offline cache) |
| Backend | Python 3, FastAPI, Uvicorn |
| Storage | SQLite |
| Testing | pytest (52 automated tests) |
| Deployment | Docker, Render / Railway |

### Modules (backend)
| File | Responsibility |
|---|---|
| `env_data.py` | Live weather + air snapshot, hourly series, 92-day history |
| `scoring.py` | NAQI, NOAA heat index, impact score, skin types |
| `geo.py` | Routes, alternative routes, per-section conditions, **safety analysis**, recommendation, area grid |
| `osm.py` | Places along the route (OpenStreetMap) |
| `validation.py` | Accuracy check: forecast vs measured station readings |
| `fires.py` | NASA FIRMS satellite fires and RainViewer radar frames |
| `travel.py` | Train (Transitous timetables, OSM stations) and flight (OurAirports, AviationStack) options |
| `main.py` | REST API |
| `db.py` | Database |

## 5. Data flow for one route analysis

```mermaid
sequenceDiagram
  participant User
  participant App as Backend
  participant OSRM
  participant Meteo as Open-Meteo + CAMS
  participant WAQI as Stations
  User->>App: start, destination, mode, departure time
  App->>OSRM: routes (plus via-point alternatives)
  App->>App: split each route into up to 60 sections
  App->>Meteo: hourly forecast for every section (one batched call)
  App->>WAQI: stations near the route (optional)
  App->>App: pick the forecast hour when you reach each section
  App->>App: rate each section with official limits
  App->>App: merge sections, verdict + reasons, compare routes
  App-->>User: coloured route, verdict, reasons, comparison
```

## 6. Methods

### 6.1 Section rating (official limits only)
| Factor | Caution | Avoid | Source of limit |
|---|---|---|---|
| Air quality | NAQI > 100 | NAQI > 200 | CPCB National AQI |
| PM2.5 | > 60 µg/m³ | > 120 µg/m³ | India NAAQS (24-h) |
| Heat index (walk/cycle) | ≥ 32 °C | ≥ 41 °C | NOAA |
| UV index (walk/cycle) | ≥ 8 | ≥ 11 | WHO |
| Rain | ≥ 2.5 mm/h or ≥ 70 % chance | ≥ 7.6 mm/h | rain intensity classes |
| Thunderstorm | — | WMO code ≥ 95 | WMO |
| Wind | ≥ 39 km/h | ≥ 62 km/h | Beaufort scale |
| Measured station (≤ 3 km) | US AQI > 150 | US AQI > 200 | US EPA |
| Pollution hot spot | PM2.5 ≥ 1.5 × route median and ≥ 35 | — | relative |

A section's rating is the worst of its factors. A factor without data is **not assessed** and is never
counted as safe.

### 6.2 Time-aware forecast
For a section at fraction *f* of a route of duration *T*, leaving at *t₀*, the app uses the forecast hour
for *t₀ + f·T*. A long trip can therefore meet rain later on, even if it is dry at the start.

### 6.3 Recommendation
Routes are narrowed step by step: least km to avoid, then least km needing caution, then cleanest air.
A difference only counts if it is **meaningful** (≥ 0.5 km and ≥ 10 % of the route, or ≥ 2 µg/m³ PM2.5,
which is about the model's precision). Among equally safe routes, the fastest wins. The reason is shown with
the numbers.

### 6.3b Best time to leave
For each departure time in the next 12 hours (30-minute steps), every route is re-rated with the official limits using
the forecast for when each stretch is reached. The suggested time minimises km to avoid, then km needing caution, then
PM2.5. Leaving now is kept unless waiting is meaningfully better (different rating, or ≥ 5 µg/m³ less PM2.5).

### 6.4 Alternative routes
If the router returns one route, it is queried again through a via-point to the left and to the right of
the straight line (18 % of the distance). A result is kept only if it shares at most 75 % of its ~100 m cells
with the other routes, has no out-and-back detour, and takes at most 1.5 × the fastest time.

### 6.5 Trip exposure (walk/cycle)
- PM2.5 inhaled = Σ PM2.5 × breathing rate × time. Breathing rates: 1.6 m³/h walking, 2.9 m³/h cycling
  (US EPA Exposure Factors Handbook).
- Sun dose in SED = Σ 0.9 × UV index × hours, shown as a % of the skin type's minimal erythema dose.
- Heat-stress minutes = time with heat index ≥ 32 °C.

### 6.6 Accuracy check
Every hour: the latest PM2.5 reading of the nearest official station (US EPA AQI sub-index) is compared with
the CAMS model PM2.5 for the same place and hour. The model value is converted with the 2024 US EPA breakpoints.
Reported: mean absolute error, bias, % same category, % within ±25 points.

## 7. Testing

`cd backend && python -m pytest tests`: **53 automated tests**, all passing. Network calls are replaced with
realistic Open-Meteo / OSRM-shaped responses. Main checks:
- No simulated data when offline (HTTP 503 with a clear message).
- Section ratings follow the official limits; missing data is "not assessed".
- Safe / avoid sections are split correctly; recommendations need meaningful differences.
- Alternative routes reject out-and-back detours.
- Measured station readings upgrade the rating and are named in the reasons.
- US EPA AQI conversion matches the published breakpoints.
- Places, community reports and satellite fires never change the numbers.
- Best time to leave suggests waiting only when it is meaningfully safer or cleaner.
- Train results come only from the timetable; with no timetable, no times are shown.
- Flights are listed only with a real API key; airports come from the OurAirports file.
- The phone link shows the public URL when deployed.

## 8. Results (example run: Salem, 28 Nov 2026, 10:38 PM)

| Trip | Routes | Verdict | Main reason |
|---|---|---|---|
| Salem → Erode, vehicle | 2 (65.5 km / 53 min, 78.7 km / 73 min) | Route 1: Travel with caution | Rain likely on 28.3 km (43 %), peak 100 % |
| Salem → Mettur, cycle | 3 | Travel with caution | Rain likely on 95 % of the route; air Good (AQI 24–28) |

Recommendation for Salem → Erode: *"Route 1 is the safer choice: 28.31 km needing caution vs 40.5 km on
Route 2."*

### More results (live run, 30 Nov 2026, deployed site)

| Feature | Result |
|---|---|
| Road route Salem → Erode (vehicle) | 2 routes, "Safe to travel"; best time to leave 10:30 AM (PM2.5 30 vs 40 µg/m³ now) |
| Train Salem → Chennai | 5 real Indian Railways connections (e.g. 76814 → 16160 via Vriddhachalam; 22154 direct) |
| Flight Salem → Delhi | Nearest airports TRZ → DEL, 1,986 km; Delhi airport rated Avoid (AQI 343 on 29 Nov) |
| NASA fires | 33 fires in Tamil Nadu / Karnataka in 24 h; 1 within 10 km of the Erode route, not upwind |
| Rain radar | 13 radar frames, last ~2 hours |
| Monitoring stations (token set) | 8 live stations in Bengaluru, e.g. BTM AQI 126 |

### Screenshots (`docs/screenshots/`)
| File | Shows |
|---|---|
| `1-dashboard.png` | Live weather, impact score, alerts |
| `2-route-analysis.png` | Coloured route, verdict, best time to leave, fire check |
| `3-train.png` | Real train connections with conditions where you board and get off |
| `4-flight.png` | Airports, distance, conditions at both airports |
| `6-architecture.png` | System architecture and route-analysis pipeline |

## 9. Limitations
1. **Model resolution:** weather ~2–11 km and air quality ~10–45 km grids, so street-level spikes (a traffic
   junction, garbage burning) can be missed. Stations help only where they exist.
2. **Forecast, not measurement:** future conditions are forecasts. Station readings are "now" only.
3. **Station coverage:** many small towns have no station within 3 km.
4. **Scales:** station data uses the US EPA AQI, while the app's AQI uses India NAQI. Both are labelled.
5. **OpenStreetMap completeness:** places depend on volunteer mapping.
6. **Free public services:** they can be slow or rate-limited, and the app says so when they fail.
7. **No noise or crowd data:** no reliable public live feed exists, so these are not shown.

## 10. Future work
- Shade-aware walking routes from tree cover data.
- Low-cost sensor networks (e.g. PurpleAir / OpenAQ) for street-level air quality.
- Push alerts when conditions on a saved daily route change.
- A longer accuracy study (several weeks, several cities).

---

## 11. Demo script (6 minutes)
1. **Dashboard (30 s):** live weather, air quality, impact score. Point at the green "Live data" badge.
2. **Route → Vehicle → search Erode (1 min):** the coloured route and the verdict on the map. Read the
   recommendation aloud.
3. **Analysis tab (1 min):** "Best time to leave" (tap a bar to re-plan for that time), the Why list,
   section by section, and the NASA fire check.
4. **Compare tab (30 s):** the table; green ✓ only where a difference is meaningful.
5. **Layers (1 min):** switch on Rain radar (animated), Fires, Places and Monitoring stations. Each says what it shows.
6. **Train → Chennai (45 s):** real trains, the rail line on the map, conditions where you board and get off.
7. **Flight → Delhi (30 s):** nearest airports and Delhi's air quality at the airport.
8. **Close (45 s):** Profile → "Open on your phone" QR code for the live site, then the "never fake data" rule:
   switch off the internet and show the honest "Live data unavailable", then open a Saved trip labelled "not live".

## 12. Likely viva questions
**Q: How do you know your data is accurate?**
A: It comes from Open-Meteo (national weather-service models) and CAMS (Copernicus). The app logs the
forecast against official CPCB / state monitoring stations every hour and shows the error (Profile → Accuracy check).

**Q: What if the internet or an API fails?**
A: The app never fills in made-up numbers. It shows the last real data, marked with its age (up to 3 hours),
or says "Live data unavailable". Saved trips work offline and are labelled "not live".

**Q: Why these thresholds?**
A: They are the official ones: CPCB NAQI bands, India's NAAQS PM2.5 limit (60 µg/m³), NOAA heat-index
categories, the WHO UV scale and WMO weather codes. No thresholds were invented.

**Q: How is this different from Google Maps?**
A: Google Maps optimises time. This app analyses health conditions along each route, for the time you pass
each point, and recommends the safer route with reasons.

**Q: Why not show noise or crowd levels?**
A: There's no reliable public live data for them, so showing numbers would be guessing. The app only shows
where main roads, markets and bus stands are.

**Q: Why are neighbouring streets the same colour?**
A: The air-quality model has a grid of about 10–45 km. The app states this resolution instead of inventing
street-level detail.

**Q: How does "best time to leave" work?**
A: For every departure in the next 12 hours (every 30 minutes), the app re-rates every route with the same official
limits, using the forecast for when you'd reach each stretch. It suggests the time with the least distance to avoid,
then needing caution, then the cleanest air, and says "now is a good time" unless waiting is clearly better.

**Q: Where do the train times come from? Are they real?**
A: From Transitous, an open journey planner built on GTFS timetable data, which includes Indian Railways. The train
numbers are real (e.g. 12244, 22154). They are scheduled times without live delays, and the app says so and links to NTES.

**Q: Why don't you show flight times without a key?**
A: There is no free, key-less source of flight schedules. Rather than guess, the app shows the real airports and
distance, and lists flights only when an AviationStack key is set.

**Q: Do satellite fires change the safety rating?**
A: No. NASA FIRMS shows where a hot spot was seen, not how much smoke reaches the road. So fires are shown as context,
with a warning when a fire is upwind, but the rating uses only measured or forecast values against official limits.

**Q: Why is the nearest monitoring station for Salem in Bengaluru?**
A: Salem has no station on the WAQI network. The app only links a station to a route section within 3 km, so a distant
station never changes a rating. The accuracy check compares the forecast at each station's own location.

**Q: How is it deployed?**
A: One Docker container (FastAPI serves both the API and the web app) on Render. Pushing to GitHub redeploys it.
Keys are environment variables, never in the code.
