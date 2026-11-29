// ── 🚆 TRAIN & ✈️ FLIGHT ────────────────────────────────
// Real data only: train times from open timetables (Transitous), stations from OpenStreetMap,
// airports from OurAirports, flights from AviationStack when a key is set. Nothing is estimated:
// when a source has no data the panel says so.
let transitLayer = null, transitData = null, transitSel = 0, transitTimer = null, transitReq = 0;
const LV = { safe: ["✅", "Safe", "#2E9E5B"], caution: ["⚠️", "Caution", "#E3A21A"], avoid: ["⛔", "Avoid", "#D64532"] };

function clearTransit() {
  clearTimeout(transitTimer);
  transitData = null;
  if (transitLayer) transitLayer.clearLayers();
}
function clearRoadLayers() {
  stopPlay();
  [routeLayer, cursorLayer, wxLayer].forEach(l => l && l.clearLayers());
  $("risk-bar").hidden = true;
}
async function planTransit(retry) {
  if (!dest) return;
  initMap();
  transitLayer = transitLayer || L.layerGroup().addTo(lmap);
  clearTimeout(transitTimer);
  clearRoadLayers();
  if (layerOn.area) setLayer("area", false);       // focus on the journey (the heatmap can be switched back on)
  showSide("transit");
  const box = $("transit-side"), kind = travelMode, my = ++transitReq;
  if (!retry) {
    transitLayer.clearLayers();
    box.innerHTML = `<div class="card"><b>${kind === "train" ? "🚆 Looking up trains and stations…" : "✈️ Looking up airports and flights…"}</b>
      <div class="muted">${kind === "train" ? "Stations come from OpenStreetMap, which can take up to a minute the first time in an area." : ""}</div>
      <div class="skel" style="height:90px;border-radius:12px;margin-top:8px;"></div></div>`;
  }
  const p = new URLSearchParams({ from_lat: loc.lat, from_lon: loc.lon, to_lat: dest.lat, to_lon: dest.lon });
  if (kind === "train") p.set("depart_in", $("depart").value);
  if (kind === "flight" && retry && retry.dep) { p.set("dep", retry.dep); p.set("arr", retry.arr); }
  try {
    const d = await GET(`/api/${kind === "train" ? "train" : "flights"}?` + p);
    if (my !== transitReq || travelMode !== kind) return;          // user moved on
    transitData = { kind, ...d };
    if (kind === "train") { if (!retry) transitSel = 0; renderTrain(); }
    else renderFlight();
    if (kind === "train" && d.stations.status === "loading") transitTimer = setTimeout(() => planTransit(true), 15000);
  } catch (e) {
    if (my !== transitReq) return;
    box.innerHTML = `<div class="card"><b>${kind === "train" ? "🚆" : "✈️"} Not available right now</b>
      <div class="muted">${esc(e.message || "The service couldn't be reached.")} Nothing is guessed.</div>
      <button class="btn ghost" style="margin-top:8px;" onclick="planTransit()">↻ Try again</button></div>`;
  }
}

// conditions where you board / leave, rated with the same official limits as road routes
function condHtml(c, label, when) {
  if (!c) return "";
  if (!c.available) return `<div class="tcond"><span class="tc-l">${label}</span><span class="muted">${esc(c.note || "Not assessed")}</span></div>`;
  const v = c.values, L_ = LV[c.level] || LV.safe;
  const why = c.reasons.length ? c.reasons.map(r => `${LV[r.level][0]} ${esc(r.text.split(" — ")[0])} <b>${esc(r.value)}</b>`).join(" · ") : "";
  return `<div class="tcond"><span class="tc-l">${label}${when ? ` · ${esc(when)}` : ""}</span>
    <span class="tc-v" style="background:${L_[2]};">${L_[0]} ${L_[1]}</span>
    <span>${v.icon || ""} ${v.temperature != null ? Math.round(v.temperature) + "°C" : ""}${v.apparent_temperature != null ? ` (feels ${Math.round(v.apparent_temperature)}°)` : ""}
      · ☔ ${v.rain_prob ?? "—"}% · 📊 AQI ${v.aqi ?? "—"}${v.aqi_category ? " " + esc(v.aqi_category) : ""}</span>
    ${why ? `<div class="tc-why">${why}</div>` : ""}</div>`;
}
const fmtMin = m => m >= 60 ? `${Math.floor(m / 60)} h ${m % 60 ? (m % 60) + " min" : ""}`.trim() : `${m} min`;
const pin = (txt, bg, big) => L.divIcon({ className: "", iconSize: [big ? 34 : 26, big ? 34 : 26], iconAnchor: [big ? 17 : 13, big ? 17 : 13],
  html: `<div class="tpin" style="background:${bg};${big ? "font-size:17px;" : ""}">${txt}</div>` });

// ── TRAIN ──
function renderTrain() {
  const d = transitData, its = d.itineraries, box = $("transit-side");
  const st = d.stations, stList = (arr, end) => !arr.length
    ? `<div class="muted">${st.status === "loading" ? "⏳ Still loading from OpenStreetMap… updates by itself." : st.status === "error" ? "OpenStreetMap is busy, so stations couldn't be loaded. Try again in a minute." : `No railway station within 25 km of ${end}.`}</div>`
    : arr.map((s, i) => `<div class="trow st" data-st="${s.lat},${s.lon}"><span>🚉 <b>${esc(s.name)}</b>${s.code ? ` <span class="code">${esc(s.code)}</span>` : ""}</span><span class="muted">${s.km} km</span></div>`).join("");
  let html = `<div class="card tcard">
    <div class="th"><b>🚆 Train to ${esc(dest.name.split(",")[0])}</b><span class="muted">${d.crow_km} km straight line</span></div>
    <div class="tnote ${d.timetable === "found" ? "" : "warn"}">${esc(d.note)}</div>`;
  const pick = its.length ? bestTrains(its) : null;
  if (pick && pick.text) html += `<div class="tbest">${pick.text}</div>`;
  if (its.length) {
    html += `<div class="tlist">${its.map((it, i) => {
      const trains = it.legs.filter(l => l.mode !== "WALK");
      return `<div class="titin ${i === transitSel ? "on" : ""}" data-it="${i}">
        <div class="ti-top"><b>${esc(it.first_station.at.time)} → ${esc(it.last_station.at.time)}</b>
          <span>${fmtMin(Math.round((Date.parse(it.last_station.at.iso) - Date.parse(it.first_station.at.iso)) / 60000))}</span>
          <span class="muted">${it.transfers ? it.transfers + " change" + (it.transfers > 1 ? "s" : "") : "direct"}</span>
          ${pick.healthy === i ? `<span class="badge2 h">🌿 Healthiest</span>` : ""}${pick.fastest === i ? `<span class="badge2 f">⚡ Fastest</span>` : ""}</div>
        <div class="ti-sub">${trains.map(l => `<span class="tchip">${l.mode === "BUS" || l.mode === "COACH" ? "🚌" : "🚆"} ${esc(l.name || l.kind)}</span>`).join("")}
          <span class="muted">${esc(it.first_station.name || "")} → ${esc(it.last_station.name || "")} · ${esc(it.first_station.at.date)}</span></div>
        ${i === transitSel ? trainDetail(it) : ""}</div>`;
    }).join("")}</div>`;
  } else {
    html += `<div class="th2">Stations near you</div>${stList(st.from, "your start")}
      <div class="th2">Stations near ${esc(dest.name.split(",")[0])}</div>${stList(st.to, "the destination")}`;
    if (d.station_conditions) html += `<div class="th2">Conditions at the nearest stations now</div>
      ${condHtml(d.station_conditions.board, "🚉 " + esc(st.from[0].name))}${condHtml(d.station_conditions.alight, "🚉 " + esc(st.to[0].name))}`;
  }
  if (d.links.length) html += `<div class="tlinks">${d.links.map(l => `<a href="${l.url}" target="_blank" rel="noopener">${esc(l.label)} ↗</a>`).join("")}</div>`;
  if (its.length && st.from.length) html += `<details class="tmore"><summary>Stations near you and the destination</summary>
      <div class="th2">Near you</div>${stList(st.from, "your start")}<div class="th2">Near ${esc(dest.name.split(",")[0])}</div>${stList(st.to, "the destination")}</details>`;
  html += `<div class="tsrc">${esc(d.sources)}</div></div>`;
  box.innerHTML = html;
  box.querySelectorAll("[data-it]").forEach(el => el.addEventListener("click", ev => {
    if (ev.target.closest("a")) return;
    const i = +el.dataset.it; if (i === transitSel) return;
    transitSel = i; renderTrain();
  }));
  box.querySelectorAll("[data-st]").forEach(el => el.addEventListener("click", () => {
    const [la, lo] = el.dataset.st.split(",").map(Number); lmap.setView([la, lo], 14); mapIntoView();
  }));
  drawTrain();
}
function trainDetail(it) {
  const legs = it.legs.map(l => l.mode === "WALK"
    ? `<div class="leg walk">🚶 Walk ${l.minutes} min${l.km ? ` (${l.km} km)` : ""}${l.to.name ? ` to ${esc(l.to.name)}` : ""}</div>`
    : `<div class="leg"><div><b>${l.mode === "BUS" || l.mode === "COACH" ? "🚌" : "🚆"} ${esc(l.name || l.kind)}</b> <span class="muted">${esc(l.kind)}${l.agency ? " · " + esc(l.agency) : ""}${l.headsign ? " · towards " + esc(l.headsign) : ""}</span></div>
        <div>${esc(l.from.at ? l.from.at.time : "")} <b>${esc(l.from.name || "")}</b>${l.from.track ? ` · platform ${esc(l.from.track)}` : ""}</div>
        <div class="muted">${fmtMin(l.minutes)}${l.stops ? ` · ${l.stops} stops` : ""}</div>
        <div>${esc(l.to.at ? l.to.at.time : "")} <b>${esc(l.to.name || "")}</b>${l.to.track ? ` · platform ${esc(l.to.track)}` : ""}</div></div>`).join("");
  return `<div class="tdetail">${legs}
    <div class="th2">Conditions where you board and get off</div>
    ${condHtml(it.conditions.board, "Boarding", it.first_station.at.time)}${condHtml(it.conditions.alight, "Getting off", it.last_station.at.time)}
    <div class="muted" style="font-size:11px;">Scheduled times from open timetable data, without live delays. Check the operator before you travel.</div></div>`;
}
function drawTrain() {
  if (!lmap) return;
  transitLayer.clearLayers();
  const d = transitData, it = d.itineraries[transitSel], pts = [[loc.lat, loc.lon], [dest.lat, dest.lon]];
  if (it) {
    it.legs.forEach(l => {
      if (!l.coords.length) return;
      if (l.mode === "WALK") L.polyline(l.coords, { color: "#6B6B68", weight: 4, dashArray: "4 7" }).addTo(transitLayer);
      else {
        L.polyline(l.coords, { color: "#fff", weight: 10, opacity: 1, interactive: false }).addTo(transitLayer);
        L.polyline(l.coords, { color: "#2E5AAC", weight: 6 }).bindTooltip(`${l.name || l.kind}: ${l.from.name} → ${l.to.name}`, { sticky: true }).addTo(transitLayer);
      }
      pts.push(...l.coords);
    });
    it.legs.filter(l => l.mode !== "WALK").forEach(l => [l.from, l.to].forEach(s =>
      L.marker([s.lat, s.lon], { icon: pin("🚉", "#2E5AAC"), zIndexOffset: 800 })
        .bindPopup(`<div class="mpop"><b>🚉 ${esc(s.name || "")}</b><div>${esc(s.at ? s.at.time + " · " + s.at.date : "")}${s.track ? ` · platform ${esc(s.track)}` : ""}</div></div>`).addTo(transitLayer)));
  } else {
    [...d.stations.from, ...d.stations.to].forEach(s => {
      L.marker([s.lat, s.lon], { icon: pin("🚉", "#2E5AAC"), zIndexOffset: 800 })
        .bindPopup(`<div class="mpop"><b>🚉 ${esc(s.name)}</b>${s.code ? `<div>Station code <b>${esc(s.code)}</b></div>` : ""}<div class="mpop-m">${s.km} km away · OpenStreetMap</div></div>`).addTo(transitLayer);
      pts.push([s.lat, s.lon]);
    });
    L.polyline([[loc.lat, loc.lon], [dest.lat, dest.lon]], { color: "#6B6B68", weight: 2, dashArray: "2 8", interactive: false }).addTo(transitLayer);
  }
  fitTo(pts);
}

// ── FLIGHT ──
function renderFlight() {
  const d = transitData, box = $("transit-side");
  const apChips = (list, sel, side) => list.map(a => `<div class="chip mchip ${sel && a.iata === sel.iata ? "on" : ""}" data-ap="${side}:${a.iata}" title="${esc(a.name)}">${esc(a.iata)} · ${a.km} km</div>`).join("");
  let html = `<div class="card tcard"><div class="th"><b>✈️ Fly to ${esc(dest.name.split(",")[0])}</b>${d.air_km ? `<span class="muted">${d.air_km.toLocaleString()} km by air</span>` : ""}</div>`;
  if (d.dep) html += `<div class="th2">From airport</div><div class="chips">${apChips(d.from_airports, d.dep, "dep")}</div>`;
  if (d.arr) html += `<div class="th2">To airport</div><div class="chips">${apChips(d.to_airports, d.arr, "arr")}</div>`;
  if (d.dep && d.arr && d.dep.iata !== d.arr.iata)
    html += `<div class="aproute"><span><b>${esc(d.dep.iata)}</b><small>${esc(d.dep.name)}</small></span><span>✈️</span><span><b>${esc(d.arr.iata)}</b><small>${esc(d.arr.name)}</small></span></div>`;
  html += `<div class="tnote ${d.flight_status === "on" && d.flights.length ? "" : "warn"}">${esc(d.note)}</div>`;
  if (d.flights.length) html += `<div class="tbl-wrap"><table class="ftab"><tr><th>Flight</th><th>Departs</th><th>Arrives</th><th>Status</th></tr>
    ${d.flights.slice(0, 30).map(f => `<tr><td><b>${esc(f.flight)}</b><small>${esc(f.airline)}</small></td>
      <td>${esc(f.dep_time || "—")}${f.dep_est && f.dep_est !== f.dep_time ? `<small>est. ${esc(f.dep_est)}</small>` : ""}${f.dep_terminal ? `<small>T${esc(f.dep_terminal)}${f.dep_gate ? " · gate " + esc(f.dep_gate) : ""}</small>` : ""}</td>
      <td>${esc(f.arr_time || "—")}${f.arr_est && f.arr_est !== f.arr_time ? `<small>est. ${esc(f.arr_est)}</small>` : ""}</td>
      <td>${esc(f.status)}${f.dep_delay ? `<small>${f.dep_delay} min late</small>` : ""}</td></tr>`).join("")}</table>
    <div class="muted" style="font-size:11px;">Times are each airport's local time.</div></div>`;
  if (d.search_url) html += `<div class="tlinks"><a href="${d.search_url}" target="_blank" rel="noopener">Search flights & fares (Google Flights) ↗</a></div>`;
  if (d.conditions) html += `<div class="th2">Conditions at the airports now</div>
    ${condHtml(d.conditions.dep, "🛫 " + esc(d.dep.iata))}${condHtml(d.conditions.arr, "🛬 " + esc(d.arr.iata))}
    <div class="muted" style="font-size:11px;">Storms, strong wind or heavy rain at an airport can delay flights. Air quality matters while you travel to and from it.</div>`;
  html += `<div class="tsrc">${esc(d.sources)}</div></div>`;
  box.innerHTML = html;
  box.querySelectorAll("[data-ap]").forEach(el => el.addEventListener("click", () => {
    const [side, code] = el.dataset.ap.split(":");
    planTransit({ dep: side === "dep" ? code : d.dep.iata, arr: side === "arr" ? code : d.arr.iata });
  }));
  drawFlight();
}
function drawFlight() {
  if (!lmap) return;
  transitLayer.clearLayers();
  const d = transitData, pts = [[loc.lat, loc.lon], [dest.lat, dest.lon]];
  [...d.from_airports, ...d.to_airports].forEach(a => {
    const main = (d.dep && a.iata === d.dep.iata) || (d.arr && a.iata === d.arr.iata);
    L.marker([a.lat, a.lon], { icon: pin(main ? "✈️" : a.iata, main ? "#1A3A5C" : "#8A98A8", main), zIndexOffset: main ? 900 : 700 })
      .bindPopup(`<div class="mpop"><b>✈️ ${esc(a.name)} (${esc(a.iata)})</b><div>${esc(a.city || "")}, ${esc(a.country)}</div><div class="mpop-m">${a.km} km away · OurAirports</div></div>`)
      .addTo(transitLayer);
    if (main) pts.push([a.lat, a.lon]);
  });
  if (d.arc) {
    // keep the line continuous across the 180° meridian
    const arc = d.arc.map(p => [p[0], p[1]]);
    for (let i = 1; i < arc.length; i++) while (arc[i][1] - arc[i - 1][1] > 180) arc[i][1] -= 360;
    for (let i = 1; i < arc.length; i++) while (arc[i][1] - arc[i - 1][1] < -180) arc[i][1] += 360;
    L.polyline(arc, { color: "#1A3A5C", weight: 3, dashArray: "8 8" })
      .bindTooltip(`${d.dep.iata} → ${d.arr.iata}: ${d.air_km.toLocaleString()} km great-circle (actual flight paths vary)`, { sticky: true }).addTo(transitLayer);
    pts.push(...arc);
  }
  fitTo(pts);
}
function fitTo(pts) {
  const b = L.latLngBounds(pts);
  lmap.fitBounds(b.pad(0.1));
  setTimeout(() => { lmap.invalidateSize(); lmap.fitBounds(b.pad(0.1)); }, 120);
}

// Which train is healthiest? Compare the conditions where you board and get off (the parts of a train
// trip spent outdoors) with the same official limits: worst rating first, then PM2.5. A difference only
// counts if it is meaningful (a different rating, or ≥ 10 µg/m³ PM2.5 over both stops).
const LVN = { safe: 0, caution: 1, avoid: 2 };
function trainScore(it) {
  const c = [it.conditions.board, it.conditions.alight];
  if (c.some(x => !x || !x.available)) return null;
  const pm = c.map(x => x.values.pm25);
  return { lvl: Math.max(...c.map(x => LVN[x.level])), pm: pm.every(v => v != null) ? pm[0] + pm[1] : null, c };
}
function bestTrains(its) {
  const dur = it => Date.parse(it.last_station.at.iso) - Date.parse(it.first_station.at.iso);
  const fastest = its.reduce((b, it, i) => dur(it) < dur(its[b]) ? i : b, 0);
  const sc = its.map(trainScore), ok = sc.map((x, i) => x ? i : -1).filter(i => i >= 0);
  if (ok.length < 2) return { fastest, healthy: null, text: ok.length ? "" : "Conditions at the stations couldn't be checked for these times, so no train is called healthiest." };
  const lvlMin = Math.min(...ok.map(i => sc[i].lvl));
  let cand = ok.filter(i => sc[i].lvl === lvlMin);
  const pms = cand.map(i => sc[i].pm).filter(v => v != null);
  if (pms.length) { const m = Math.min(...pms); cand = cand.filter(i => sc[i].pm != null && sc[i].pm - m < 10); }
  const allSame = cand.length === ok.length;
  if (allSame) return { fastest, healthy: null, text: "🌿 Conditions at the stations are about the same for all these trains, so pick the time that suits you (⚡ = fastest)." };
  const h = cand.includes(fastest) ? fastest : cand.reduce((b, i) => dur(its[i]) < dur(its[b]) ? i : b, cand[0]);
  const x = sc[h], worst = ok.filter(i => i !== h).reduce((b, i) => (sc[i].lvl > sc[b].lvl || (sc[i].lvl === sc[b].lvl && (sc[i].pm ?? 0) > (sc[b].pm ?? 0))) ? i : b, ok.find(i => i !== h));
  const name = it => `${it.first_station.at.time} train`;
  const lvlTxt = n => ["Safe", "Caution", "Avoid"][n];
  const why = x.lvl < sc[worst].lvl ? `${lvlTxt(x.lvl)} at both stations, while the ${name(its[worst])} is rated ${lvlTxt(sc[worst].lvl)}`
    : `cleaner air at the stations (PM2.5 ${Math.round(x.c[0].values.pm25)} and ${Math.round(x.c[1].values.pm25)} µg/m³ vs ${Math.round(sc[worst].c[0].values.pm25)} and ${Math.round(sc[worst].c[1].values.pm25)} for the ${name(its[worst])})`;
  return { fastest, healthy: h, text: `🌿 <b>Healthiest: the ${esc(name(its[h]))}</b>: ${why}.${h === fastest ? " It's also the fastest." : ""}` };
}
