// ── PROFILE ────────────────────────────────────────────
const SENS_LABELS = { heat:"Heat sensitivity", uv:"UV / sun sensitivity", air:"Air pollution sensitivity",
 };
async function loadProfile() {
  try {
    const d = await GET("/api/profile/" + USER);
    profile = d;
    $("p-name").value = d.name || "";
    if (!$("p-skin").options.length) {
      const st = await GET("/api/skin-types");
      st.skin_types.forEach(s => $("p-skin").add(new Option(s.label, s.id)));
    }
    $("p-skin").value = d.skin_type;
    $("rhr").value = d.resting_heart_rate; setText("rhr-v", d.resting_heart_rate);
    $("sens-box").innerHTML = Object.keys(SENS_LABELS).map(k => `
      <div class="slider-row"><label>${SENS_LABELS[k]} <b id="s-${k}-v">${d.sensitivity[k]}</b></label>
        <input type="range" id="s-${k}" min="0" max="100" step="5" value="${d.sensitivity[k]}"
          oninput="setText('s-${k}-v',this.value)" style="accent-color:${FACTORS[k].c};"/></div>`).join("");
    loadBodyLog();
    loadUsers();
    const t = d.today;
    const avg = t.avg_score;
    $("w-score").textContent = avg ?? "--";
    $("ring-arc").style.strokeDashoffset = 364 - ((avg || 0) / 100) * 364;
    $("ring-arc").style.stroke = avg == null ? "#4A8C5C" : rColor(avg < 30 ? "Low" : avg < 55 ? "Moderate" : avg < 70 ? "High" : "Critical");
    const dash = v => v ?? "--";
    $("p-stats").innerHTML = `
      <div class="mc" data-icon="📈"><div class="mc-lbl">Peak Score</div><div class="mc-val">${dash(t.peak_score)}</div><div class="mc-sub">${t.readings} readings today</div></div>
      <div class="mc" data-icon="🌞"><div class="mc-lbl">Peak UV</div><div class="mc-val" style="color:var(--amber);">${dash(t.peak_uv)}</div><div class="mc-sub">${t.peak_uv != null ? uvLbl(t.peak_uv) : "No data yet"}</div></div>
      <div class="mc" data-icon="🌡️"><div class="mc-lbl">Peak Heat Index</div><div class="mc-val" style="color:var(--coral);">${t.peak_heat_index != null ? t.peak_heat_index + "°C" : "--"}</div><div class="mc-sub">${t.peak_heat_index != null ? heatLbl(t.peak_heat_index) : "No data yet"}</div></div>
      <div class="mc" data-icon="🌫️"><div class="mc-lbl">Worst AQI</div><div class="mc-val" style="color:var(--sage);">${dash(t.worst_aqi)}</div><div class="mc-sub">India NAQI</div></div>`;
  } catch { toast("Profile unavailable — backend offline"); }
}
async function saveProfile() {
  const sensitivity = {};
  Object.keys(SENS_LABELS).forEach(k => sensitivity[k] = +$("s-" + k).value);
  try {
    await SEND("PUT", "/api/profile/" + USER, {
      name: $("p-name").value.trim(), resting_heart_rate: +$("rhr").value,
      skin_type: +$("p-skin").value || 4, sensitivity });
    toast("Profile saved — score updated");
    loadDash();
  } catch { toast("Couldn't save profile"); }
}

// ── 👤 PROFILES ────────────────────────────────────────
async function loadUsers() {
  try {
    const d = await GET("/api/users");
    const users = d.users.some(u => u.user_id === "default") ? d.users : [{ user_id: "default", name: "" }, ...d.users];
    if (!users.some(u => u.user_id === USER)) users.push({ user_id: USER, name: "" });
    $("user-sel").innerHTML = users.map(u => `<option value="${esc(u.user_id)}">${esc(u.name || (u.user_id === "default" ? "Me (main profile)" : u.user_id))}</option>`).join("");
    $("user-sel").value = USER;
  } catch {}
}
function switchUser(id) {
  try { localStorage.setItem("iip_user", id); } catch {}
  location.reload();
}
async function addUser() {
  const name = $("new-user").value.trim();
  if (!name) return toast("Type a name first");
  const id = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 20) + "-" + Math.random().toString(36).slice(2, 6);
  try {
    await SEND("PUT", "/api/profile/" + encodeURIComponent(id), { name, resting_heart_rate: 70, skin_type: 4,
      sensitivity: { uv: 50, heat: 50, air: 50 } });
    toast(`Added ${name}`);
    switchUser(id);
  } catch { toast("Couldn't add the profile"); }
}

// ── 📅 BODY LOG ────────────────────────────────────────
async function loadBodyLog() {
  const box = $("body-log");
  try {
    const d = await GET(`/api/trips/${USER}?days=35`);
    const t = d.totals;
    if (!t.trips) {
      box.innerHTML = `<div class="muted">No trips yet. Plan a route on the 🗺️ Map tab and tap <b>✅ I'm taking this route</b>.
        Your exposure calendar and what you avoided will appear here.</div>`;
      return;
    }
    const byDate = Object.fromEntries(d.days.map(x => [x.date, x]));
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const dow = d0 => (d0.getDay() + 6) % 7;                              // Monday = 0
    const start = new Date(today); start.setDate(start.getDate() - 28 - dow(today));   // 5 weeks, from a Monday
    const end = new Date(today); end.setDate(end.getDate() + 6 - dow(today));          // to this Sunday
    const cells = [];
    for (let dt = new Date(start); dt <= end; dt.setDate(dt.getDate() + 1)) {
      const key = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
      const x = byDate[key], future = dt > today, isToday = +dt === +today;
      const col = !x ? "" : (x.pm25_ug || 0) < 20 ? LEVELS.low.c : x.pm25_ug < 60 ? LEVELS.med.c : LEVELS.high.c;
      cells.push(`<i class="${future ? "future" : ""} ${isToday ? "today" : ""}" style="${col ? `background:${col};` : ""}"
        title="${key}${x ? ` · ${x.trips} trip(s) · ${x.pm25_ug} µg PM2.5 · avoided ${x.avoided_ug} µg` : " · no trips"}"></i>`);
    }
    box.innerHTML = `
      <div class="bl-tiles">
        <div class="bl-tile"><b>${t.trips}</b><span>trips · ${t.km} km · ${fmtDur(t.minutes)}</span></div>
        <div class="bl-tile"><b>${t.pm25_ug} µg</b><span>PM2.5 breathed on walks and rides</span></div>
        <div class="bl-tile"><b style="color:#2E9E5B;">${t.avoided_ug} µg</b><span>PM2.5 avoided by picking cleaner routes</span></div>
        <div class="bl-tile"><b>${t.heat_min} min</b><span>in heat stress (heat index 32 °C+)</span></div>
      </div>
      <div class="bl-dow"><span>M</span><span>T</span><span>W</span><span>T</span><span>F</span><span>S</span><span>S</span></div>
      <div class="bl-cal">${cells.join("")}</div>
      <div class="muted" style="margin-bottom:6px;">Daily PM2.5 from trips: <span style="color:${LEVELS.low.c};">■</span> &lt;20 µg
        <span style="color:${LEVELS.med.c};">■</span> 20–60 µg <span style="color:${LEVELS.high.c};">■</span> 60+ µg · grey = no trips</div>
      ${d.recent.map(x => `<div class="bl-trip"><span>${esc(x.ts.slice(5, 16).replace("T", " "))} · ${{ foot: "🚶", bike: "🚲", car: "🚗" }[x.mode] || ""} ${esc(x.dest || "Trip")}</span>
        <span class="muted" style="white-space:nowrap;">${x.pm25_ug != null ? x.pm25_ug + " µg · " : ""}${fmtDur(x.duration_min)}</span></div>`).join("")}`;
  } catch { box.innerHTML = `<div class="muted">Body Log unavailable — backend offline.</div>`; }
}
