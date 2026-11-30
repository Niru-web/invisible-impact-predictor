// ── 📱 OPEN ON YOUR PHONE · 📊 ACCURACY CHECK · 💾 SAVED TRIPS (OFFLINE) ──

// ── Phone: QR code for the same Wi-Fi ──
async function loadPhone() {
  const el = $("phone-card");
  if (!el) return;
  const here = location.hostname, local = here === "localhost" || here === "127.0.0.1";
  try {
    const d = await GET(`/api/lan?port=${location.port || 80}`);
    if (!local && !d.public) {                // opened from another device on the Wi-Fi
      el.innerHTML = `<div class="muted">You're already using the network address <b>${esc(location.host)}</b>. Share it with anyone on the same Wi-Fi.</div>`;
      return;
    }
    if (!d.urls.length) { el.innerHTML = `<div class="muted">This PC isn't connected to a network.</div>`; return; }
    el.innerHTML = `<div class="phone">
        ${d.qr_svg ? `<div class="qr">${d.qr_svg}</div>` : ""}
        <div><div>Scan with the phone camera, or type:</div><div class="lan-url">${esc(d.urls[0])}</div>
          ${d.urls.length > 1 ? `<div class="muted">Other adapters: ${d.urls.slice(1).map(esc).join(", ")}</div>` : ""}
          <div class="muted" style="margin-top:6px;">${esc(d.note)}</div></div></div>`;
  } catch { el.innerHTML = `<div class="muted">Couldn't read this PC's network address.</div>`; }
}

// ── Accuracy check: forecast model vs measured stations ──
async function loadAccuracy() {
  const el = $("acc-card");
  if (!el) return;
  let d;
  try { d = await GET("/api/validation?days=7"); }
  catch (e) { el.innerHTML = `<div class="muted">${esc(e.message)}</div>`; return; }
  if (!d.token) {
    el.innerHTML = `<div>This compares the forecast with <b>real measurements</b> from official monitoring stations, every hour.</div>
      <div class="muted" style="margin-top:6px;">It's off until you add a free aqicn.org token: get one at aqicn.org/data-platform/token and paste it
      into <code>backend/waqi_token.txt</code>. No restart is needed.</div>`;
    return;
  }
  const btn = `<button class="btn ghost" onclick="takeSample(this)">📡 Take a sample now</button>`;
  if (!d.n) {
    el.innerHTML = `<div>No samples yet. A station-vs-forecast sample is taken every hour while the server runs.</div>
      <div style="margin-top:8px;">${btn}</div><div class="muted">${esc(d.note)}</div>`;
    return;
  }
  const enough = d.n >= 12;
  const dir = d.bias > 3 ? "higher than" : d.bias < -3 ? "lower than" : "close to";
  const R = d.rows, W = 520, H = 170, pl = 30, pr = 8, pt = 10, pb = 22, pw = W - pl - pr, ph = H - pt - pb;
  const ymax = Math.max(100, ...R.map(r => Math.max(r.station_aqi, r.model_aqi))) * 1.1;
  const x = i => pl + (R.length < 2 ? pw / 2 : i / (R.length - 1) * pw), y = v => pt + ph - v / ymax * ph;
  const path = k => R.map((r, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(r[k]).toFixed(1)}`).join("");
  const dots = k => R.map((r, i) => `<circle cx="${x(i).toFixed(1)}" cy="${y(r[k]).toFixed(1)}" r="2.5"><title>${esc(r.reading_time)} · ${esc(r.station)}: station ${r.station_aqi}, forecast ${r.model_aqi} (${r.model_pm25} µg/m³)</title></circle>`).join("");
  el.innerHTML = `
    <div class="hstats">
      <div><b>${d.n}</b><span>samples (7 days)</span></div>
      <div><b>±${d.mae}</b><span>avg error, AQI points</span></div>
      <div><b>${d.same_category_pct}%</b><span>same AQI category</span></div>
      <div><b>${d.within_25_pct}%</b><span>within ±25 points</span></div>
    </div>
    <svg viewBox="0 0 ${W} ${H}" class="psvg" role="img" aria-label="Forecast vs measured AQI">
      ${[50, 100, 150].filter(v => v < ymax).map(v => `<line x1="${pl}" x2="${W - pr}" y1="${y(v)}" y2="${y(v)}" class="pgrid"/><text x="${pl - 4}" y="${y(v) + 3}" class="paxis" text-anchor="end">${v}</text>`).join("")}
      <path d="${path("station_aqi")}" fill="none" stroke="#2F78C4" stroke-width="2"/><g fill="#2F78C4">${dots("station_aqi")}</g>
      <path d="${path("model_aqi")}" fill="none" stroke="#E3A21A" stroke-width="2" stroke-dasharray="5 3"/><g fill="#E3A21A">${dots("model_aqi")}</g>
      <text x="${pl}" y="${H - 6}" class="paxis">${esc(d.first)}</text><text x="${W - pr}" y="${H - 6}" class="paxis" text-anchor="end">${esc(d.last)}</text>
    </svg>
    <div class="muted"><span style="color:#2F78C4">━</span> measured at station · <span style="color:#E3A21A">╍</span> forecast model (PM2.5 AQI, US EPA scale). Hover a dot for details.</div>
    <div style="margin-top:6px;">${enough
      ? `On average the forecast reads <b>${Math.abs(d.bias)} AQI points ${dir}</b> the stations, and puts the air in the same category <b>${d.same_category_pct}%</b> of the time.`
      : `Only ${d.n} sample${d.n > 1 ? "s" : ""} so far — at least 12 are needed before drawing conclusions.`}</div>
    <div class="muted">Stations: ${d.stations.map(esc).join(", ")}</div>
    <div style="margin-top:8px;">${btn}</div>
    <div class="muted" style="margin-top:4px;">${esc(d.note)}</div>`;
}
async function takeSample(b) {
  b.disabled = true; b.textContent = "Sampling…";
  try {
    const r = await req(`/api/validation/sample?lat=${loc.lat}&lon=${loc.lon}`, { method: "POST" });
    toast(r.ok ? (r.duplicate ? `Already have this hour's reading from ${r.station}` : `Saved: ${r.station} — station ${r.station_aqi}, forecast ${r.model_aqi}`) : `Not saved: ${r.why}`);
  } catch (e) { toast(e.message); }
  loadAccuracy();
}

// ── Saved trips: a route analysis kept on this device, clearly marked as not live ──
const TRIP_KEY = "iip_saved_trips";
let savedView = null;
function savedTrips() { try { return JSON.parse(localStorage.getItem(TRIP_KEY) || "[]"); } catch { return []; } }
function saveTrip() {
  if (!routeData || savedView) return;
  const list = savedTrips();
  list.unshift({ id: Date.now(), saved: new Date().toISOString(), dest, from: { ...loc }, data: routeData });
  for (let n = Math.min(list.length, 5); n > 0; n--) {
    try { localStorage.setItem(TRIP_KEY, JSON.stringify(list.slice(0, n))); updateSavedBtn(); return toast("💾 Saved — open it from 'Saved trips' even without internet"); }
    catch { /* storage full: keep fewer */ }
  }
  toast("Couldn't save — browser storage is full");
}
const fmtSaved = iso => new Date(iso).toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
function openSavedTrips() {
  const list = savedTrips();
  openSheet("💾 Saved trips", list.length ? `<p class="muted">Saved route analyses on this device. They show the forecast <b>as it was when saved</b> — useful offline, but not live.</p>` +
    list.map(t => `<div class="trip-row"><div><b>${esc(t.dest ? t.dest.name : "Trip")}</b>
        <div class="muted">${esc(t.data.mode_label)} · saved ${esc(fmtSaved(t.saved))} · leaving ${esc(t.data.depart_local)}</div></div>
        <button class="btn" onclick="loadSavedTrip(${t.id})">Open</button><button class="btn ghost" onclick="deleteSavedTrip(${t.id})">🗑</button></div>`).join("")
    : `<p>No saved trips yet. Plan a route, then press <b>💾 Save for offline</b> in the analysis.</p>`);
}
function deleteSavedTrip(id) {
  try { localStorage.setItem(TRIP_KEY, JSON.stringify(savedTrips().filter(t => t.id !== id))); } catch {}
  updateSavedBtn(); openSavedTrips();
}
function loadSavedTrip(id) {
  const t = savedTrips().find(x => x.id === id);
  if (!t) return;
  $("sheet").hidden = true;
  clearTimeout(planTimer); stopPlay();
  savedView = t;
  dest = t.dest; routeData = t.data; annotate(routeData);
  travelMode = routeData.mode; setChips("mode", travelMode);
  if (typeof clearTransit === "function") clearTransit();
  showSide("road");
  selRoute = routeData.recommendation ? routeData.recommendation.route : 0; cursorIdx = 0;
  go("map"); initMap();                    // the map tab sees the saved route, so it starts no live load
  if (lmap && dest) {
    if (destMarker) destMarker.setLatLng([dest.lat, dest.lon]); else destMarker = L.marker([dest.lat, dest.lon], { icon: labelPin("B", "#C94B2F"), zIndexOffset: 1000 }).addTo(lmap);
    if (youMarker) youMarker.setLatLng([t.from.lat, t.from.lon]);
  }
  setLayer("area", false);
  $("dest-label").textContent = "To: " + (dest ? dest.name : "");
  drawRoutes(true);
  showSavedBanner();
}
function showSavedBanner() {
  const b = $("saved-banner");
  if (!b) return;
  b.hidden = !savedView;
  if (savedView) b.innerHTML = `📼 <b>Saved trip — not live.</b> Forecast as it was on ${esc(fmtSaved(savedView.saved))}. Conditions may have changed.
    <button class="btn ghost" onclick="backToLive()">↻ Get live data</button>`;
}
function backToLive() {
  savedView = null; showSavedBanner();
  if (dest) planRoute();
}
function updateSavedBtn() {
  const b = $("saved-btn"); if (b) b.textContent = `💾 Saved trips (${savedTrips().length})`;
}
updateSavedBtn();
// Any new live route ends the saved view.
const _planRoute = planRoute;
planRoute = function (isRetry) { if (!isRetry && savedView) { savedView = null; showSavedBanner(); } return _planRoute(isRetry); };

// Profile tab also shows the phone link and the accuracy check.
const _prof = refreshers.profile;
refreshers.profile = () => { _prof(); loadPhone(); loadAccuracy(); };

// Links into the app: #map, #profile … open that tab; #map?to=lat,lon&name=…&mode=car plans that trip.
(function openFromLink() {
  const h = location.hash ? location.hash.slice(1) : "";
  if (!h) return;
  const [page, query] = h.split("?");
  if (!["dashboard", "predict", "map", "profile", "ai"].includes(page)) return;
  go(page);
  if (page !== "map" || !query) return;
  const p = new URLSearchParams(query), to = (p.get("to") || "").split(",").map(Number);
  if (to.length !== 2 || to.some(v => !isFinite(v) || Math.abs(v) > 180)) return;
  const m = p.get("mode");
  if (["foot", "bike", "car", "train", "flight"].includes(m)) { travelMode = m; setChips("mode", m); }
  setDest({ lat: to[0], lon: to[1], name: (p.get("name") || "Destination").slice(0, 60) });
})();

autoLocate();
