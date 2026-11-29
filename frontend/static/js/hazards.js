// ── 🌧️ RAIN RADAR & 🔥 FIRES ─────────────────────────────
// Radar: real radar images from RainViewer (past ~2 hours, animated).
// Fires: hot spots seen by NASA satellites in the last 24 hours (FIRMS). Both are context:
// they never change the measured numbers or the Safe / Caution / Avoid rating.

// ── RAIN RADAR ──
let radarLayers = [], radarIdx = 0, radarTimer = null, radarFrames = [];
async function toggleRadar(on) {
  clearInterval(radarTimer);
  radarLayers.forEach(l => lmap.removeLayer(l)); radarLayers = [];
  const lbl = $("radar-time"); if (lbl) lbl.remove();
  if (!on) { layerStatus("radar", ""); return; }
  layerStatus("radar", "loading…");
  try {
    const d = await GET("/api/radar");
    if (!layerOn.radar) return;
    radarFrames = d.frames.slice(-8);
    if (!radarFrames.length) { layerStatus("radar", "no radar images right now"); return; }
    radarLayers = radarFrames.map(f => L.tileLayer(`${d.host}${f.path}/256/{z}/{x}/{y}/2/1_1.png`,
      { opacity: 0, maxNativeZoom: 7, maxZoom: 19, zIndex: 300, attribution: "Radar &copy; RainViewer" }).addTo(lmap));
    const tag = document.createElement("div");
    tag.id = "radar-time"; tag.className = "radar-time";
    document.querySelector(".map-wrap").appendChild(tag);
    radarIdx = radarFrames.length - 1; radarShow();
    radarTimer = setInterval(() => { radarIdx = (radarIdx + 1) % radarFrames.length; radarShow(); }, 700);
    layerStatus("radar", `last ${Math.round((radarFrames.at(-1).time - radarFrames[0].time) / 60)} min · blank = no rain seen, or no radar covers the area`);
  } catch { layerStatus("radar", "couldn't load right now"); }
}
function radarShow() {
  radarLayers.forEach((l, i) => l.setOpacity(i === radarIdx ? 0.72 : 0));
  const tag = $("radar-time"), last = radarIdx === radarFrames.length - 1;
  if (tag) tag.innerHTML = `🌧️ Radar ${new Date(radarFrames[radarIdx].time * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}${last ? " <b>latest</b>" : ""}`;
}

// ── FIRES ──
let fireLayer = null, fireCache = { key: "", data: null };
function routeBox() {
  const r = routeData && !isTransit() && routeData.routes[selRoute];
  if (!r) return null;
  return L.latLngBounds(routeData.routes.flatMap(x => x.segments.flatMap(s => s.coords))).pad(0.15);
}
async function fetchFires(b) {
  const key = [b.getSouth(), b.getWest(), b.getNorth(), b.getEast()].map(v => v.toFixed(2)).join(",");
  if (fireCache.key === key && fireCache.data) return fireCache.data;
  const d = await GET(`/api/fires?s=${b.getSouth()}&w=${b.getWest()}&n=${b.getNorth()}&e=${b.getEast()}`);
  fireCache = { key, data: d };
  return d;
}
const ago = h => h < 1 ? "under 1 hour ago" : `${Math.round(h)} h ago`;
async function loadFires() {
  if (!lmap) return;
  fireLayer = fireLayer || L.layerGroup().addTo(lmap);
  fireLayer.clearLayers();
  if (!layerOn.fires) { layerStatus("fires", ""); return; }
  layerStatus("fires", "loading…");
  try {
    const d = await fetchFires(routeBox() || lmap.getBounds().pad(0.3));
    if (!layerOn.fires) return;
    const near = fireNear(routeData && !isTransit() ? routeData.routes[selRoute] : null, d.fires);
    d.fires.forEach(f => {
      const n = near.byFire.get(f);
      L.circleMarker([f.lat, f.lon], { radius: Math.max(5, Math.min(11, 4 + Math.sqrt(f.frp))), color: "#fff", weight: 1.5,
        fillColor: n && n.upwind ? "#B3261E" : "#F2600C", fillOpacity: 0.9 })
        .bindPopup(`<div class="mpop"><b>🔥 Active fire seen by satellite</b>
          <div>${ago(f.hours_ago)} · ${esc(f.sat)} · confidence ${esc(f.confidence)}</div>
          <div>Fire power ${f.frp} MW</div>
          ${n ? `<div style="margin-top:4px;">${n.dist} km from your route at km ${n.km}${n.upwind ? ` · <b style="color:#B3261E;">upwind</b>: wind from ${n.windFrom} carries smoke toward the road` : ""}</div>` : ""}
          <div class="mpop-m">NASA FIRMS (VIIRS 375 m). Context only: smoke isn't measured, so it doesn't change the rating.</div></div>`)
        .addTo(fireLayer);
    });
    layerStatus("fires", d.count ? `${d.count} in the last 24 h${d.count > d.fires.length ? ` (${d.fires.length} strongest shown)` : ""}` : "none seen here in 24 h");
  } catch (e) { layerStatus("fires", "NASA data unreachable, try later"); }
}
// Fires within 10 km of the route; "upwind" when the forecast wind at that stretch blows from the fire's direction.
const DIRS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
function bearing(a, b) {
  const r = Math.PI / 180, y = Math.sin((b[1] - a[1]) * r) * Math.cos(b[0] * r);
  const x = Math.cos(a[0] * r) * Math.sin(b[0] * r) - Math.sin(a[0] * r) * Math.cos(b[0] * r) * Math.cos((b[1] - a[1]) * r);
  return (Math.atan2(y, x) / r + 360) % 360;
}
function fireNear(route, fires) {
  const byFire = new Map(), list = [];
  if (!route) return { byFire, list };
  fires.forEach(f => {
    let best = null;
    route.segments.forEach(sg => sg.coords.forEach(p => {
      const dm = distM(p, [f.lat, f.lon]);
      if (dm <= 10000 && (!best || dm < best.dm)) best = { dm, sg, p };
    }));
    if (!best) return;
    const sg = best.sg, wd = sg.wind_direction, ws = sg.wind_speed;
    let upwind = false;
    if (wd != null && ws != null && ws >= 5) {
      const diff = Math.abs(((bearing(best.p, [f.lat, f.lon]) - wd + 540) % 360) - 180);
      upwind = diff <= 45;
    }
    const n = { fire: f, dist: Math.round(best.dm / 100) / 10, km: sg.km, upwind, windFrom: wd != null ? `${DIRS[Math.round(wd / 45) % 8]} (${ws} km/h)` : "—" };
    byFire.set(f, n); list.push(n);
  });
  list.sort((a, b) => (b.upwind - a.upwind) || a.dist - b.dist);
  return { byFire, list };
}
async function routeFires(route) {
  const box = $("fire-box");
  if (!box) return;
  box.innerHTML = `<span class="muted">🔥 Checking NASA satellite fire data along this route…</span>`;
  try {
    const d = await fetchFires(routeBox());
    if (!routeData || routeData.routes[selRoute] !== route || !$("fire-box")) return;
    const { list } = fireNear(route, d.fires), up = list.filter(x => x.upwind);
    if (!list.length) {
      box.innerHTML = `✅ <b>No active fires</b> seen within 10 km of this route in the last 24 hours <span class="muted">(NASA satellite)</span>.`;
      return;
    }
    box.className = "fire-box " + (up.length ? "f-up" : "f-near");
    box.innerHTML = `🔥 <b>${list.length} active fire${list.length > 1 ? "s" : ""}</b> within 10 km of this route in the last 24 hours
      ${up.length ? `<div>⚠️ <b>${up.length} upwind</b> of the road (nearest at km ${up[0].km}, ${up[0].dist} km away, wind from ${esc(up[0].windFrom)}), so smoke may drift over it. Keep windows closed there.</div>`
        : `<div>None is upwind of the road right now, so smoke is likely to blow away from it.</div>`}
      <div class="muted">NASA FIRMS satellite hot spots. Smoke isn't measured, so this doesn't change the rating.
        <button class="link-btn" onclick="setLayer('fires', true)">Show fires on map</button></div>`;
  } catch {
    box.innerHTML = `<span class="muted">🔥 NASA fire data couldn't be reached right now, so fires aren't checked.</span>`;
  }
}
