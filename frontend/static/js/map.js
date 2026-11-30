// ── LIVE IMPACT MAP ────────────────────────────────────
let lmap = null, youMarker = null, destMarker = null, gridLayer = null, routeLayer = null, cursorLayer = null;
let gridCells = [], travelMode = "foot", dest = null, routeData = null, selRoute = 0;
let cursorIdx = 0, playTimer = null, alongMarkers = [], segBounds = [];
let planTries = 0, planTimer = null;
let reportLayer = null, repKind = null, repKinds = [], liveMarker = null, baseLayers = null;
let voiceLang = (() => { try { return localStorage.getItem("iip_vlang") || "en"; } catch { return "en"; } })();
let family = (() => { try { return JSON.parse(localStorage.getItem("iip_family") || "[]"); } catch { return []; } })();
let voiceOn = false, liveWatch = null, spoken = new Set();
// What the map colours by. Bands are the official ones for each measure (India NAQI for PM2.5,
// NOAA heat-index bands for feels-like, WHO UV index), so colours mean the same everywhere.
const METRICS = {
  safety: { n: "Route safety", unit: "", key: "_safety",
    steps: [[1, "#2E9E5B", "Safe"], [2, "#E3A21A", "Caution"], [1e9, "#D64532", "Avoid"]] },
  score: { n: "Impact score", unit: "", key: "score",
    steps: [[30, "#2E9E5B", "Low"], [55, "#E3A21A", "Moderate"], [70, "#F97316", "High"], [1e9, "#C94B2F", "Critical"]] },
  pm25: { n: "PM2.5", unit: " µg/m³", key: "pm25",
    steps: [[30, "#2E9E5B", "Good"], [60, "#8BB04A", "Satisfactory"], [90, "#E3A21A", "Moderate"], [120, "#F97316", "Poor"], [250, "#C94B2F", "Very poor"], [1e9, "#7A1F12", "Severe"]] },
  feels: { n: "Feels like", unit: "°C", key: "apparent_temperature",
    steps: [[10, "#3E7CC4", "Cold"], [18, "#5BA4D9", "Cool"], [27, "#2E9E5B", "Comfortable"], [32, "#E3A21A", "Caution"], [41, "#F97316", "Extreme caution"], [1e9, "#C94B2F", "Danger"]] },
  rain: { n: "Rain chance", unit: "%", key: "rain_prob",
    steps: [[20, "#A9CBE8", "Unlikely"], [50, "#6FA8DC", "Possible"], [80, "#2F78C4", "Likely"], [1e9, "#173F80", "Very likely"]] },
  uv: { n: "UV index", unit: "", key: "uv_index",
    steps: [[3, "#2E9E5B", "Low"], [6, "#E3A21A", "Moderate"], [8, "#F97316", "High"], [11, "#C94B2F", "Very high"], [1e9, "#7B3FA0", "Extreme"]] },
  wind: { n: "Wind", unit: " km/h", key: "wind_speed",
    steps: [[12, "#9CC9AC", "Calm"], [29, "#4F9A6B", "Breeze"], [50, "#E3A21A", "Strong"], [1e9, "#C94B2F", "Gale"]] },
};
let metric = "safety", areaMeta = null, wxLayer = null, stationLayer = null, stationNote = "", stationInfo = null;
const layerOn = { area: true, wx: false, stations: false, places: false, radar: false, fires: false };
// Before a route exists the surrounding PM2.5 heatmap gives context; once a route is planned the map
// focuses on the route itself (the heatmap can be switched back on).
const heatMetric = () => metric === "safety" ? "pm25" : metric;
function mVal(m, o) { return o ? o[METRICS[m].key] : null; }
function mStep(m, v) { return v == null ? null : METRICS[m].steps.find(s => v < s[0]); }
function mColor(m, v) { const s = mStep(m, v); return s ? s[1] : "#9A9A96"; }
function mText(m, v) { return v == null ? "—" : `${Math.round(v * 10) / 10}${METRICS[m].unit}`; }
const LEVELS = { low: { c: "#2E9E5B", n: "Safe" }, med: { c: "#E3A21A", n: "Caution" }, high: { c: "#D64532", n: "Avoid" } };
const SAFE_LVL = { safe: "low", caution: "med", avoid: "high" };
const SAFE_IC = { safe: "✅", caution: "⚠️", avoid: "⛔", unknown: "❔", info: "ℹ️" };
// Give every segment its safety rating from the server's route analysis.
function annotate(d) {
  d.routes.forEach(r => (r.sections || []).forEach(sec => {
    for (let i = sec.i0; i <= sec.i1; i++) if (r.segments[i]) { r.segments[i]._lvl = SAFE_LVL[sec.level]; r.segments[i]._safety = LEVEL_ORDER_N[sec.level]; r.segments[i]._sec = sec; }
  }));
}
const LEVEL_ORDER_N = { safe: 0, caution: 1, avoid: 2 };
const segLvl = s => s._lvl || levelOf(s.score);
const labelPin = (txt, bg) => L.divIcon({ className: "", iconSize: [30, 30], iconAnchor: [15, 15],
  html: `<div class="abpin" style="background:${bg};">${txt}</div>` });
const smallPin = (icon, good) => L.divIcon({ className: "", iconSize: [20, 20], iconAnchor: [10, 10],
  html: `<div class="fpin sm ${good ? "good" : "bad"}">${icon}</div>` });
const featPin = (icon, good, big) => L.divIcon({ className: "", iconSize: [big ? 34 : 28, big ? 34 : 28],
  iconAnchor: [big ? 17 : 14, big ? 17 : 14],
  html: `<div class="fpin ${good ? "good" : "bad"} ${big ? "big" : ""}">${icon}</div>` });

function initMap() {
  if (lmap) return;
  if (typeof L === "undefined") { $("grid-note").textContent = "Map library couldn't load — check your internet connection."; return; }
  // Mouse-wheel zoom only after the map is clicked, so scrolling the page doesn't zoom it.
  lmap = L.map("lmap", { zoomControl: false, scrollWheelZoom: false }).setView([loc.lat, loc.lon], 12);
  lmap.on("click focus", () => lmap.scrollWheelZoom.enable());
  lmap.on("mouseout", () => lmap.scrollWheelZoom.disable());
  L.control.zoom({ position: "bottomright" }).addTo(lmap);
  // Clean grey maps (no shop / hospital icons) so route colours stand out. Free, no API key.
  const esri = v => L.layerGroup([
    L.tileLayer(`https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_${v}_Gray_Base/MapServer/tile/{z}/{y}/{x}`,
      { maxZoom: 19, maxNativeZoom: 16, attribution: "Tiles &copy; Esri, HERE, Garmin, &copy; OpenStreetMap contributors" }),
    L.tileLayer(`https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_${v}_Gray_Reference/MapServer/tile/{z}/{y}/{x}`,
      { maxZoom: 19, maxNativeZoom: 16 }),
  ]);
  baseLayers = {
    "Clean": esri("Light"), "Night": esri("Dark"),
    "Detailed": L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
      { maxZoom: 19, attribution: "&copy; OpenStreetMap contributors" }),
    "Satellite": L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
      { maxZoom: 19, attribution: "Tiles &copy; Esri" }),
  };
  baseLayers[isDark() ? "Night" : "Clean"].addTo(lmap);
  L.control.layers(baseLayers, null, { position: "topright" }).addTo(lmap);
  youMarker = L.marker([loc.lat, loc.lon], { icon: labelPin("A", "#2D5A3D"), zIndexOffset: 1000 }).addTo(lmap).bindPopup("<b>Start — your location</b>");
  gridLayer = L.layerGroup().addTo(lmap);
  routeLayer = L.layerGroup().addTo(lmap);
  cursorLayer = L.layerGroup().addTo(lmap);
  wxLayer = L.layerGroup().addTo(lmap);
  stationLayer = L.layerGroup();             // added to the map only when switched on
  reportLayer = L.layerGroup().addTo(lmap);
  // The destination is set only from search, so clicking the map never moves it.
  // While placing a Community Pulse report, a click places it.
  // Otherwise a tap shows the real values of the nearest data point.
  lmap.on("click", e => { if (repKind) placeReport(e.latlng.lat, e.latlng.lng); else showPointInfo(e.latlng); toggleLayers(false); });
  lmap.on("moveend", onMapMoved);
}
async function loadMap() {
  initMap();
  if (!lmap) return;
  setTimeout(() => lmap.invalidateSize(), 60);
  youMarker.setLatLng([loc.lat, loc.lon]);
  if (!dest) lmap.setView([loc.lat, loc.lon], 12);
  loadReports();
  if (routeData) return;
  $("grid-note").textContent = "Loading live conditions around you…";
  try {
    const g = await GET("/api/impact-grid" + qs() + "&n=7&step_km=5");
    gridCells = g.cells; areaMeta = g;
    drawGrid(); drawLegend(); layerStatus("area");
    loadStations(L.latLngBounds(g.cells.map(c => c.bounds).flat()));
  } catch (e) { $("grid-note").textContent = e.message || "Live conditions unavailable — check the internet connection."; }
}
function setChips(attr, val) {
  document.querySelectorAll(`[data-${attr}]`).forEach(c => c.classList.toggle("on", c.dataset[attr] === val));
}
// Surrounding area: a continuous heatmap built from the live grid of forecast points.
// Each pixel's value is interpolated (bilinear) between the 4 nearest real data points and coloured
// with the official band for that measure. The real points are shown as small dots; tapping the
// map shows the actual values of the nearest point, never an interpolated number.
const hexRgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
// Continuous colour: each band's official colour sits at the band's middle, and values in between
// blend smoothly, so small real differences inside one band are still visible.
function mGrad(m, v) {
  const st = METRICS[m].steps, ed = st.map(x => x[0]);
  const w0 = ed[1] - ed[0], wl = ed[ed.length - 2] - (ed[ed.length - 3] ?? ed[0] - w0);
  const mids = st.map((x, i) => i === 0 ? ed[0] - w0 / 2 : i === st.length - 1 ? ed[i - 1] + wl / 2 : (ed[i - 1] + ed[i]) / 2);
  const C = st.map(x => hexRgb(x[1]));
  if (v <= mids[0]) return C[0];
  for (let i = 1; i < mids.length; i++) if (v <= mids[i]) {
    const t = (v - mids[i - 1]) / (mids[i] - mids[i - 1]);
    return C[i - 1].map((c, k) => Math.round(c + (C[i][k] - c) * t));
  }
  return C[C.length - 1];
}
function gridMatrix() {
  const { rows, cols, box } = areaMeta;
  const [[s, w], [n, e]] = box, dlat = (n - s) / rows, dlon = (e - w) / cols;
  const M = Array.from({ length: rows }, () => Array(cols).fill(null));
  gridCells.forEach(c => {
    const r = Math.round((c.lat - s) / dlat - 0.5), k = Math.round((c.lon - w) / dlon - 0.5);
    if (r >= 0 && r < rows && k >= 0 && k < cols) M[r][k] = c;
  });
  return M;
}
function heatValue(M, gy, gx) {         // gy, gx in grid units (0 = first point centre)
  const rows = M.length, cols = M[0].length;
  gy = Math.max(0, Math.min(rows - 1, gy)); gx = Math.max(0, Math.min(cols - 1, gx));
  const y0 = Math.floor(gy), x0 = Math.floor(gx), y1 = Math.min(rows - 1, y0 + 1), x1 = Math.min(cols - 1, x0 + 1);
  const fy = gy - y0, fx = gx - x0;
  let sum = 0, wsum = 0;
  [[y0, x0, (1 - fy) * (1 - fx)], [y0, x1, (1 - fy) * fx], [y1, x0, fy * (1 - fx)], [y1, x1, fy * fx]].forEach(([y, x, wt]) => {
    const v = mVal(heatMetric(), M[y][x]);
    if (v != null && wt > 0) { sum += v * wt; wsum += wt; }
  });
  return wsum ? sum / wsum : null;
}
function drawGrid() {
  gridLayer.clearLayers();
  if (!layerOn.area || !gridCells.length || !areaMeta || !areaMeta.box) return;
  const M = gridMatrix(), rows = M.length, cols = M[0].length, PX = 28;
  const cv = document.createElement("canvas");
  cv.width = cols * PX; cv.height = rows * PX;
  const ctx = cv.getContext("2d"), img = ctx.createImageData(cv.width, cv.height);
  for (let py = 0; py < cv.height; py++) {
    const gy = (cv.height - py - 0.5) / PX - 0.5;          // canvas top = north = last row
    for (let px = 0; px < cv.width; px++) {
      const v = heatValue(M, gy, (px + 0.5) / PX - 0.5);
      if (v == null) continue;
      const [r, g, b] = mGrad(heatMetric(), v), o = (py * cv.width + px) * 4;
      img.data[o] = r; img.data[o + 1] = g; img.data[o + 2] = b; img.data[o + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
  L.imageOverlay(cv.toDataURL(), areaMeta.box, { opacity: routeData ? 0.42 : 0.55, interactive: false, className: "heat-ov" })
    .addTo(gridLayer);
}
// Tap anywhere: the real values of the nearest data point (not an interpolated number).
function showPointInfo(ll) {
  if (!gridCells.length || !areaMeta || !areaMeta.box) return;
  const [[s, w], [n, e]] = areaMeta.box;
  if (ll.lat < s || ll.lat > n || ll.lng < w || ll.lng > e) {
    L.popup().setLatLng(ll).setContent(`<div class="mpop">Outside the loaded area.<br><button class="hist-btn" data-hist="${ll.lat.toFixed(4)},${ll.lng.toFixed(4)}">📈 Past trends here</button></div>`).openOn(lmap);
    return;
  }
  const c = gridCells.reduce((b, x) => distM([x.lat, x.lon], [ll.lat, ll.lng]) < distM([b.lat, b.lon], [ll.lat, ll.lng]) ? x : b);
  const km = Math.round(distM([c.lat, c.lon], [ll.lat, ll.lng]) / 100) / 10;
  L.popup().setLatLng(ll).setContent(cellPopup(c, `Nearest data point · ${km} km away · ${esc(areaMeta.time)}`)).openOn(lmap);
}
// Popup with every live value for one place (grid cell or route stretch).
function cellPopup(c, head) {
  const row = (ic, name, val) => val == null ? "" : `<tr><td>${ic} ${name}</td><td><b>${val}</b></td></tr>`;
  return `<div class="mpop"><b>${head}</b><div style="margin:3px 0;">${c.icon || ""} ${esc(c.condition || "")}</div>
    <table class="mtab">
      ${row("🌡️", "Temperature", c.temperature != null ? `${c.temperature}°C` : null)}
      ${row("🥵", "Feels like", c.apparent_temperature != null ? `${c.apparent_temperature}°C` : null)}
      ${row("💧", "Humidity", c.humidity != null ? `${c.humidity}%` : null)}
      ${row("☔", "Rain chance", c.rain_prob != null ? `${c.rain_prob}%` : null)}
      ${row("💨", "Wind", c.wind_speed != null ? `${c.wind_speed} km/h ${windArrow(c.wind_direction)}` : null)}
      ${row("☀️", "UV index", c.uv_index)}
      ${row("🌫️", "PM2.5 / PM10", c.pm25 != null ? `${c.pm25} / ${c.pm10} µg/m³` : null)}
      ${row("📊", "Air quality (NAQI)", c.aqi != null ? `${c.aqi} ${esc(c.aqi_category || "")}` : null)}
      ${row("🎯", "Impact score", c.score != null ? `${c.score} ${esc(c.risk || "")}` : null)}
      ${c.station ? row("📡", "Measured now", `AQI ${c.station.aqi} (US) ${esc(c.station.category)} · ${esc(c.station.name)}, ${c.station.km} km`) : ""}
    </table><div class="mpop-m">Forecast models: Open-Meteo (weather) · CAMS (air)${dataAge() ? " · updated " + dataAge() : ""}</div>
    ${c.lat != null || c.mid ? `<button class="hist-btn" data-hist="${(c.lat ?? c.mid[0]).toFixed(4)},${(c.lon ?? c.mid[1]).toFixed(4)}">📈 Past 30 days here</button>` : ""}</div>`;
}
function windArrow(deg) {   // arrow points where the wind blows TO (meteorological degrees = FROM)
  if (deg == null) return "";
  const dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  return `<span style="display:inline-block;transform:rotate(${(deg + 180) % 360}deg);">↑</span> from ${dirs[Math.round(deg / 45) % 8]}`;
}
// "Updated 5 min ago" for the data on screen.
function dataAge() {
  const t = (routeData && routeData.updated_utc) || (areaMeta && areaMeta.updated_utc);
  if (!t) return "";
  const min = Math.max(0, Math.round((Date.now() - Date.parse(t)) / 60000));
  const clock = new Date(t).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return `${clock} (${min < 1 ? "just now" : min + " min ago"})`;
}
function drawLegend() {
  const m = METRICS[metric];
  $("map-legend").innerHTML = `<b>${m.n}${m.unit ? ` (${m.unit.trim()})` : ""}:</b> ` +
    m.steps.map((s, i) => `<span><i style="background:${s[1]}"></i>${s[2]}${i < m.steps.length - 1 && metric !== "safety" ? ` &lt;${s[0]}` : ""}</span>`).join("") +
    (routeData ? `<span>A start · B end</span>` : "") +
    (layerOn.area && metric === "safety" ? `<div class="muted">Heatmap shows PM2.5 (Good &lt;30 · Satisfactory &lt;60 · Moderate &lt;90 · Poor &lt;120).</div>` : "");
  const pts = routeData ? "route analysed point by point with the forecast for the time you pass"
    : areaMeta && layerOn.area ? `${areaMeta.cells.length} live data points ≈ ${areaMeta.cell_km} km apart — search a destination to analyse your route` : "";
  $("grid-note").innerHTML = `<span class="src-line">Updated ${esc(dataAge() || "—")} · ${pts}${!routeData && areaMeta ? ` · conditions at ${esc(areaMeta.time)}` : ""}
    <button class="link-btn" onclick="openDataInfo()">Data sources &amp; accuracy</button>
    <button class="link-btn" onclick="openHistory(lmap.getCenter().lat, lmap.getCenter().lng)">Past trends here</button></span>` +
    (stationNote ? `<div>${esc(stationNote)}</div>` : "");
}
document.querySelectorAll("[data-metric]").forEach(ch => ch.addEventListener("click", () => {
  setChips("metric", ch.dataset.metric);
  metric = ch.dataset.metric;
  if (lmap) { drawGrid(); if (routeData) drawRoutes(false); }
  drawLegend();
}));
// Layers: each switch says what it shows, or why nothing is shown (never silently empty).
document.querySelectorAll("[data-tog] input").forEach(inp => inp.addEventListener("change", () => {
  const k = inp.closest("[data-tog]").dataset.tog;
  setLayer(k, inp.checked);
}));
function setLayer(k, on) {
  layerOn[k] = on;
  const inp = document.querySelector(`[data-tog="${k}"] input`); if (inp) inp.checked = on;
  if (!lmap) return;
  if (k === "area") { drawGrid(); layerStatus("area"); }
  if (k === "places") { drawRoutes(false); loadPlaces(); }
  if (k === "wx") drawWeatherStops();
  if (k === "stations") { stationLayer[on ? "addTo" : "remove"](lmap); layerStatus("stations"); if (on && !stationInfo) loadStations(lmap.getBounds()); }
  if (k === "radar") toggleRadar(on);
  if (k === "fires") loadFires();
}
function layerStatus(k, txt) {
  const el = document.querySelector(`[data-st="${k}"]`);
  if (!el) return;
  if (txt == null) {
    if (k === "area") txt = !layerOn.area ? "" : gridCells.length ? `${gridCells.length} live points` : "loading…";
    if (k === "stations") txt = !stationInfo ? (layerOn.stations ? "loading…" : "")
      : !stationInfo.available ? "off: needs a free aqicn.org token" : stationInfo.stations.length ? `${stationInfo.stations.length} stations` : "none in this area";
  }
  el.textContent = txt ? "· " + txt : "";
  el.classList.toggle("warn", /off|none|busy|couldn|no /i.test(txt || ""));
}
function toggleLayers(force) {
  const p = $("layers-panel"), open = force ?? p.hidden;
  p.hidden = !open; $("layers-btn").setAttribute("aria-expanded", open);
  $("layers-btn").classList.toggle("on", open);
}
function toggleOpts() {
  const p = $("plan-more"); p.hidden = !p.hidden; $("opt-btn").setAttribute("aria-expanded", !p.hidden);
}
function toggleBigMap() {
  document.body.classList.toggle("bigmap");
  $("map-fs").title = document.body.classList.contains("bigmap") ? "Exit full screen (Esc)" : "Full-screen map";
  setTimeout(() => lmap && lmap.invalidateSize(), 80);
}
document.addEventListener("keydown", ev => { if (ev.key === "Escape" && document.body.classList.contains("bigmap")) toggleBigMap(); });
// Places from OpenStreetMap. With a route they are the places along it (drawn by drawRoutes);
// without one, the places around the middle of the map.
let placeLayer = null, placeTimer = null, placeAt = null;
async function loadPlaces(retry) {
  if (!lmap) return;
  placeLayer = placeLayer || L.layerGroup().addTo(lmap);
  clearTimeout(placeTimer);
  if (!layerOn.places) { placeLayer.clearLayers(); layerStatus("places", ""); return; }
  const r = routeData && travelMode !== "train" && travelMode !== "flight" && routeData.routes[selRoute];
  if (r) {
    placeLayer.clearLayers();
    const n = r.along.filter(a => a.kind !== "major_road" && !a.kind.startsWith("r_")).length;
    const st = routeData.street_level;
    layerStatus("places", st === "loading" ? "loading along the route…" : st === "error" ? "OpenStreetMap busy, try later"
      : n ? `${n} along Route ${selRoute + 1}` : "none mapped along this route");
    return;
  }
  const c = lmap.getCenter();
  if (!retry && placeAt && distM([placeAt.lat, placeAt.lng], [c.lat, c.lng]) < 3000 && placeLayer.getLayers().length) return;
  placeAt = c;
  layerStatus("places", "loading…");
  try {
    const d = await GET(`/api/places?lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`);
    if (!layerOn.places) return;
    placeLayer.clearLayers();
    const shown = d.places.slice(0, 150);           // nearest first; enough to read without hiding the map
    shown.forEach(a => L.marker([a.lat, a.lon], { icon: smallPin(a.icon, a.good), zIndexOffset: 400 })
      .bindPopup(`<div class="mpop"><b>${a.icon} ${esc(a.label)}</b>${a.name ? `<div>${esc(a.name)}</div>` : ""}
        <div style="color:${a.good ? "#2E9E5B" : "#D64532"};margin-top:4px;">${a.good ? "✓" : "⚠"} ${esc(a.why)}</div>
        <div class="mpop-m">OpenStreetMap · context only, never changes the numbers</div></div>`).addTo(placeLayer));
    layerStatus("places", d.status === "loading" ? `${d.places.length} so far, still loading…` : d.status === "error" ? "OpenStreetMap busy, try later"
      : d.total ? `${shown.length} nearest of ${d.total} mapped` : "none mapped here");
    if (d.status === "loading") placeTimer = setTimeout(() => loadPlaces(true), 15000);
  } catch { layerStatus("places", "couldn't load, check internet"); }
}
let placeMoveT = null;
function onMapMoved() { clearTimeout(placeMoveT); placeMoveT = setTimeout(() => { if (layerOn.places && !routeData) loadPlaces(); }, 700); }
// Live conditions around the whole route (not just on it).
async function loadRouteArea() {
  const all = routeData.routes.flatMap(r => r.segments.flatMap(s => s.coords));
  if (!all.length) return;
  const b = L.latLngBounds(all).pad(0.35);
  const p = new URLSearchParams({ s: b.getSouth(), w: b.getWest(), n: b.getNorth(), e: b.getEast(),
    in_minutes: $("depart").value, user_id: USER });
  try {
    const a = await GET("/api/area?" + p);
    gridCells = a.cells; areaMeta = a;
    if (lmap) drawGrid();
    drawLegend(); layerStatus("area");
  } catch (e) { $("grid-note").textContent = "Surrounding conditions unavailable right now."; }
  loadStations(b);
}
// Measured readings from official monitoring stations (needs a free WAQI token on the server).
async function loadStations(b) {
  if (!lmap || !b) return;
  try {
    const d = await GET(`/api/stations?s=${b.getSouth()}&w=${b.getWest()}&n=${b.getNorth()}&e=${b.getEast()}`);
    stationLayer.clearLayers();
    stationInfo = d;
    stationNote = d.available ? (d.stations.length ? "Station markers show measured readings." : "No monitoring stations in this area.") : d.note;
    const usCol = v => v <= 50 ? "#2E9E5B" : v <= 100 ? "#E3A21A" : v <= 150 ? "#F97316" : v <= 200 ? "#C94B2F" : v <= 300 ? "#7B3FA0" : "#7A1F12";
    d.stations.forEach(s => L.marker([s.lat, s.lon], { zIndexOffset: 700, icon: L.divIcon({ className: "", iconSize: [40, 22], iconAnchor: [20, 11],
        html: `<div class="stpin" style="background:${usCol(s.aqi)};">📡 ${s.aqi}</div>` }) })
      .bindPopup(`<div class="mpop"><b>📡 Monitoring station</b><div>${esc(s.name)}</div>
        <div style="margin-top:4px;">Measured AQI <b>${s.aqi}</b> — ${esc(s.category)} (US EPA scale)</div>
        <div class="mpop-m">Updated ${esc(s.time)} · aqicn.org</div></div>`).addTo(stationLayer));
    drawLegend(); layerStatus("stations");
  } catch { stationInfo = null; layerStatus("stations", "couldn't load right now"); }
}
// Weather stops along the selected route: what you'll meet, and when.
function drawWeatherStops() {
  if (!wxLayer) return;
  wxLayer.clearLayers();
  if (!layerOn.wx) { layerStatus("wx", ""); return; }
  const r = routeData && !isTransit() && routeData.routes[selRoute];
  const pts = r ? r.checkpoints : gridCells.filter((c, i) => i % 2 === 0);
  layerStatus("wx", !pts.length ? "loading…" : r ? `${pts.length} stops along the route` : `${pts.length} live points around you`);
  pts.forEach(c => L.marker([c.lat, c.lon], { zIndexOffset: 600, icon: L.divIcon({ className: "", iconSize: [96, 24], iconAnchor: [-8, 12],
      html: `<div class="wxpin">${c.icon || ""} ${c.temperature != null ? Math.round(c.temperature) + "°" : ""}${c.rain_prob != null ? ` · ☔${c.rain_prob}%` : ""}${metric === "pm25" && c.pm25 != null ? ` · ${Math.round(c.pm25)}` : ""}</div>` }) })
    .bindPopup(cellPopup(c, c.km != null ? `${c.km} km along · around ${esc(c.time)}` : `Live forecast · ${esc(areaMeta ? areaMeta.time : "")}`)).addTo(wxLayer));
}
const isTransit = () => travelMode === "train" || travelMode === "flight";
document.querySelectorAll("[data-mode]").forEach(ch => ch.addEventListener("click", () => {
  setChips("mode", ch.dataset.mode);
  travelMode = ch.dataset.mode;
  replan();
}));
function replan() { if (isTransit()) planTransit(); else planRoute(); }

async function searchPlace() {
  const q = $("dest-q").value.trim();
  if (q.length < 2) return;
  const box = $("dest-results");
  box.innerHTML = "<div>Searching…</div>";
  try {
    const d = await GET(`/api/place-search?q=${encodeURIComponent(q)}&lat=${loc.lat}&lon=${loc.lon}`);
    box.innerHTML = "";
    if (!d.results.length) { box.innerHTML = "<div>No matches — try another spelling, or add the city or country.</div>"; return; }
    d.results.forEach(r => {
      const el = document.createElement("div");
      const tag = r.km == null ? "" : r.km > MAX_KM.car ? " · ✈️ fly or 🚆 train" : r.km > MAX_KM.bike ? " · 🚗 by vehicle"
        : r.km > MAX_KM.foot ? " · 🚲/🚗 only" : "";
      el.textContent = r.name + (r.km != null ? `  ·  ${fmtKm(r.km)} away${tag}` : "");
      el.onclick = () => { box.innerHTML = ""; setDest({ ...r, name: r.name.split(",").slice(0, 3).join(",") }); };
      box.appendChild(el);
    });
  } catch { box.innerHTML = "<div>Place search unavailable.</div>"; }
}
// Longest trip each travel mode can plan (same as the backend). Search itself is worldwide.
const MAX_KM = { foot: 100, bike: 300, car: 3000 };
function fmtKm(km) { return km < 10 ? `${km} km` : `${Math.round(km).toLocaleString()} km`; }
function crowKm(a, b) { return distM([a.lat, a.lon], [b.lat, b.lon]) / 1000; }
function setDest(d) {
  dest = d;
  // Far away? Switch to a travel mode that can make the trip, and say so.
  const km = d.km ?? crowKm(loc, d);
  if (!isTransit() && km > MAX_KM.car) {
    travelMode = "flight"; setChips("mode", "flight");
    toast(`${fmtKm(Math.round(km))} away: too far by road, showing ✈️ flights (🚆 Train also works)`);
  } else if (!isTransit() && km > MAX_KM[travelMode]) {
    const m = km <= MAX_KM.bike && travelMode === "foot" ? "bike" : "car";
    travelMode = m; setChips("mode", m);
    toast(`${fmtKm(Math.round(km))} away — switched to ${m === "bike" ? "🚲 Cycle" : "🚗 Vehicle"}`);
  }
  $("dest-label").textContent = "To: " + d.name;
  if (lmap) {
    if (destMarker) destMarker.setLatLng([d.lat, d.lon]); else destMarker = L.marker([d.lat, d.lon], { icon: labelPin("B", "#C94B2F"), zIndexOffset: 1000 }).addTo(lmap);
    destMarker.bindPopup(`<b>Destination</b><br>${esc(d.name)}`);
  }
  replan();
}
async function planRoute(isRetry) {
  if (!dest || isTransit()) return;
  clearTimeout(planTimer);
  if (!isRetry) {
    showSide("road"); clearTransit();
    planTries = 0;
    stopPlay();
    $("route-cards").innerHTML = `<div class="skel" style="height:110px;border-radius:12px;margin-bottom:8px;"></div>`;
    $("route-note").textContent = "Finding routes…";
  }
  const p = new URLSearchParams({ from_lat: loc.lat, from_lon: loc.lon, to_lat: dest.lat, to_lon: dest.lon,
    mode: travelMode, depart_in: $("depart").value, user_id: USER, members: family.join(",") });
  try {
    const r = await apiFetch(API + "/api/route-impact?" + p);
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || r.status);
    const keepSel = isRetry && routeData && routeData.routes.length === d.routes.length;
    annotate(d);
    if (!routeData && layerOn.area) {        // first route: focus the map on the route
      setLayer("area", false);
    }
    routeData = d;
    if (!keepSel) { selRoute = d.recommendation ? d.recommendation.route : Math.max(0, d.routes.findIndex(x => x.recommended)); cursorIdx = 0; }
    drawRoutes(!isRetry);
    if (!isRetry) loadRouteArea();
    if (d.street_level === "loading" && planTries < 15) {
      planTries++;
      planTimer = setTimeout(() => planRoute(true), 12000);
    }
  } catch (e) {
    if (isRetry) return;
    $("route-cards").innerHTML = "";
    $("route-note").textContent = "";
    routeLayer && routeLayer.clearLayers();
    wxLayer && wxLayer.clearLayers();
    $("route-note").textContent = String(e.message || "Routing unavailable");
    toast(String(e.message || "Routing unavailable") + (typeof savedTrips === "function" && savedTrips().length ? " — you can open a 💾 Saved trip" : ""));
  }
}

// Impact level of a stretch, always on the absolute scale (Low <30, Medium 30–54, High 55+).
function levelScale() { return {}; }
function levelOf(score) { return score < 30 ? "low" : score < 55 ? "med" : "high"; }
function segEnd(r, i) { return i + 1 < r.segments.length ? r.segments[i + 1].km : r.distance_km; }
function stretchesOf(route) {
  const out = [];
  route.segments.forEach((s, i) => {
    const lvl = segLvl(s), last = out[out.length - 1], end = segEnd(route, i);
    if (last && last.lvl === lvl) { last.to = end; last.i1 = i; last.peak = Math.max(last.peak, s.score); s.features.forEach(f => last.f.add(f)); }
    else out.push({ lvl, from: s.km, to: end, i0: i, i1: i, peak: s.score, time: s.time, f: new Set(s.features) });
  });
  return out;
}

function drawRoutes(fit) {
  const d = routeData;
  if (!d || !d.routes.length || isTransit()) return;
  alongMarkers = [];
  const sel = d.routes[selRoute];
  const sc = levelScale();
  sel._stretches = stretchesOf(sel);
  if (lmap) {
    routeLayer.clearLayers();
    let bounds = null;
    // other routes: grey dashed, clickable
    d.routes.forEach((r, i) => {
      if (i === selRoute) return;
      const all = r.segments.flatMap((s, j) => j ? s.coords.slice(1) : s.coords);
      L.polyline(all, { color: "#6B6B68", weight: 5, opacity: 0.55, dashArray: "8 8" })
        .bindTooltip(`Route ${i + 1} — tap to select`, { sticky: true })
        .on("click", ev => { L.DomEvent.stopPropagation(ev); selRoute = i; cursorIdx = 0; drawRoutes(false); })
        .addTo(routeLayer);
    });
    // selected route: highlighted zone + white casing + coloured line, segment by segment
    segBounds = [];
    sel.segments.forEach(s => L.polyline(s.coords, { color: mColor(metric, mVal(metric, s)), weight: 26,
      opacity: 0.22, lineCap: "round", interactive: false }).addTo(routeLayer));
    sel.segments.forEach(s => L.polyline(s.coords, { color: "#fff", weight: 11, opacity: 1, lineCap: "round", interactive: false }).addTo(routeLayer));
    sel.segments.forEach((s, j) => {
      const line = L.polyline(s.coords, { color: mColor(metric, mVal(metric, s)), weight: 7, opacity: 1, lineCap: "round" })
        .bindPopup((s._sec ? sectionHead(s._sec) : "") + cellPopup(s, `${s.km} km along · around ${esc(s.time)}`))
        .on("click", () => setCursor(j, false))
        .addTo(routeLayer);
      segBounds[j] = line.getBounds();
      bounds = bounds ? bounds.extend(line.getBounds()) : line.getBounds();
    });
    // distance markers
    const step = niceStep(sel.distance_km);
    let nextKm = step;
    sel.segments.forEach(s => {
      if (s.km >= nextKm) {
        L.marker(s.coords[0], { interactive: false, icon: L.divIcon({ className: "", iconSize: [44, 16], iconAnchor: [-6, 8],
          html: `<div class="kmlbl">${Math.round(s.km * 10) / 10} km</div>` }) }).addTo(routeLayer);
        nextKm = Math.floor(s.km / step) * step + step;
      }
    });
    // affected areas + markers for places along the route
    if (layerOn.places) sel.along.forEach((a, idx) => {
      if (a.kind === "major_road") return;   // shown by the route colours + list, not pins
      if (a.kind.startsWith("r_")) return;   // community reports have their own live layer
      if (a.radius_m) {
        L.circle([a.lat, a.lon], { radius: a.radius_m, color: a.good ? "#2E9E5B" : "#D64532", weight: 1.5,
          dashArray: "4 4", fillOpacity: 0.12, interactive: false }).addTo(routeLayer);
      }
      alongMarkers[idx] = L.marker([a.lat, a.lon], { icon: featPin(a.icon, a.good), zIndexOffset: 500 })
        .bindPopup(`<div class="mpop"><b>${a.icon} ${esc(a.label)}</b>${a.name ? `<div>${esc(a.name)}</div>` : ""}
          <div style="color:${a.good ? "#2E9E5B" : "#D64532"};margin-top:4px;">${a.good ? "✓" : "⚠"} ${esc(a.why)}</div>
          <div class="mpop-m">${a.km} km along · around ${esc(a.time)}${a.length_km ? ` · ${a.length_km} km stretch` : ""}</div></div>`)
        .addTo(routeLayer);
    });
    // stretches to avoid get a pulsing red outline; tap for the reasons
    (sel.sections || []).filter(x => x.level === "avoid").forEach(sec => {
      const coords = sel.segments.slice(sec.i0, sec.i1 + 1).flatMap((sg, j) => j ? sg.coords.slice(1) : sg.coords);
      L.polyline(coords, { color: "#D64532", weight: 22, opacity: 0.4, dashArray: "2 10", lineCap: "round", className: "risk-line" })
        .bindPopup(sectionPopup(sec)).addTo(routeLayer);
    });
    if (fit && bounds) {
      lmap.fitBounds(bounds.pad(0.08));
      // the map may have just become visible or changed size: re-measure, then fit again
      setTimeout(() => { lmap.invalidateSize(); lmap.fitBounds(bounds.pad(0.08)); }, 120);
    }
  }
  drawLegend();
  drawWeatherStops();
  if (layerOn.places) loadPlaces();
  if (layerOn.fires && typeof loadFires === "function") loadFires();
  renderProfile(sel, sc);
  renderVerdictBar(sel);
  renderCards(sel);
  $("time-machine").innerHTML = "";
  renderGroupNote(d);
  setCursor(Math.min(cursorIdx, sel.segments.length - 1), false, true);
  const street = { ready: "Street-level details from OpenStreetMap are included.",
    loading: "⏳ Loading street-level details along this route (first time can take 1–2 minutes)… the map updates by itself.",
    error: "⚠️ The OpenStreetMap server is busy, so places along the route (signals, markets, parks…) couldn't be loaded. Route colours still use live weather and air data.",
    too_large: "Route too long for street-level details." }[d.street_level] || "";
  $("route-note").textContent = `${d.mode_label}, leaving ${d.depart_local}. ${d.note} ${street} ${d.resolution_note} ${d.stations ? d.stations.note : ""}`;
  if (d.street_level === "error") {
    const b = document.createElement("button");
    b.className = "btn ghost"; b.style.marginTop = "6px"; b.style.display = "block";
    b.textContent = "↻ Retry loading places (wait ~2 min after a failure)";
    b.onclick = () => planRoute();
    $("route-note").appendChild(b);
  }
}
function niceStep(km) {
  const raw = km / 6;
  return [0.5, 1, 2, 5, 10, 20, 25, 50].find(s => s >= raw) || 100;
}
// Impact profile chart: score along the journey
function renderProfile(r, sc) {
  $("journey").hidden = false;
  const W = 360, H = 130, padL = 26, padB = 22, padT = 22, plotW = W - padL - 6, plotH = H - padB - padT;
  const total = r.distance_km || 1;
  const ymax = Math.max(30, Math.ceil(Math.max(...r.segments.map(s => s.score)) / 10) * 10 + 10);
  const x = km => padL + (km / total) * plotW;
  const y = v => padT + plotH - (v / ymax) * plotH;
  const bars = r.segments.map((s, i) => {
    const lvl = segLvl(s);
    return `<rect class="pbar" data-i="${i}" x="${x(s.km).toFixed(1)}" y="${y(s.score).toFixed(1)}" width="${Math.max(1, x(segEnd(r, i)) - x(s.km) - 0.5).toFixed(1)}" height="${(padT + plotH - y(s.score)).toFixed(1)}" fill="${LEVELS[lvl].c}"/>`;
  }).join("");
  const icons = r.along.map(a => `<text x="${x(a.km).toFixed(1)}" y="14" font-size="12" text-anchor="middle">${a.icon}</text>`).join("");
  const grid = [0, Math.round(ymax / 2), ymax].map(v =>
    `<line x1="${padL}" x2="${W - 6}" y1="${y(v)}" y2="${y(v)}" class="pgrid"/><text x="${padL - 4}" y="${y(v) + 3}" class="paxis" text-anchor="end">${v}</text>`).join("");
  const last = r.segments[r.segments.length - 1];
  $("profile").innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" class="psvg" id="psvg" role="img" aria-label="Impact score along the route">
      ${grid}${bars}${icons}
      <line id="pcur" x1="0" x2="0" y1="${padT - 4}" y2="${padT + plotH}" class="pcur"/>
      <text x="${padL}" y="${H - 6}" class="paxis">0 km · ${esc(r.segments[0].time)}</text>
      <text x="${W - 6}" y="${H - 6}" class="paxis" text-anchor="end">${total} km · ${esc(last.time)}</text>
      <rect x="${padL}" y="0" width="${plotW}" height="${H}" fill="transparent" id="phit"/>
    </svg>
    <div class="muted" style="margin-top:2px;">Bar height = impact score at that point of the journey. Hover or tap the chart to see it on the map.</div>`;
  $("profile")._x = { padL, plotW, total };
  const hit = $("phit");
  const pick = ev => {
    const rect = $("psvg").getBoundingClientRect();
    const px = ((ev.touches ? ev.touches[0].clientX : ev.clientX) - rect.left) / rect.width * W;
    const km = (px - padL) / plotW * total;
    const i = r.segments.findIndex((s, j) => j + 1 === r.segments.length || r.segments[j + 1].km > km);
    setCursor(Math.max(0, i), false);
  };
  hit.addEventListener("mousemove", pick);
  hit.addEventListener("touchmove", ev => { pick(ev); ev.preventDefault(); }, { passive: false });
  hit.addEventListener("click", ev => { pick(ev); if (lmap && segBounds[cursorIdx]) lmap.panTo(segBounds[cursorIdx].getCenter()); });
  $("jslider").max = r.segments.length - 1;
}
function setCursor(i, pan, quiet) {
  const r = routeData && routeData.routes[selRoute];
  if (!r || !r.segments[i]) return;
  cursorIdx = i;
  const s = r.segments[i], lvl = segLvl(s), end = segEnd(r, i);
  const px = $("profile")._x;
  if (px) {
    const cx = px.padL + ((s.km + end) / 2 / px.total) * px.plotW;
    const cur = $("pcur"); if (cur) { cur.setAttribute("x1", cx); cur.setAttribute("x2", cx); }
    document.querySelectorAll(".pbar").forEach(b => b.classList.toggle("on", +b.dataset.i === i));
  }
  $("jslider").value = i;
  if (lmap) {
    cursorLayer.clearLayers();
  }
  if (playTimer || liveWatch != null) voiceTick(r, i);
  if (quiet && i === 0 && !playTimer) { $("jinfo").innerHTML = journeySummary(r); return; }
  if (lmap) {
    const mid = s.coords[Math.floor(s.coords.length / 2)];
    L.polyline(s.coords, { color: "#1a1a1a", weight: 13, opacity: 0.35, interactive: false }).addTo(cursorLayer);
    L.marker(mid, { interactive: false, zIndexOffset: 1200, icon: L.divIcon({ className: "", iconSize: [22, 22], iconAnchor: [11, 11],
      html: `<div class="jdot" style="background:${mColor(metric, mVal(metric, s))};"></div>` }) }).addTo(cursorLayer);
    if (pan && !lmap.getBounds().contains(mid)) lmap.panTo(mid);
  }
  $("jinfo").innerHTML = `
    <div class="jrow"><span class="jlvl" style="background:${LEVELS[lvl].c};">${LEVELS[lvl].n}</span>
      <b>${s.km}–${Math.round(end * 100) / 100} km</b> · around ${esc(s.time)}</div>
    <div class="jgrid">
      <span>${s.icon || ""} <b>${esc(s.condition || "")}</b></span>
      <span>🌡️ <b>${s.temperature}°C</b> · feels ${s.apparent_temperature}°</span>
      <span>☔ <b>${s.rain_prob ?? "—"}%</b></span><span>💨 <b>${s.wind_speed}</b> km/h</span>
      <span>☀️ UV <b>${s.uv_index}</b></span><span>🌫️ PM2.5 <b>${s.pm25 ?? "—"}</b></span><span>📊 AQI <b>${s.aqi ?? "—"}</b></span>
    </div>
    ${s._sec ? `<div class="sec-why">${s._sec.reasons.length ? s._sec.reasons.map(x => `${SAFE_IC[x.level]} ${esc(x.text)} <b>${esc(x.value)}</b>`).join("<br>") : "✅ All assessed values within official limits here."}</div>` : ""}
    ${s.features.length ? `<div class="muted">Here: ${s.features.map(esc).join(" · ")}</div>` : ""}`;
}
function journeySummary(r) {
  const bad = (r.sections || []).filter(x => x.level !== "safe");
  if (!bad.length) return `<div class="muted">✅ No stretch of this route crosses an official limit. Press ▶ to follow the journey.</div>`;
  return `<div class="jrow"><b>Parts of this route to watch</b></div>` + bad.slice(0, 4).map(x =>
    `<div class="jhot" data-i0="${x.i0}"><span class="jlvl" style="background:${LEVELS[SAFE_LVL[x.level]].c};">${LEVELS[SAFE_LVL[x.level]].n}</span>
      ${x.from_km}–${x.to_km} km · ${esc(x.time)} <span class="muted">· ${x.reasons.map(y => esc(y.text.split(" — ")[0].split(" (")[0])).join(", ")}</span></div>`).join("") +
    `<div class="muted" style="margin-top:4px;">Tap one to see it on the map, or press ▶ to follow the journey.</div>`;
}
document.addEventListener("click", ev => {
  const h = ev.target.closest(".jhot");
  if (!h) return;
  const i = +h.dataset.i0;
  setCursor(i, true);
  if (lmap && segBounds[i]) { lmap.fitBounds(segBounds[i].pad(1.5)); mapIntoView(); }
});
function togglePlay() {
  if (playTimer) return stopPlay();
  const r = routeData && routeData.routes[selRoute];
  if (!r) return;
  if (cursorIdx >= r.segments.length - 1) cursorIdx = 0;
  $("play-btn").textContent = "⏸ Pause";
  if (cursorIdx === 0) spoken.clear();
  mapIntoView();
  setCursor(cursorIdx, true);
  playTimer = setInterval(() => {
    if (cursorIdx >= r.segments.length - 1) return stopPlay();
    setCursor(cursorIdx + 1, true);
  }, voiceOn ? 1400 : 450);
}
function stopPlay() {
  clearInterval(playTimer); playTimer = null;
  const b = $("play-btn"); if (b) b.textContent = "▶ Play journey";
}

function rangeTxt(a, unit) { return !a ? "—" : a[0] === a[1] ? `${a[0]}${unit}` : `${a[0]}–${a[1]}${unit}`; }
function sectionHead(sec) {
  const L_ = LEVELS[SAFE_LVL[sec.level]];
  return `<div class="mpop"><b style="color:${L_.c};">${SAFE_IC[sec.level]} ${L_.n}: ${sec.from_km}–${sec.to_km} km</b> · from ${esc(sec.time)}
    ${sec.reasons.map(x => `<div>${SAFE_IC[x.level]} ${esc(x.text)} — <b>${esc(x.value)}</b></div>`).join("")}</div>`;
}
const sectionPopup = sec => sectionHead(sec) + `<div class="mpop-m" style="padding:0 6px 6px;">Official limits · live forecast for when you pass</div>`;
// One line above the map: the verdict for the route shown.
function renderVerdictBar(r) {
  const el = $("risk-bar"), sf = r.safety;
  if (!el || !sf) return;
  el.hidden = false;
  el.className = "risk-bar v-" + sf.level;
  const top = sf.reasons.find(x => x.level === sf.level) || sf.reasons[0];
  el.innerHTML = `<b>${SAFE_IC[sf.level]} Route ${selRoute + 1}: ${esc(sf.headline)}</b>
    <span>${sf.km.safe} km safe · ${sf.km.caution} km caution · ${sf.km.avoid} km avoid</span>
    ${sf.level !== "safe" && top ? `<span class="muted">${esc(top.text.split(":")[0])}</span>` : ""}
    <button class="link-btn" onclick="sideTab('analysis')">Why?</button>`;
}
function rangeTxt(a, unit) { return !a ? "—" : a[0] === a[1] ? `${a[0]}${unit}` : `${a[0]}–${a[1]}${unit}`; }
function routeStats(r) {
  const st = stretchesOf(r), tot = r.distance_km || 1;
  let pmSum = 0, pmKm = 0;
  r.segments.forEach((sg, i) => { if (sg.pm25 != null) { const k = segEnd(r, i) - sg.km; pmSum += sg.pm25 * k; pmKm += k; } });
  return { st, pmAvg: pmKm ? Math.round(pmSum / pmKm * 10) / 10 : null,
    high: Math.round(st.filter(x => x.lvl === "high").reduce((a, x) => a + (x.to - x.from), 0) / tot * 100) };
}
function renderCards(sel) {
  const d = routeData, R = d.routes, S = R.map(routeStats);
  // [label, value per route, smallest difference that matters, formatter]
  const kmTol = Math.max(0.5, 0.1 * Math.min(...R.map(r => r.distance_km)));
  const rows = [
    ["Verdict", R.map(r => LEVEL_ORDER_N[r.safety.level]), 1, v => `<span class="lv lv-${["safe", "caution", "avoid"][v]}">${["Safe", "Caution", "Avoid"][v]}</span>`],
    ["Km to avoid", R.map(r => r.safety.km.avoid), kmTol, v => `${v} km`],
    ["Km needing caution", R.map(r => r.safety.km.caution), kmTol, v => `${v} km`],
    ["Travel time", R.map(r => r.duration_min), 2, v => fmtDur(v)],
    ["Distance", R.map(r => r.distance_km), 0.5, v => `${v} km`],
    ["Avg PM2.5", S.map(x => x.pmAvg), 2, v => `${v} µg/m³`],
    ["Highest AQI", R.map(r => r.weather.aqi && r.weather.aqi[1]), 5, v => `${v}`],
    ["Hottest feels-like", R.map(r => r.weather.feels && r.weather.feels[1]), 1, v => `${v}°C`],
    ["Max rain chance", R.map(r => r.weather.rain_prob_max), 10, v => `${v}%`],
    ["Max UV", R.map(r => r.weather.uv_max), 1, v => `${v}`],
    ["Max wind", R.map(r => r.weather.wind_max), 5, v => `${v} km/h`],

    ...(R[0].receipt.outdoors ? [["PM2.5 breathed", R.map(r => r.receipt.pm25_ug), Math.max(5, 0.1 * Math.min(...R.map(r => r.receipt.pm25_ug || 0))), v => `${v} µg`]] : []),
  ];
  // Mark the best value only when it is meaningfully better than at least one other route.
  const bestSet = (vals, tol) => { const ok = vals.filter(v => v != null); if (R.length < 2 || ok.length < 2) return () => false;
    const m = Math.min(...ok); if (!ok.some(v => v - m >= tol)) return () => false; return v => v != null && v - m < tol; };
  const sf = sel.safety, tot = sel.distance_km || 1;
  const analysis = `
    <div class="stitle" style="margin-top:1rem;">Route Safety Analysis</div>
    <div class="card safety v-${sf.level}">
      ${d.recommendation ? `<div class="rec">${esc(d.recommendation.text)}</div>` : ""}
      <div class="verdict"><span class="vic lv-${sf.level}"><svg class="ic"><use href="#i-shield"/></svg></span><div><b>Route ${selRoute + 1}: ${esc(sf.headline)}</b>
        <div class="muted">${sel.distance_km} km · ${fmtDur(sel.duration_min)} · leaving ${esc(d.depart_local)}</div></div></div>
      <div id="best-time"></div>
      <div class="lvlstrip big">${sel.sections.map(x => `<i style="width:${(x.km / tot * 100).toFixed(2)}%;background:${LEVELS[SAFE_LVL[x.level]].c};" title="${x.from_km}–${x.to_km} km ${x.level}"></i>`).join("")}</div>
      <div class="muted" style="margin:2px 0 8px;">
        <span style="color:${LEVELS.low.c};">■</span> Safe ${sf.km.safe} km (${sf.share.safe}%) ·
        <span style="color:${LEVELS.med.c};">■</span> Caution ${sf.km.caution} km (${sf.share.caution}%) ·
        <span style="color:${LEVELS.high.c};">■</span> Avoid ${sf.km.avoid} km (${sf.share.avoid}%)</div>
      <div class="why-h">Why</div>
      <ul class="why">${sf.reasons.map(x => `<li class="w-${x.level}">${SAFE_IC[x.level]} ${esc(x.text)}</li>`).join("")}</ul>
      <div id="fire-box" class="fire-box"></div>
      <div class="why-h">Section by section</div>
      <div class="secs">${sel.sections.map(x => `<div class="sec" data-sec="${x.i0}">
        <span class="sec-l" style="background:${LEVELS[SAFE_LVL[x.level]].c};">${LEVELS[SAFE_LVL[x.level]].n}</span>
        <span class="sec-km">${x.from_km}–${x.to_km} km</span><span class="muted">${esc(x.time)}</span>
        <span class="sec-r">${x.reasons.length ? x.reasons.map(y => `${esc(y.text.split(" — ")[0].split(" (")[0])} <b>${esc(y.value)}</b>`).join(" · ")
          : `AQI ${rangeTxt(x.values.aqi, "")} · feels ${rangeTxt(x.values.feels, "°")} · rain ${rangeTxt(x.values.rain_prob, "%")}`}</span></div>`).join("")}</div>
      <div style="margin-top:8px;">${typeof savedView !== "undefined" && savedView ? "" : `<button class="btn ghost" onclick="saveTrip()">Save for offline</button>`}</div>
      <div class="muted" style="margin-top:6px;">Rated with official limits only (CPCB NAQI, India NAAQS, NOAA heat index, WHO UV, rain intensity, WMO storm codes, Beaufort wind),
        using the live forecast for the time you reach each point. <button class="link-btn" onclick="openDataInfo()">Data sources</button></div>
    </div>`;
  $("route-cards").innerHTML = analysis;
  const short = R.length > 1 ? rows.slice(0, 6) : rows.slice(0, 5);
  $("compare-box").innerHTML = `
    <div class="card cmp-card">
      ${R.length < 2 ? `<div class="muted" style="margin-bottom:6px;">Only one real route was found for this trip, so there's nothing to compare.</div>` : ""}
      <table class="cmp">
        <thead><tr><th></th>${R.map((r, i) => `<th class="${i === selRoute ? "sel" : ""}" data-ri="${i}">
          Route ${i + 1}<div>${r.recommended ? "Recommended" : ""}${r.recommended && r.fastest ? "<br>" : ""}${r.fastest ? "Fastest" : ""}</div>
          <div class="lvlstrip">${S[i].st.map(x => `<i style="width:${((x.to - x.from) / (r.distance_km || 1) * 100).toFixed(2)}%;background:${LEVELS[x.lvl].c};"></i>`).join("")}</div>
          ${i === selRoute ? `<span class="badge bs">On map</span>` : `<span class="badge bw">Show</span>`}</th>`).join("")}</tr></thead>
        <tbody>${rows.map(([lab, vals, tol, f], k) => { const isBest = bestSet(vals, tol);
          return `<tr class="${k >= short.length ? "cmp-x" : ""}"><td>${lab}</td>${vals.map((v, i) => `<td class="${i === selRoute ? "sel" : ""} ${isBest(v) ? "best" : ""}" data-ri="${i}">${v == null ? "—" : f(v)}</td>`).join("")}</tr>`; }).join("")}
        </tbody></table>
      ${rows.length > short.length ? `<button class="link-btn cmp-more" onclick="this.closest('.cmp-card').classList.toggle('all');this.textContent=this.closest('.cmp-card').classList.contains('all')?'Fewer details':'All weather details (${rows.length - short.length} more)'">All weather details (${rows.length - short.length} more)</button>` : ""}
      <div class="muted" style="margin-top:6px;">Green ✓ = clearly better than another route (tiny differences aren't marked). Values are the live forecast for the time you'd pass each point.
        ${d.mode === "car" ? "Outdoor values — inside a vehicle depends on windows and AC." : ""}</div>
    </div>`;
  $("more-box").innerHTML = `
    ${receiptHtml(sel, selRoute)}
    ${sel.along.length ? `<div class="along-line">📍 ${sel.along.length} places along Route ${selRoute + 1} are marked on the map
      <span>${Object.entries(sel.along.reduce((o, a) => (o[a.icon] = (o[a.icon] || 0) + 1, o), {})).map(([ic, n]) => `${ic}${n}`).join(" ")}</span>
      <button class="rpt-open" data-report>📄 Report</button></div>` : ""}`;
  const box = $("road-side");
  box.querySelectorAll("[data-sec]").forEach(el => el.addEventListener("click", () => {
    const sec = sel.sections.find(x => x.i0 === +el.dataset.sec);
    if (!lmap || !sec) return;
    lmap.fitBounds(L.latLngBounds(sel.segments.slice(sec.i0, sec.i1 + 1).flatMap(sg => sg.coords)).pad(0.5));
    setCursor(sec.i0, false); mapIntoView();
  }));
  box.querySelectorAll("[data-ri]").forEach(el => el.addEventListener("click", () => {
    const i = +el.dataset.ri;
    if (i !== selRoute) { selRoute = i; cursorIdx = 0; stopPlay(); drawRoutes(true); }
  }));
  const rc = box.querySelector(".receipt");
  if (rc) rc.addEventListener("click", ev => {
    if (ev.target.closest("[data-take]")) takeTrip(sel);
    if (ev.target.closest("[data-share]")) shareReceipt(sel);
  });
  const rp = box.querySelector("[data-report]");
  if (rp) rp.onclick = () => openPlacesReport(sel);
  if (typeof routeFires === "function") routeFires(sel);
  renderBestTime(d.best_time);
}

// ── DATA SOURCES & ACCURACY ─────────────────────────────
function openDataInfo() {
  const st = stationNote || "Set IIP_WAQI_TOKEN on the server to show measured station readings.";
  const row = (what, src, res, upd, conf, lim) => `<tr><td><b>${what}</b></td><td>${src}</td><td>${res}</td><td>${upd}</td><td>${conf}</td><td>${lim}</td></tr>`;
  openSheet("ℹ️ Data sources & accuracy", `
    <p class="muted">Last data refresh: <b>${esc(dataAge() || "—")}</b>. Data is re-fetched every 10 minutes. Nothing on the map is simulated:
      if a source can't be reached the app says so.</p>
    <div class="tbl-wrap"><table class="dtab">
      <tr><th>Indicator</th><th>Source</th><th>Resolution</th><th>Updates</th><th>Confidence</th><th>Limitations</th></tr>
      ${row("Temperature, feels-like, humidity", "Open-Meteo (national weather-service models)", "~2–11 km", "Hourly model runs", "High", "Model value for the grid square, not your street; cities can be 1–3 °C warmer.")}
      ${row("Rain chance, sky", "Open-Meteo ensemble / models", "~2–11 km", "Hourly", "Medium", "Showers are hard to place exactly; treat % as a chance, not a promise.")}
      ${row("Wind", "Open-Meteo", "~2–11 km", "Hourly", "Medium–high", "10 m height; buildings change it at street level.")}
      ${row("UV index", "Open-Meteo (with cloud cover)", "~11 km", "Hourly", "High in clear sky, medium with clouds", "Shade and reflections not included.")}
      ${row("PM2.5 / PM10, AQI", "CAMS air-quality model (Copernicus/ECMWF) via Open-Meteo", "~10–45 km", "Model runs ~twice a day", "Medium", "A model, not a sensor: misses local spikes (traffic, burning). AQI = India NAQI from 24-h means.")}
      ${row("📡 Station AQI", "Official monitoring stations via aqicn.org", "Point", "~Hourly", "High (measured)", esc(st))}
      ${row("Routes, places", "OSRM, OpenStreetMap", "Street", "OSM community edits", "High", "Places are context only — they never change the numbers.")}
      ${row("Community reports", "App users", "Point", "Live, expire", "Unverified", "Shown as reports; never change the numbers.")}
    </table></div>
    <p class="muted"><b>Heatmap:</b> colours between data points are blended (bilinear interpolation) for readability. Tapping the map always
      shows the actual values of the nearest data point. <b>Risk alerts</b> use only official thresholds (CPCB NAQI, India NAAQS, NOAA heat index, WHO UV, WMO codes).</p>`);
}
function openSheet(title, html) {
  let el = $("sheet");
  if (!el) { el = document.createElement("div"); el.id = "sheet"; el.className = "sheet"; document.body.appendChild(el); }
  el.innerHTML = `<div class="sheet-in"><div class="sheet-h"><b>${title}</b><button class="btn ghost" onclick="$('sheet').hidden=true">✕</button></div>${html}</div>`;
  el.hidden = false;
  el.onclick = ev => { if (ev.target === el) el.hidden = true; };
}

// ── HISTORICAL TRENDS ───────────────────────────────────
let histDays = 30, histAt = null;
document.addEventListener("click", ev => {
  const b = ev.target.closest("[data-hist]");
  if (b) { const [la, lo] = b.dataset.hist.split(",").map(Number); openHistory(la, lo); }
});
async function openHistory(lat, lon, days) {
  histAt = [lat, lon]; if (days) histDays = days;
  openSheet("📈 How conditions changed here", `<div class="skel" style="height:180px;border-radius:12px;"></div>`);
  try {
    const h = await GET(`/api/history?lat=${lat.toFixed(4)}&lon=${lon.toFixed(4)}&days=${histDays}`);
    $("sheet").querySelector(".sheet-in").innerHTML = histHtml(h, lat, lon);
  } catch (e) {
    $("sheet").querySelector(".sheet-in").innerHTML = `<div class="sheet-h"><b>📈 Trends</b><button class="btn ghost" onclick="$('sheet').hidden=true">✕</button></div>
      <p>${esc(e.message || "History unavailable right now.")} Nothing estimated is shown.</p>`;
  }
}
function histHtml(h, lat, lon) {
  const D = h.days, W = 520, H = 190, pl = 34, pr = 34, pt = 12, pb = 24, pw = W - pl - pr, ph = H - pt - pb;
  const pm = D.map(d => d.pm25), tmax = D.map(d => d.temp_max), tmin = D.map(d => d.temp_min);
  const pmMax = Math.max(60, ...pm.filter(v => v != null)) * 1.1;
  const tv = [...tmax, ...tmin].filter(v => v != null), tLo = Math.floor(Math.min(...tv) - 2), tHi = Math.ceil(Math.max(...tv) + 2);
  const x = i => pl + (i + 0.5) / D.length * pw, bw = Math.max(2, pw / D.length - 2);
  const yp = v => pt + ph - v / pmMax * ph, yt = v => pt + ph - (v - tLo) / (tHi - tLo) * ph;
  const line = (arr, col) => { let p = ""; arr.forEach((v, i) => { if (v != null) p += (p && arr[i - 1] != null ? "L" : "M") + x(i).toFixed(1) + "," + yt(v).toFixed(1); });
    return `<path d="${p}" fill="none" stroke="${col}" stroke-width="2"/>`; };
  const bars = D.map((d, i) => d.pm25 == null ? "" : `<rect x="${(x(i) - bw / 2).toFixed(1)}" y="${yp(d.pm25).toFixed(1)}" width="${bw.toFixed(1)}" height="${(pt + ph - yp(d.pm25)).toFixed(1)}" fill="${mColor("pm25", d.pm25)}" opacity=".85"><title>${d.date}: PM2.5 ${d.pm25} µg/m³ · AQI ${d.aqi ?? "—"} · ${d.temp_min}–${d.temp_max}°C · rain ${d.rain_mm ?? "—"} mm</title></rect>`).join("");
  const lim = `<line x1="${pl}" x2="${W - pr}" y1="${yp(60)}" y2="${yp(60)}" stroke="#C94B2F" stroke-dasharray="4 4"/><text x="${pl + 4}" y="${yp(60) - 3}" class="paxis" fill="#C94B2F">India 24-h limit 60</text>`;
  const ok = D.filter(d => d.pm25 != null), bad = ok.filter(d => d.aqi > 100).length;
  const worst = ok.length ? ok.reduce((a, b) => b.pm25 > a.pm25 ? b : a) : null, best = ok.length ? ok.reduce((a, b) => b.pm25 < a.pm25 ? b : a) : null;
  const last7 = ok.slice(-7), prev = ok.slice(0, -7);
  const avg = a => a.length ? a.reduce((s, d) => s + d.pm25, 0) / a.length : null;
  const trend = last7.length && prev.length ? Math.round((avg(last7) / avg(prev) - 1) * 100) : null;
  const rain = D.reduce((s, d) => s + (d.rain_mm || 0), 0);
  const fmtD = s => new Date(s + "T00:00").toLocaleDateString([], { day: "numeric", month: "short" });
  return `<div class="sheet-h"><b>📈 Past ${D.length} days near ${lat.toFixed(3)}, ${lon.toFixed(3)}</b><button class="btn ghost" onclick="$('sheet').hidden=true">✕</button></div>
    <div class="chips" style="margin:4px 0 8px;">${[7, 30, 90].map(n => `<div class="chip mchip ${n === histDays ? "on" : ""}" onclick="openHistory(${lat},${lon},${n})">${n} days</div>`).join("")}</div>
    <div class="hstats">
      <div><b>${h.pm25_mean ?? "—"}</b><span>avg PM2.5 µg/m³</span></div>
      <div><b>${bad}</b><span>days AQI &gt; 100</span></div>
      <div><b>${trend == null ? "—" : (trend > 0 ? "▲ " : "▼ ") + Math.abs(trend) + "%"}</b><span>last 7 days vs before</span></div>
      <div><b>${Math.round(rain)} mm</b><span>total rain</span></div>
    </div>
    <svg viewBox="0 0 ${W} ${H}" class="psvg" role="img" aria-label="Daily PM2.5 and temperature">
      ${lim}${bars}${line(tmax, "#F97316")}${line(tmin, "#3E7CC4")}
      <text x="${pl - 4}" y="${pt + 8}" class="paxis" text-anchor="end">${Math.round(pmMax)}</text><text x="${pl - 4}" y="${pt + ph}" class="paxis" text-anchor="end">0</text>
      <text x="${W - pr + 4}" y="${pt + 8}" class="paxis">${tHi}°</text><text x="${W - pr + 4}" y="${pt + ph}" class="paxis">${tLo}°</text>
      <text x="${pl}" y="${H - 6}" class="paxis">${D.length ? fmtD(D[0].date) : ""}</text><text x="${W - pr}" y="${H - 6}" class="paxis" text-anchor="end">${D.length ? fmtD(D[D.length - 1].date) : ""}</text>
    </svg>
    <div class="muted">Bars: daily mean PM2.5 (colour = India NAQI band) · <span style="color:#F97316">━</span> max temp · <span style="color:#3E7CC4">━</span> min temp. Hover a bar for the day.
      ${worst ? `Worst day ${fmtD(worst.date)} (${worst.pm25} µg/m³), cleanest ${fmtD(best.date)} (${best.pm25}).` : ""}
      ${ok.length < D.length ? ` ${D.length - ok.length} day(s) had incomplete air data and are left blank.` : ""}</div>
    <p class="muted" style="margin-top:6px;">Sources: ${esc(h.sources.weather)}; ${esc(h.sources.air)}.</p>`;
}

// ── SIDE PANEL ──────────────────────────────────────────
function showSide(which) {
  $("side-empty").hidden = which !== "empty";
  $("road-side").hidden = which !== "road";
  $("transit-side").hidden = which !== "transit";
  $("risk-bar").hidden = which !== "road" || !routeData;
}
function sideTab(name) {
  document.querySelectorAll("#side-tabs .stab").forEach(b => b.classList.toggle("on", b.dataset.side === name));
  document.querySelectorAll("#road-side .side-pane").forEach(p => p.hidden = p.dataset.pane !== name);
  if (innerWidth < 1000) $("side-tabs").scrollIntoView({ behavior: "smooth", block: "start" });
}
document.querySelectorAll("#side-tabs .stab").forEach(b => b.addEventListener("click", () => sideTab(b.dataset.side)));
// On phones the map is above the panel: bring it back into view when something is picked on it.
function mapIntoView() {
  const r = $("lmap").getBoundingClientRect();
  if (r.top < 0 || r.bottom > innerHeight) $("lmap").scrollIntoView({ behavior: "smooth", block: "center" });
}

// ── BEST TIME TO LEAVE ──────────────────────────────────
// Every departure in the next 12 hours, rated like the route analysis (official limits, forecast for the
// time you pass each stretch). Bar colour = rating; tap a bar to plan for that time.
function renderBestTime(bt) {
  const box = $("best-time");
  if (!box) return;
  if (!bt || !bt.slots || !bt.slots.length) { box.innerHTML = ""; return; }
  const dist = routeData.routes[0].distance_km || 1, cur = +$("depart").value;
  const col = { safe: "var(--safe)", caution: "var(--caution)", avoid: "var(--avoid)" };
  const pms = bt.slots.map(x => x.pm25).filter(v => v != null), lo = Math.min(...pms), hi = Math.max(...pms);
  const h = x => {
    const bad = (x.avoid_km * 2 + x.caution_km) / dist;                       // share of the trip with problems
    const air = hi > lo && x.pm25 != null ? (x.pm25 - lo) / (hi - lo) : 0;    // relative PM2.5 within the window
    return Math.round(28 + Math.min(1, bad) * 60 + air * 12);
  };
  const tip = x => `${x.label}: ${x.level === "safe" ? "Safe" : x.level === "caution" ? "Caution" : "Avoid"}` +
    (x.avoid_km ? ` · ${x.avoid_km} km to avoid` : "") + (x.caution_km ? ` · ${x.caution_km} km caution` : "") +
    (x.pm25 != null ? ` · PM2.5 ${x.pm25}` : "") + (x.why_text.length ? ` · ${x.why_text.join(", ")}` : "") + ` · arrive ${x.arrive}`;
  const mid = bt.slots[Math.floor(bt.slots.length / 2)], last = bt.slots[bt.slots.length - 1];
  const pickAt = bt.now_is_best ? bt.slots[0].depart_in : bt.best.depart_in;      // the time we actually suggest
  box.innerHTML = `<div class="btime">
    <div class="btime-h"><svg class="ic"><use href="#i-clock"/></svg>Best time to leave</div>
    <div class="btime-t">${esc(bt.text)}</div>
    <div class="btime-strip" role="list">${bt.slots.map(x => `<button role="listitem" title="${esc(tip(x))}" aria-label="${esc(tip(x))}"
      class="${x.depart_in === pickAt ? "best" : ""} ${x.depart_in === cur ? "cur" : ""}"
      style="height:${h(x)}%;background:${col[x.level]};" data-bt="${x.depart_in}" data-lbl="${esc(x.label)}"></button>`).join("")}</div>
    <div class="btime-axis"><span>Now</span><span>${esc(mid.label)}</span><span>${esc(last.label)}</span></div>
    ${!bt.now_is_best && bt.best.depart_in !== cur ? `<button class="btn" data-bt="${bt.best.depart_in}" data-lbl="${esc(bt.best.label)}">Plan for ${esc(bt.best.label)}</button>` : ""}
    <div class="btime-foot">Each bar is a departure time (every 30 min, next 12 h), rated with the same official limits. Taller = more of the trip needs care or the air is dirtier. Tap a bar to plan for that time.</div>
  </div>`;
  box.querySelectorAll("[data-bt]").forEach(b => b.addEventListener("click", () => setDepart(+b.dataset.bt, b.dataset.lbl)));
}
