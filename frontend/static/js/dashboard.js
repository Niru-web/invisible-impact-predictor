// ── DASHBOARD ──────────────────────────────────────────
function dirName(deg) { return deg == null ? "" : ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][Math.round(deg / 45) % 8]; }
function dayName(iso, i) {
  if (i === 0) return "Today";
  if (i === 1) return "Tomorrow";
  return new Date(iso + "T12:00").toLocaleDateString([], { weekday: "short" });
}
function renderWeather(e, wx) {
  const today = wx.daily[0] || {};
  $("wx-ic").textContent = e.icon || "🌡️";
  $("wx-temp").textContent = e.temperature != null ? `${Math.round(e.temperature)}°` : "--°";
  $("wx-cond").innerHTML = `${esc(e.condition || "")}<br><span>Feels like ${e.apparent_temperature != null ? Math.round(e.apparent_temperature) + "°" : "—"}</span>`;
  $("wx-hl").innerHTML = `
    <div>H ${today.temp_max != null ? Math.round(today.temp_max) + "°" : "—"} · L ${today.temp_min != null ? Math.round(today.temp_min) + "°" : "—"}</div>
    <div>💧 ${e.humidity ?? "—"}% · 💨 ${e.wind_speed ?? "—"} km/h ${dirName(e.wind_direction)}</div>
    <div>☔ ${e.rain_prob ?? 0}% now${today.rain_mm ? ` · ${today.rain_mm} mm today` : ""}</div>
    <div>🌅 ${esc(today.sunrise || "—")} · 🌇 ${esc(today.sunset || "—")}</div>`;
  $("wx-hours").innerHTML = wx.hourly.slice(0, 12).map(h => `
    <div class="wx-h"><span>${esc(h.label)}</span><b>${h.icon || ""}</b><span>${h.temperature != null ? Math.round(h.temperature) + "°" : "—"}</span>
      <small>${h.rain_prob ? "☔" + h.rain_prob + "%" : "&nbsp;"}</small></div>`).join("");
  $("wx-days").innerHTML = wx.daily.slice(0, 3).map((d, i) => `
    <div class="wx-d"><span>${dayName(d.date, i)}</span><b>${d.icon}</b><span>${esc(d.condition)}</span>
      <span>${d.rain_prob_max ? "☔ " + d.rain_prob_max + "%" : ""}</span>
      <span class="wx-range">${Math.round(d.temp_min)}° / <b>${Math.round(d.temp_max)}°</b></span></div>`).join("");
  const when = e.observed_at ? e.observed_at.slice(11, 16) : "";
  $("wx-src").textContent = `${e.stale ? "⚠ Live source unreachable — last real data. " : ""}Updated ${when} · ${e.location} · Open-Meteo forecast, CAMS air quality`;
}
async function loadDash(manual) {
  try {
    const d = await GET("/api/impact-score" + qs());
    loadLiveNear();
    const { environment: e, impact: imp, alerts } = d;
    setStatus(e.stale ? "stale" : "live");
    renderWeather(e, d.weather);
    score = imp.total_score;
    $("g-num").textContent = imp.total_score;
    $("g-txt").textContent = imp.risk_level + " — " + statusMsg(imp.risk_level);
    $("g-dot").style.background = imp.color;
    $("g-bar").style.width = imp.total_score + "%";
    let drv = "From live UV, heat and air · biggest factor: " + FACTORS[imp.main_driver].n;
    if (imp.personal_adjustment) drv += ` · check-in ${imp.personal_adjustment > 0 ? "+" : ""}${imp.personal_adjustment}`;
    $("g-driver").textContent = drv;

    const uvB  = e.uv_index >= 8 ? "bd" : e.uv_index >= 6 ? "bw" : "bs";
    const aqiB = e.aqi > 200 ? "bd" : e.aqi > 100 ? "bw" : "bs";
    const peakUv = Math.max(...d.weather.hourly.slice(0, 14).map(h => h.uv_index || 0));
    $("env-metrics").innerHTML = `
      <div class="mc" data-icon="🌫️"><div class="mc-lbl">Air Quality (NAQI)</div>
        <div class="mc-val" style="color:var(--sage);">${esc(e.aqi ?? "—")}</div>
        <div class="mc-sub">PM2.5 ${esc(e.pm25 ?? "—")} · PM10 ${esc(e.pm10 ?? "—")} µg/m³</div>
        <span class="badge ${aqiB}">${esc(e.aqi_category || "No data")}</span></div>
      <div class="mc" data-icon="☀️"><div class="mc-lbl">UV Index</div>
        <div class="mc-val" style="color:var(--amber);">${esc(e.uv_index)}</div>
        <div class="mc-sub">${uvLbl(e.uv_index)} · peak today ${peakUv}</div>
        <span class="badge ${uvB}">${e.uv_index >= 3 ? "Use sunscreen" : "No protection needed"}</span></div>
      <div class="mc" data-icon="🌡️"><div class="mc-lbl">Heat Index</div>
        <div class="mc-val" style="color:var(--coral);">${esc(e.heat_index)}°C</div>
        <div class="mc-sub">Air ${esc(e.temperature)}°C · RH ${esc(e.humidity)}%</div>
        <span class="badge ${e.heat_index >= 41 ? "bd" : e.heat_index >= 32 ? "bw" : "bs"}">${heatLbl(e.heat_index)}</span></div>
      <div class="mc" data-icon="💨"><div class="mc-lbl">Wind</div>
        <div class="mc-val" style="color:var(--sky);">${esc(e.wind_speed)}</div>
        <div class="mc-sub">km/h from the ${dirName(e.wind_direction) || "—"}</div>
        <span class="badge bi">${e.wind_speed >= 50 ? "Gale" : e.wind_speed >= 29 ? "Strong" : e.wind_speed >= 12 ? "Breeze" : "Calm"}</span></div>`;

    $("alerts-box").innerHTML = alerts.map(a => `
      <div class="al ${esc(a.type)}">
        <div class="al-icon">${esc(a.icon)}</div>
        <div><div class="al-title">${esc(a.title)}</div><div class="al-desc">${esc(a.desc)}</div></div>
      </div>`).join("");
    if (manual) toast("Updated");
  } catch (err) {
    const msg = String(err.message || "");
    const noData = /unavailable/i.test(msg);
    setStatus(noData ? "nodata" : "offline");
    $("wx-ic").textContent = noData ? "📡" : "🔌";
    $("wx-temp").textContent = "--°";
    $("wx-cond").textContent = noData ? "Live data unavailable" : "Backend offline";
    $("wx-hours").innerHTML = $("wx-days").innerHTML = $("wx-hl").innerHTML = "";
    $("g-num").textContent = "--";
    $("g-txt").textContent = noData ? "No live data — nothing estimated is shown" : "Backend offline — start the server";
    $("alerts-box").innerHTML = noData
      ? `<div class="al info"><div class="al-icon">📡</div><div><div class="al-title">Live weather data is unavailable</div><div class="al-desc">${esc(msg)}</div></div></div>`
      : `<div class="al info"><div class="al-icon">🔌</div><div><div class="al-title">Can't reach the backend</div><div class="al-desc">Run run.bat (Windows) or run.sh, then refresh.</div></div></div>`;
  }
}

async function saveCheckin() {
  const hr = parseInt($("hr").value, 10);
  try {
    const d = await SEND("POST", "/api/checkin", {
      user_id: USER, fatigue: +$("fat").value, mood: +$("mood").value,
      heart_rate: Number.isFinite(hr) ? hr : null });
    $("checkin-note").textContent = `Saved. Score adjustment: ${d.personal_adjustment > 0 ? "+" : ""}${d.personal_adjustment} for the next 12 hours.`;
    loadDash();
  } catch { toast("Couldn't save check-in (heart rate must be 30–220)"); }
}

// ── FORECAST ───────────────────────────────────────────
async function loadForecast() {
  try {
    const [d, s] = await Promise.all([GET("/api/forecast" + qs()), GET("/api/impact-score" + qs())]);
    const b = d.best_hour;
    $("best-box").innerHTML = b ? `
      <div class="besthr"><div class="besthr-num">${esc(b.label)}</div>
      <div><div class="al-title">Lowest predicted impact (5 AM–9 PM)</div>
      <div class="al-desc">Score ${esc(b.score)} · ${b.icon || ""} ${esc(b.temperature)}°C (feels ${esc(b.apparent_temperature)}°) · UV ${esc(b.uv_index)} · AQI ${esc(b.aqi)}${b.rain_prob ? ` · ☔ ${b.rain_prob}%` : ""}</div></div></div>` : "";
    $("forecast-box").innerHTML = d.hours.map(f => `
      <div class="trow">
        <div class="ttime">${esc(f.label)}</div>
        <div class="twx">${f.icon || ""} ${f.temperature != null ? Math.round(f.temperature) + "°" : ""}${f.rain_prob ? ` <small>☔${f.rain_prob}%</small>` : ""}</div>
        <div class="tbar-wrap"><div class="tbar ${bClass(f.score)}" style="width:${Math.max(3, f.score)}%"></div></div>
        <div class="tpct" style="color:${rColor(f.risk)};">${esc(f.score)}</div>
        <div class="tdriver">${esc(FACTORS[f.main_driver].n.split(" ")[0])}</div>
      </div>`).join("");
    const imp = s.impact;
    $("stress-box").innerHTML = Object.keys(FACTORS).map(k => `
      <div style="margin-bottom:13px;">
        <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:5px;">
          <span>${FACTORS[k].n} <span class="muted">· weight ${Math.round(imp.weights[k] * 100)}%</span></span>
          <span style="font-weight:700;font-family:'Syne',sans-serif;color:${FACTORS[k].c};">${imp.factors[k]}</span>
        </div>
        <div style="background:#F0EFE8;border-radius:3px;height:6px;overflow:hidden;">
          <div style="width:${imp.factors[k]}%;height:100%;border-radius:3px;background:${FACTORS[k].c};transition:width 1.2s;"></div>
        </div>
      </div>`).join("");
  } catch (e) { toast(e.message && e.message.length > 4 ? e.message : "Forecast unavailable — backend offline"); }
}

// ── 📢 LIVE NEAR YOU (dashboard) ───────────────────────
async function loadLiveNear() {
  const box = $("live-near");
  try {
    const d = await GET(`/api/hotspots?lat=${loc.lat}&lon=${loc.lon}`);
    if (!d.hotspots.length) {
      box.innerHTML = `<div class="muted">No live reports within ~30 km right now. Seen smoke, dust or flooding — or found good shade?</div>
        <button class="btn" style="margin-top:8px;" onclick="go('map');setTimeout(toggleReport,300);">📢 Report it</button>`;
      return;
    }
    box.innerHTML = `<div class="muted" style="margin-bottom:4px;">⚠ ${d.hazards} hazard${d.hazards === 1 ? "" : "s"} · ✓ ${d.relief} relief spot${d.relief === 1 ? "" : "s"} reported by people nearby</div>` +
      d.hotspots.slice(0, 5).map(h => `<div class="live-i">
        <span class="live-ic">${h.icon}</span>
        <span class="live-t"><b style="color:${h.good ? "#2E9E5B" : "#D64532"};">${esc(h.label.replace(" (reported)", ""))}</b><br>
          <small>${esc(h.why)} · ${esc(h.ago)}${h.confirms ? ` · 👍 ${h.confirms}` : ""}</small></span>
        <span class="live-km">${h.km} km</span></div>`).join("") +
      `<button class="btn ghost" style="margin-top:8px;" onclick="go('map')">🗺️ See them on the map</button>`;
  } catch { box.innerHTML = `<div class="muted">Live reports unavailable — backend offline.</div>`; }
}
