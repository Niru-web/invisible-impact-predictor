const API = "";   // Empty = same origin (served by FastAPI). For separate dev: "http://localhost:8000"
let USER = (() => { try { return localStorage.getItem("iip_user") || "default"; } catch { return "default"; } })();
const DEFAULT_LOC = { name: "Salem, Tamil Nadu", lat: 11.6538, lon: 78.1554 };
const FACTORS = {
  uv:    { n: "Sun & UV",       c: "#D4940F" },
  heat:  { n: "Heat & Humidity", c: "#C94B2F" },
  air:   { n: "Air Quality",     c: "#4A8C5C" },
};
let loc = loadLoc(), score = null, profile = null;

// ── UTILS ──────────────────────────────────────────────
const $ = id => document.getElementById(id);
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, ch => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[ch]));
}
function setText(id, v) { $(id).textContent = v; }
function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.classList.add("on");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("on"), 3200);
}
function loadLoc() {
  try { const s = JSON.parse(localStorage.getItem("iip_loc")); if (s && s.lat != null) return s; } catch {}
  return { ...DEFAULT_LOC };
}
function saveLoc() { try { localStorage.setItem("iip_loc", JSON.stringify(loc)); } catch {} preloadArea(); }
// Start downloading street details around you in the background, so the first route is fast.
function preloadArea() { fetch(`${API}/api/preload?lat=${loc.lat}&lon=${loc.lon}`, { method: "POST" }).catch(() => {}); }
function qs(extra = {}) {
  const p = new URLSearchParams({ lat: loc.lat, lon: loc.lon, location: loc.name, user_id: USER, ...extra });
  return "?" + p.toString();
}
// If Open-Meteo rate-limits the shared cloud server, the server answers {fetch: [urls]}: this browser gets
// those Open-Meteo URLs itself (its own limit), hands the raw data to the server, and the request is retried.
const CLIENT_ID = (() => {
  let id = null;
  try { id = localStorage.getItem("iip_client"); } catch {}
  if (!id) { id = Math.random().toString(36).slice(2) + Date.now().toString(36); try { localStorage.setItem("iip_client", id); } catch {} }
  return id;
})();
const relaying = new Map();            // url -> promise, so parallel requests share one download
function relayOne(url) {
  if (!relaying.has(url)) {
    const p = fetch(url).then(r => r.ok ? r.json() : Promise.reject(new Error("Open-Meteo " + r.status)))
      .then(data => fetch(API + "/api/relay", { method: "POST", headers: { "Content-Type": "application/json", "X-IIP-Client": CLIENT_ID },
        body: JSON.stringify([{ url, data }]) }))
      .finally(() => setTimeout(() => relaying.delete(url), 60000));
    relaying.set(url, p);
  }
  return relaying.get(url);
}
async function apiFetch(url, opts = {}) {
  const o = { ...opts, headers: { ...(opts.headers || {}), "X-IIP-Client": CLIENT_ID } };
  for (let round = 0; ; round++) {
    const r = await fetch(url, o);
    if (r.status !== 503 || round >= 6) return r;
    let need = null;
    try { need = (await r.clone().json()).fetch; } catch {}
    if (!need || !need.length) return r;
    try { await Promise.all(need.map(relayOne)); } catch { return r; }
  }
}
async function req(ep, opts) {
  const r = await apiFetch(API + ep, opts);
  if (!r.ok) {
    let msg = String(r.status);
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
}
const GET = ep => req(ep);
const SEND = (method, ep, body) => req(ep, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
function setStatus(state) {
  const p = $("api-pill");
  p.textContent = { live: "Live data", stale: "Last known data", nodata: "No live data", offline: "Offline" }[state];
  p.className = "api-pill " + state;
  p.title = { stale: "The live source is unreachable — showing the last real data (up to 3 hours old)",
    nodata: "Live weather/air data couldn't be fetched. Nothing estimated is shown." }[state] || "";
}
function rColor(risk) { return { Low:"#4A8C5C", Moderate:"#D4940F", High:"#F97316", Critical:"#C94B2F" }[risk] || "#888"; }
function bClass(s) { return s < 30 ? "blow" : s < 55 ? "bmid" : "bhigh"; }
function statusMsg(r) { return { Low:"You are safe", Moderate:"Stay aware", High:"Take precautions", Critical:"Limit time outdoors" }[r] || ""; }
function uvLbl(v)    { return v >= 11 ? "Extreme" : v >= 8 ? "Very high" : v >= 6 ? "High" : v >= 3 ? "Moderate" : "Low"; }
function heatLbl(v)  { return v >= 41 ? "Danger" : v >= 32 ? "Extreme caution" : v >= 27 ? "Caution" : "Comfortable"; }
const refreshers = { predict: () => loadForecast(), map: () => loadMap(), profile: () => loadProfile() };

// ── NAV ────────────────────────────────────────────────
function go(id) {
  document.querySelectorAll(".page").forEach(p => p.classList.toggle("active", p.id === "page-" + id));
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.page === id));
  window.scrollTo({ top: 0, behavior: "smooth" });
  if (refreshers[id]) refreshers[id]();
}
document.querySelectorAll(".tab").forEach(t => t.addEventListener("click", () => go(t.dataset.page)));
function activePage() { return document.querySelector(".page.active").id.replace("page-", ""); }

// ── LOCATION ───────────────────────────────────────────
function applyLoc(newLoc) {
  loc = newLoc; saveLoc();
  $("loc-name").textContent = loc.name;
  $("loc-search").classList.remove("on"); $("loc-results").innerHTML = "";
  loadDash();
  if (lmap) youMarker.setLatLng([loc.lat, loc.lon]);
  if (dest) planRoute();            // start moved → re-plan the journey
  if (refreshers[activePage()]) refreshers[activePage()]();
}
function toggleSearch() { $("loc-search").classList.toggle("on"); $("loc-q").focus(); }
async function searchCity() {
  const q = $("loc-q").value.trim();
  if (q.length < 2) return;
  try {
    const d = await GET("/api/geocode?q=" + encodeURIComponent(q));
    const box = $("loc-results"); box.innerHTML = "";
    if (!d.results.length) { box.innerHTML = "<div>No matches</div>"; return; }
    d.results.forEach(r => {
      const el = document.createElement("div");
      el.textContent = r.name;
      el.onclick = () => { setManualLoc(true); applyLoc(r); };
      box.appendChild(el);
    });
  } catch { toast("Location search unavailable"); }
}
// GPS fix: try precise GPS first, then the faster network position, so slow or indoor phones still get a fix.
const inAppBrowser = /FBAN|FBAV|Instagram|Line\/|; wv\)|Snapchat/i.test(navigator.userAgent);
function getPosition() {
  const once = opts => new Promise((ok, no) => navigator.geolocation.getCurrentPosition(ok, no, opts));
  return once({ enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 })
    .catch(e => e.code === 1 ? Promise.reject(e) : once({ enableHighAccuracy: false, timeout: 20000, maximumAge: 600000 }));
}
function locError(e) {
  if (e && e.code === 1) return inAppBrowser
    ? "This in-app browser blocks location. Open the link in Chrome or Safari."
    : "Location is blocked for this site. Tap the lock icon in the address bar → Permissions → Location → Allow, then try again.";
  if (e && e.code === 3) return "Your location took too long. Turn on GPS / Location in phone settings and try again.";
  return "Your phone couldn't find its position. Turn on GPS / Location (and Wi-Fi helps), then try again.";
}
async function placeHere(p) {
  const here = { name: "My location", lat: +p.coords.latitude.toFixed(4), lon: +p.coords.longitude.toFixed(4) };
  try { const d = await GET(`/api/where?lat=${here.lat}&lon=${here.lon}`); if (d.name) here.name = "📍 " + d.name; } catch {}
  return here;
}
const isHere = name => name === "My location" || (name || "").startsWith("📍 ");
let locating = false;
async function useMyLocation() {
  if (!navigator.geolocation) return toast("Location isn't supported in this browser. Search your city instead.");
  if (!window.isSecureContext) return toast("Location needs a secure (https) link. Search your city instead.");
  if (locating) return;
  locating = true; setManualLoc(false);
  const btn = document.querySelector(".loc-btn"); if (btn) btn.classList.add("busy");
  toast("Finding your location…");
  try {
    const p = await getPosition();
    applyLoc(await placeHere(p));
    toast(`Location found (±${Math.round(p.coords.accuracy)} m)`);
  } catch (e) { toast(locError(e)); }
  finally { locating = false; if (btn) btn.classList.remove("busy"); }
}
// Start from where the person actually is: at once an approximate city from the connection (no permission
// needed), then the precise GPS position. Browsers never share GPS silently: until it's allowed, each visit
// shows the browser's own "Allow location?" prompt; once allowed, later visits update quietly. If they searched
// a city themselves, that choice is kept and GPS isn't used until they tap the locate button.
const lsGet = k => { try { return localStorage.getItem(k); } catch { return null; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch {} };
function setManualLoc(on) { lsSet("iip_loc_manual", on ? "1" : "0"); }
// Approximate city from the internet connection: needs no permission, so every visitor starts near home.
// The browser asks the IP service directly (this server never sees or stores it). Replaced by GPS when allowed.
async function approxPlace() {
  const tries = [
    ["https://ipwho.is/", d => d.success && { city: d.city, region: d.region, lat: d.latitude, lon: d.longitude }],
    ["https://ipapi.co/json/", d => !d.error && { city: d.city, region: d.region, lat: d.latitude, lon: d.longitude }],
  ];
  for (const [url, pick] of tries) {
    try {
      const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 6000);
      const d = pick(await (await fetch(url, { signal: ctl.signal })).json()); clearTimeout(t);
      if (d && isFinite(d.lat) && isFinite(d.lon)) return {
        name: "📍 " + [d.city, d.region].filter(Boolean).join(", ") + " (approx.)",
        lat: +(+d.lat).toFixed(4), lon: +(+d.lon).toFixed(4), approx: true };
    } catch {}
  }
  return null;
}
let gpsFixed = false;
async function autoLocate() {
  if (lsGet("iip_loc_manual") === "1") return;              // they picked a city themselves: keep it
  if (!isHere(loc.name) || loc.approx) {                      // no precise position yet: show the approximate one now
    approxPlace().then(p => { if (p && !gpsFixed && lsGet("iip_loc_manual") !== "1"
      && (loc.name !== p.name || distM([loc.lat, loc.lon], [p.lat, p.lon]) > 1000)) applyLoc(p); });
  }
  if (!navigator.geolocation || !window.isSecureContext) return;
  let state = "prompt";
  try { state = (await navigator.permissions.query({ name: "geolocation" })).state; } catch {}
  if (state === "denied") return;                             // blocked: the approximate location stays
  getPosition().then(async p => {                             // allowed (or the browser asks now)
    gpsFixed = true;
    const moved = distM([loc.lat, loc.lon], [p.coords.latitude, p.coords.longitude]) > 1000;
    if (moved || !isHere(loc.name) || loc.approx) { applyLoc(await placeHere(p)); if (state === "prompt") toast("Using your current location"); }
  }).catch(() => {});
}
