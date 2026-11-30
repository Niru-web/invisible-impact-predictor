// ── 🧾 TRIP EXPOSURE (calculated from the live forecast) ─
// Only values that follow from live data and published constants. Nothing is estimated
// where no data exists (e.g. inside a vehicle, where it depends on windows and AC).
function receiptHtml(r, i) {
  const rc = r.receipt, w = r.weather, skin = profile && profile.skin_type ? profile.skin_type : 4;
  const others = routeData.routes.length > 1;
  const avgPm = rc.pm25_ug != null && r.duration_min ? (rc.pm25_ug / ({ foot: 1.6, bike: 2.9 }[routeData.mode] * r.duration_min / 60)).toFixed(1) : null;
  const body = rc.outdoors ? `
      <div class="rc-l"><span>🫁 PM2.5 breathed in</span><b>${rc.pm25_ug} µg</b></div>
      <div class="rc-calc">= ${avgPm} µg/m³ average × ${{ foot: "1.6", bike: "2.9" }[routeData.mode]} m³/h breathing × ${fmtDur(r.duration_min)}</div>
      <div class="rc-l"><span>☀️ Sun dose</span><b>${rc.uv_sed} SED · ${rc.uv_pct}% of your burn dose</b></div>
      <div class="rc-calc">burn dose for skin type ${skin} (Profile) · 1 UV-index hour = 0.9 SED</div>
      <div class="rc-l"><span>🥵 Time in heat stress</span><b>${rc.heat_min} min</b></div>
      <div class="rc-calc">minutes where the heat index is 32 °C or more (NOAA "extreme caution")</div>`
    : `<div class="rc-l"><span>🚗 In a vehicle</span><b>outdoor values shown</b></div>
      <div class="rc-calc">What reaches you inside depends on windows, AC and filters, so it isn't calculated.</div>`;
  return `
    <div class="receipt">
      <div class="rc-h">🧾 TRIP EXPOSURE · ROUTE ${i + 1}</div>
      <div class="rc-sub">Calculated from the live forecast for the hour you pass each stretch · ${esc(routeData.mode_label)}, ${fmtDur(r.duration_min)}</div>
      ${body}
      <div class="rc-l"><span>🌡️ Temperature on the way</span><b>${rangeTxt(w.temp, "°C")} (feels ${rangeTxt(w.feels, "°")})</b></div>
      <div class="rc-l"><span>☔ Highest rain chance</span><b>${w.rain_prob_max ?? "—"}%</b></div>
      <div class="rc-l"><span>🌫️ Air quality (NAQI)</span><b>${rangeTxt(w.aqi, "")}</b></div>
      ${rc.relief_spots ? `<div class="rc-l"><span>🌳 Relief spots on the way</span><b>${rc.relief_spots}</b></div>` : ""}
      ${rc.reported ? `<div class="rc-l"><span>📢 Live community reports</span><b>${rc.reported}</b></div>` : ""}
      ${others && rc.outdoors ? receiptCompare(r) : ""}
      <div class="rc-f">Sources: Open-Meteo forecast · CAMS air quality · breathing rates: US EPA Exposure Factors Handbook (2011)</div>
      <div class="rc-btns">
        <button class="btn" data-take>✅ I'm taking this route</button>
        <button class="btn ghost" data-share>📤 Share</button>
      </div>
    </div>`;
}
function receiptCompare(r) {
  const rc = r.receipt;
  const cleanest = routeData.routes.reduce((a, b) => b.receipt.pm25_ug < a.receipt.pm25_ug ? b : a);
  const diff = Math.round((rc.pm25_ug - cleanest.receipt.pm25_ug) * 10) / 10;
  if (diff >= 0.5) return `<div class="rc-t" style="color:#B5462F;"><span>⚠ Route ${cleanest.id + 1} breathes less</span><b>−${diff} µg</b></div>`;
  return rc.avoided_ug >= 0.5 ? `<div class="rc-t"><span>✓ Less than the other route${routeData.routes.length > 2 ? "s" : ""}</span><b>−${rc.avoided_ug} µg</b></div>`
    : `<div class="rc-t"><span>✓ All routes are about the same for your lungs</span><b></b></div>`;
}
function receiptText(r) {
  const rc = r.receipt, w = r.weather;
  return `🧾 Trip to ${dest ? dest.name : "destination"}\n` +
    `${routeData.mode_label} · ${r.distance_km} km · ${fmtDur(r.duration_min)} · leaving ${routeData.depart_local}\n` +
    `🌡️ ${rangeTxt(w.temp, "°C")} (feels ${rangeTxt(w.feels, "°")}) · ☔ up to ${w.rain_prob_max ?? 0}% · AQI ${rangeTxt(w.aqi, "")}\n` +
    (rc.outdoors ? `🫁 PM2.5 breathed: ${rc.pm25_ug} µg\n☀️ Sun dose: ${rc.uv_pct}% of my burn dose\n🥵 Heat stress: ${rc.heat_min} min\n` : "") +
    `— Invisible Impact Predictor (live Open-Meteo & CAMS data)`;
}
async function shareReceipt(r) {
  const txt = receiptText(r);
  try {
    if (navigator.share) { await navigator.share({ title: "My trip exposure", text: txt }); return; }
    await navigator.clipboard.writeText(txt);
    toast("Copied — paste it anywhere");
  } catch { /* user cancelled share */ }
}
async function takeTrip(r) {
  const rc = r.receipt;
  try {
    await SEND("POST", "/api/trips", { user_id: USER, dest: (dest && dest.name || "").slice(0, 120), mode: travelMode,
      distance_km: r.distance_km, duration_min: r.duration_min, avg_score: r.avg_score,
      pm25_ug: rc.pm25_ug, avoided_ug: rc.avoided_ug ?? null, uv_pct: rc.uv_pct, heat_min: rc.heat_min });
    toast("✅ Saved to your Body Log (Profile tab). Have a safe trip!");
  } catch { toast("Couldn't save the trip"); }
}

// ── ⏰ DEPARTURE TIME MACHINE ───────────────────────────
function renderTimeMachine(d) {
  const tm = d.time_machine, box = $("time-machine");
  if (!tm) { box.innerHTML = ""; return; }
  const costs = tm.slots.map(s => s.cost), lo = Math.min(...costs), hi = Math.max(...costs) || 1;
  const flat = hi - lo < 0.5;
  const saveTxt = tm.saving_pct >= 95 ? "almost no" : `${tm.saving_pct}% less`;
  const wx = s => `${s.icon || ""} ${s.temp != null ? Math.round(s.temp) + "°C" : ""}${s.rain_prob ? `, ☔ ${s.rain_prob}%` : ""}`;
  const head = tm.saving_pct >= 5 && tm.best.depart_in > 0
    ? `Leave at <b>${esc(tm.best.label)}</b> and take in <b style="color:#2E9E5B;">${saveTxt}</b> impact compared with leaving now${tm.now.pm25_ug != null && tm.now.pm25_ug - tm.best.pm25_ug >= 1
         ? ` <span class="muted">(PM2.5: ${tm.best.pm25_ug} µg instead of ${tm.now.pm25_ug} µg)</span>` : ""}.
       Worst time: <b style="color:#D64532;">${esc(tm.worst.label)}</b>.
       <div class="muted" style="margin-top:4px;">Now: ${wx(tm.now)} · at ${esc(tm.best.label)}: ${wx(tm.best)}</div>`
    : `<b style="color:#2E9E5B;">Now is as good as any time</b> for heat, sun and air — no departure in the next 12 hours is clearly better.
       ${routeData && routeData.routes[selRoute] && routeData.routes[selRoute].safety && routeData.routes[selRoute].safety.level !== "safe"
         ? `<div class="muted" style="margin-top:4px;">Rain, storms and wind aren't part of this chart — see the Route Safety Analysis below.</div>` : ""}`;
  box.innerHTML = `
    <div class="stitle" style="margin-top:.5rem;">⏰ Departure Time Machine</div>
    <div class="card">
      <div class="tm-head">${head}</div>
      <div class="tm-bars">${tm.slots.map(s => {
        const t = flat ? 0 : (s.cost - lo) / (hi - lo);
        const c = LEVELS[t < 1 / 3 ? "low" : t < 2 / 3 ? "med" : "high"].c;
        return `<div class="tm-bar ${s.depart_in === tm.best.depart_in ? "best" : ""} ${s.depart_in === d.depart_in_min ? "sel" : ""}"
          data-dep="${s.depart_in}" data-lbl="${esc(s.label)}" style="height:${(12 + 88 * (s.cost / hi)).toFixed(0)}%;background:${c};"
          title="Leave ${esc(s.label)} · ${s.icon || ""} ${s.temp ?? ""}°C · rain ${s.rain_prob ?? 0}% · impact ${s.cost}${s.pm25_ug != null ? ` · PM2.5 ${s.pm25_ug} µg` : ""}"></div>`; }).join("")}</div>
      <div class="tm-axis">${tm.slots.filter((_, i) => i % 6 === 0).map(s => `<span>${s.depart_in ? esc(s.label) : "Now"}</span>`).join("")}</div>
      <div class="muted" style="margin-top:6px;">Each bar is the same trip started at a different time, scored for heat, UV and air with the live forecast for that time (healthiest route each time). Tap a bar to plan for that time.</div>
    </div>`;
  box.querySelectorAll("[data-dep]").forEach(b => b.addEventListener("click", () => setDepart(+b.dataset.dep, b.dataset.lbl)));
}
function setDepart(min, label) {
  const sel = $("depart");
  if (![...sel.options].some(o => +o.value === min)) sel.add(new Option(`At ${label}`, min));
  sel.value = String(min);
  planRoute();
}

// ── 📢 COMMUNITY PULSE ─────────────────────────────────
const repPin = (icon, good) => L.divIcon({ className: "", iconSize: [30, 30], iconAnchor: [15, 15],
  html: `<div class="fpin rep ${good ? "good" : "bad"}">${icon}</div>` });
async function loadReports() {
  if (!lmap || !reportLayer) return;
  try {
    const d = await GET(`/api/reports?lat=${loc.lat}&lon=${loc.lon}&radius_deg=1.5`);
    reportLayer.clearLayers();
    const mine = confirmedSet();
    d.reports.forEach(r => {
      L.circle([r.lat, r.lon], { radius: r.radius_m, color: r.good ? "#2E9E5B" : "#D64532", weight: 1,
        fillOpacity: 0.1, interactive: false }).addTo(reportLayer);
      L.marker([r.lat, r.lon], { icon: repPin(r.icon, r.good), zIndexOffset: 900 })
        .bindPopup(`<div class="mpop"><b>${r.icon} ${esc(r.label.replace(" (reported)", ""))}</b>
          <div style="color:${r.good ? "#2E9E5B" : "#D64532"};margin-top:4px;">${r.good ? "✓" : "⚠"} ${esc(r.why)}</div>
          ${r.note ? `<div>“${esc(r.note)}”</div>` : ""}
          <div class="mpop-m">👥 Reported ${esc(r.ago)}${r.confirms ? ` · ${r.confirms} confirmed` : ""}</div>
          ${mine.has(r.id) ? `<div class="mpop-m">✓ You already voted on this</div>`
            : `<div style="display:flex;gap:6px;margin-top:6px;"><button class="btn" style="padding:5px 10px;" data-confirm="${r.id}">👍 Still there</button>
               <button class="btn ghost" style="padding:5px 10px;" data-gone="${r.id}">👎 It's gone</button></div>`}</div>`)
        .addTo(reportLayer);
    });
    const n = d.reports.length;
    $("pulse-count").textContent = n ? `👥 ${n} live report${n > 1 ? "s" : ""} nearby` : "No reports nearby yet. Be the first!";
  } catch { $("pulse-count").textContent = ""; }
}
function confirmedSet() { try { return new Set(JSON.parse(localStorage.getItem("iip_confirmed") || "[]")); } catch { return new Set(); } }
document.addEventListener("click", async ev => {
  const g = ev.target.closest("[data-gone]");
  if (!g) return;
  const id = +g.dataset.gone;
  try {
    const r = await SEND("POST", `/api/reports/${id}/gone`, {});
    const s = confirmedSet(); s.add(id); localStorage.setItem("iip_confirmed", JSON.stringify([...s]));
    toast(r.hidden ? "Removed from the map. Thanks!" : "Thanks! It disappears when more people say it's gone.");
    lmap.closePopup(); loadReports(); loadLiveNear();
    if (dest && r.hidden) planRoute();
  } catch { toast("Couldn't send"); }
});
document.addEventListener("click", async ev => {
  const b = ev.target.closest("[data-confirm]");
  if (!b) return;
  const id = +b.dataset.confirm;
  try {
    await SEND("POST", `/api/reports/${id}/confirm`, {});
    const s = confirmedSet(); s.add(id); localStorage.setItem("iip_confirmed", JSON.stringify([...s]));
    toast("👍 Thanks! It stays on the map for longer.");
    lmap.closePopup(); loadReports();
    if (dest) planRoute();
  } catch { toast("Couldn't confirm"); }
});
async function toggleReport() {
  if (repKind || !$("rep-kinds").hidden) return cancelReport();
  if (!repKinds.length) {
    try { repKinds = (await GET("/api/report-kinds")).kinds; } catch { return toast("Reports unavailable — backend offline"); }
  }
  const box = $("rep-kinds");
  box.innerHTML = `<div class="muted" style="width:100%;">What did you notice?</div>` + repKinds.map(k =>
    `<div class="chip ${k.good ? "" : "bad"}" data-rk="${k.kind}">${k.icon} ${esc(k.label)}</div>`).join("");
  box.querySelectorAll("[data-rk]").forEach(c => c.addEventListener("click", () => chooseReport(c.dataset.rk)));
  box.hidden = false;
  $("rep-btn").textContent = "✕ Cancel report";
}
function chooseReport(kind) {
  repKind = kind;
  const k = repKinds.find(x => x.kind === kind);
  $("rep-kinds").hidden = true;
  const life = k.ttl_h >= 48 ? `${Math.round(k.ttl_h / 24)} days` : `${k.ttl_h} hours`;
  $("rep-banner").innerHTML = `<span>👆 Tap the exact spot on the map for <b>${k.icon} ${esc(k.label)}</b>. It stays for ${life} unless people confirm it.</span>
    <button class="btn" id="rep-gps">📍 I'm standing here</button>`;
  $("rep-banner").hidden = false;
  $("rep-gps").onclick = () => {
    if (!navigator.geolocation) return toast("GPS not available");
    navigator.geolocation.getCurrentPosition(p => placeReport(p.coords.latitude, p.coords.longitude),
      () => toast("Couldn't get your location — tap the map instead"), { enableHighAccuracy: true, timeout: 10000 });
  };
  $("lmap").classList.add("picking");
  $("lmap").scrollIntoView({ behavior: "smooth", block: "center" });
}
function cancelReport() {
  repKind = null;
  $("rep-kinds").hidden = true; $("rep-banner").hidden = true;
  $("rep-btn").textContent = "📢 Report a hazard / relief spot";
  $("lmap").classList.remove("picking");
}
async function placeReport(lat, lon) {
  const kind = repKind;
  cancelReport();
  try {
    const res = await apiFetch(API + "/api/reports", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_id: USER, kind, lat, lon }) });
    const r = await res.json();
    if (!res.ok) return toast(r.detail || "Couldn't send the report");
    toast(`${r.icon} Reported. Thanks! Route scores nearby now include it.`);
    await loadReports(); loadLiveNear();
    if (dest) planRoute();
  } catch { toast("Couldn't send the report"); }
}

// ── 🔊 VOICE GUIDE + 🧭 LIVE GUIDANCE ───────────────────
const LANG_NAME = { en: "English", ta: "தமிழ் (Tamil)", hi: "हिन्दी (Hindi)" };
// Every message is also shown as a caption, so it can be read even where the browser has no voice for it.
function say(t) {
  if (!voiceOn) return;
  const v = window.speechSynthesis ? pickVoice() : null;
  const cap = $("vcap");
  cap.hidden = false;
  cap.innerHTML = `🔊 ${esc(t)}` + (v ? "" : `<small>🔇 This browser has no ${esc(LANG_NAME[voiceLang])} voice, so this is shown as text only.
    ${voiceLang === "ta" ? "Open the app in <b>Microsoft Edge</b> to hear Tamil." : ""}</small>`);
  if (!v) return;                       // never read Tamil/Hindi text with an English voice: it sounds like noise
  const u = new SpeechSynthesisUtterance(t);
  u.voice = v; u.lang = v.lang; u.rate = voiceLang === "en" ? 1.02 : 0.95;
  speechSynthesis.speak(u);
}
function pickVoice(lang = voiceLang) {
  const vs = speechSynthesis.getVoices();
  const ok = v => v.lang.toLowerCase().replace("_", "-").startsWith(lang);
  // prefer Indian voices, then natural/online ones
  return vs.find(v => ok(v) && /-in$/i.test(v.lang) && /natural|online|google/i.test(v.name))
      || vs.find(v => ok(v) && /-in$/i.test(v.lang)) || vs.find(ok) || null;
}
function markVoiceOptions() {
  if (!window.speechSynthesis || !speechSynthesis.getVoices().length) return;
  [...$("voice-lang").options].forEach(o => {
    const has = !!pickVoice(o.value);
    o.textContent = `${has ? "🗣️" : "🔇"} ${LANG_NAME[o.value].split(" ")[0]}${has ? "" : " (text only here)"}`;
  });
}
if (window.speechSynthesis) { speechSynthesis.onvoiceschanged = markVoiceOptions; setTimeout(markVoiceOptions, 500); }
function setVoiceLang(l) {
  voiceLang = l;
  try { localStorage.setItem("iip_vlang", l); } catch {}
  if (window.speechSynthesis && speechSynthesis.getVoices().length && !pickVoice())
    toast(`No ${LANG_NAME[l]} voice in this browser, so messages will be shown as text.${l === "ta" ? " Use Microsoft Edge to hear Tamil." : ""}`);
  if (voiceOn) { speechSynthesis.cancel(); say(VT().on); }
}
// Voice phrases in English, Tamil and Hindi
const VOICE = {
  en: { on: "Voice guide on. I will warn you before high impact stretches.",
        in: d => `In ${d}`, now: "Now", here: "Here", m: n => `${n} metres`, km: n => `${n} kilometres`,
        high: (lead, len, tip) => `${lead}: high impact for ${len}. ${tip}`,
        place: (lead, what, why) => `${lead}: ${what}. ${why}.`, reported: ", reported by people nearby",
        saved: ml => `Trip saved. Drink about ${ml} millilitres of water on the way.`,
        tips: { air: "Cover your nose and mouth.", heat: "Slow down and drink some water.",
          uv: "Stay in the shade or cover your skin.", noise: "It will be loud. Earphones off, stay alert.",
          crowd: "Expect crowds. Keep your belongings close." } },
  ta: { on: "குரல் வழிகாட்டி இயக்கப்பட்டது. அதிக பாதிப்பு உள்ள பகுதிகளுக்கு முன்பே எச்சரிப்பேன்.",
        in: d => `${d} தூரத்தில்`, now: "இப்போது", here: "இங்கே", m: n => `${n} மீட்டர்`, km: n => `${n} கிலோமீட்டர்`,
        high: (lead, len, tip) => `${lead}: அடுத்த ${len} அதிக பாதிப்பு உள்ள பகுதி. ${tip}`,
        place: (lead, what, why) => `${lead}: ${what}. ${why}.`, reported: ", அருகிலுள்ள மக்கள் தெரிவித்தது",
        saved: ml => `பயணம் சேமிக்கப்பட்டது. வழியில் சுமார் ${ml} மில்லி தண்ணீர் குடியுங்கள்.`,
        tips: { air: "மூக்கையும் வாயையும் மூடிக்கொள்ளுங்கள்.", heat: "மெதுவாகச் சென்று தண்ணீர் குடியுங்கள்.",
          uv: "நிழலில் செல்லுங்கள் அல்லது தோலை மூடிக்கொள்ளுங்கள்.", noise: "அதிக சத்தம் இருக்கும். கவனமாக இருங்கள்.",
          crowd: "கூட்டம் அதிகம். உங்கள் பொருட்களைக் கவனியுங்கள்." },
        kinds: { signal: ["போக்குவரத்து சிக்னல்", "வாகனப் புகை மற்றும் சத்தம் அதிகம்"],
          major_road: ["பிரதான சாலை", "அதிக போக்குவரத்து, புகை மற்றும் சத்தம்"],
          market: ["சந்தை", "கூட்டம் அதிகம், காற்றோட்டம் குறைவு"], bus: ["பேருந்து நிலையம்", "கூட்டம் மற்றும் டீசல் புகை"],
          station: ["ரயில் நிலையம்", "நிலையத்தைச் சுற்றி கூட்டம்"], industrial: ["தொழிற்சாலைப் பகுதி", "காற்று மாசு அதிகமாக இருக்கலாம்"],
          park: ["பூங்கா, மரங்கள்", "நிழலும் குளிர்ந்த காற்றும் உள்ளது, ஓய்வெடுக்க நல்ல இடம்"],
          water: ["ஏரி, நீர்நிலை", "காற்று சற்று குளிர்ச்சியாக இருக்கும்"],
          r_burning: ["குப்பை எரிப்பு", "நச்சுப் புகை, மூக்கை மூடுங்கள்"], r_dust: ["கட்டுமானத் தூசி", "தூசி மற்றும் இயந்திரச் சத்தம்"],
          r_smell: ["கழிவுநீர் துர்நாற்றம்", "திறந்த சாக்கடை அல்லது குப்பை"], r_flood: ["தண்ணீர் தேக்கம்", "மெதுவான பாதை, கொசு அபாயம்"],
          r_shade: ["நல்ல நிழல்", "இங்கே நல்ல நிழல் உள்ளது"], r_water: ["குடிநீர்", "இங்கே தண்ணீர் நிரப்பிக்கொள்ளலாம்"] } },
  hi: { on: "वॉइस गाइड चालू है। ज़्यादा असर वाले हिस्सों से पहले मैं आपको चेतावनी दूँगा।",
        in: d => `${d} आगे`, now: "अभी", here: "यहाँ", m: n => `${n} मीटर`, km: n => `${n} किलोमीटर`,
        high: (lead, len, tip) => `${lead}: अगले ${len} तक ज़्यादा असर। ${tip}`,
        place: (lead, what, why) => `${lead}: ${what}। ${why}।`, reported: ", आसपास के लोगों ने बताया",
        saved: ml => `यात्रा सेव हो गई। रास्ते में लगभग ${ml} मिलीलीटर पानी पिएँ।`,
        tips: { air: "नाक और मुँह ढक लें।", heat: "धीरे चलें और पानी पिएँ।", uv: "छाँव में रहें या त्वचा ढक लें।",
          noise: "बहुत शोर होगा। सतर्क रहें।", crowd: "भीड़ होगी। अपना सामान संभाल कर रखें।" },
        kinds: { signal: ["ट्रैफ़िक सिग्नल", "गाड़ियों का धुआँ और शोर"], major_road: ["मुख्य सड़क", "भारी ट्रैफ़िक, धुआँ और शोर"],
          market: ["बाज़ार", "भीड़ और कम हवा"], bus: ["बस अड्डा", "भीड़ और डीज़ल का धुआँ"],
          station: ["रेलवे स्टेशन", "स्टेशन के आसपास भीड़"], industrial: ["औद्योगिक क्षेत्र", "हवा का प्रदूषण ज़्यादा हो सकता है"],
          park: ["पार्क, पेड़", "छाँव और ठंडी हवा, आराम के लिए अच्छी जगह"], water: ["झील, पानी", "हवा थोड़ी ठंडी रहती है"],
          r_burning: ["कचरा जलाना", "ज़हरीला धुआँ, नाक ढकें"], r_dust: ["निर्माण की धूल", "धूल और मशीनों का शोर"],
          r_smell: ["सीवेज की बदबू", "खुला नाला या कचरा"], r_flood: ["जलभराव", "धीमा रास्ता, मच्छरों का खतरा"],
          r_shade: ["अच्छी छाँव", "यहाँ अच्छी छाँव है"], r_water: ["पीने का पानी", "यहाँ पानी भर सकते हैं"] } },
};
const VT = () => VOICE[voiceLang] || VOICE.en;
function toggleVoice() {
  if (!window.speechSynthesis) return toast("Voice isn't supported in this browser");
  voiceOn = !voiceOn;
  $("voice-btn").textContent = voiceOn ? "🔊 Voice guide on" : "🔇 Voice guide off";
  $("voice-btn").classList.toggle("on", voiceOn);
  if (voiceOn) { spoken.clear(); say(VT().on); }
  else { speechSynthesis.cancel(); $("vcap").hidden = true; }
}
function fmtDist(km) { const m = Math.round(km * 1000 / 50) * 50; return m < 1000 ? VT().m(m) : VT().km(km.toFixed(1)); }
function voiceTick(r, i) {
  if (!voiceOn) return;
  const here = r.segments[i].km, ahead = here + (travelMode === "car" ? 1.0 : travelMode === "bike" ? 0.5 : 0.3);
  (r._stretches || []).forEach((st, k) => {
    if (st.lvl !== "high" || spoken.has("s" + k) || st.from < here - 0.01 || st.from > ahead) return;
    spoken.add("s" + k);
    const lead = st.from - here > 0.04 ? VT().in(fmtDist(st.from - here)) : VT().now;
    say(VT().high(lead, fmtDist(st.to - st.from), VT().tips[r.segments[st.i0].main_driver] || ""));
  });
  r.along.forEach((a, k) => {
    if (a.kind === "major_road" || spoken.has("a" + k) || a.km < here - 0.01 || a.km > ahead) return;
    spoken.add("a" + k);
    const lead = a.km - here > 0.04 ? VT().in(fmtDist(a.km - here)) : VT().here;
    const tr = (VT().kinds || {})[a.kind];
    const what = (tr ? tr[0] : a.label.replace(" (reported)", "")) + (a.kind.startsWith("r_") ? VT().reported : a.name ? `, ${a.name}` : "");
    say(VT().place(lead, what, tr ? tr[1] : a.why));
  });
}
function distM(a, b) {
  const R = 6371000, p1 = a[0] * Math.PI / 180, p2 = b[0] * Math.PI / 180;
  const dp = p2 - p1, dl = (b[1] - a[1]) * Math.PI / 180;
  const h = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}
function toggleLive() {
  if (liveWatch != null) return stopLive();
  if (!routeData) return toast("Plan a route first");
  if (!navigator.geolocation) return toast("GPS isn't available on this device");
  if (!window.isSecureContext) return toast("Live guidance needs the https link.");
  stopPlay(); spoken.clear();
  if (!voiceOn) toggleVoice();
  $("live-btn").textContent = "⏹ Stop live guidance";
  $("live-btn").classList.add("on");
  $("live-note").textContent = "Finding you on the route… keep this page open while you travel.";
  liveWatch = navigator.geolocation.watchPosition(pos => {
    const p = [pos.coords.latitude, pos.coords.longitude], r = routeData.routes[selRoute];
    let best = 0, bd = Infinity;
    r.segments.forEach((s, j) => s.coords.forEach(c => { const dd = distM(p, c); if (dd < bd) { bd = dd; best = j; } }));
    if (lmap) {
      if (liveMarker) liveMarker.setLatLng(p);
      else liveMarker = L.circleMarker(p, { radius: 8, color: "#fff", weight: 3, fillColor: "#2E6DA4", fillOpacity: 1 }).addTo(lmap);
    }
    if (bd > 150) { $("live-note").textContent = `You're about ${Math.round(bd)} m away from the route.`; return; }
    $("live-note").textContent = `📍 Live: ${r.segments[best].km} km along the route.`;
    setCursor(best, true);
  }, e => {                       // keep trying on a weak signal; stop only when location is blocked
    if (e.code === 1) { toast(locError(e)); stopLive(); }
    else $("live-note").textContent = "Waiting for a GPS signal… go near a window or outside.";
  }, { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 });
}
function stopLive() {
  if (liveWatch != null) navigator.geolocation.clearWatch(liveWatch);
  liveWatch = null;
  $("live-btn").textContent = "🧭 Start live guidance";
  $("live-btn").classList.remove("on");
  $("live-note").textContent = "";
  if (liveMarker) { liveMarker.remove(); liveMarker = null; }
}

// ── 👪 FAMILY MODE ─────────────────────────────────────
const FAMILY = [["child", "🧒", "Child"], ["elder", "👵", "Elderly"], ["asthma", "😮‍💨", "Asthma"], ["pregnant", "🤰", "Pregnant"]];
function renderFamilyChips() {
  const row = $("fam-row");
  row.querySelectorAll(".chip").forEach(c => c.remove());
  FAMILY.forEach(([id, icon, label]) => {
    const c = document.createElement("div");
    c.className = "chip mchip" + (family.includes(id) ? " on" : "");
    c.textContent = `${icon} ${label}`;
    c.onclick = () => {
      family = family.includes(id) ? family.filter(x => x !== id) : [...family, id];
      try { localStorage.setItem("iip_family", JSON.stringify(family)); } catch {}
      renderFamilyChips();
      if (dest) planRoute();
    };
    row.appendChild(c);
  });
}
function renderGroupNote(d) {
  const n = $("group-note"), g = d.group;
  if (!g) { n.hidden = true; return; }
  n.innerHTML = `👪 Scored for your group (${g.members.map(m => m.icon + " " + esc(m.label)).join(", ")}) — using whoever is most at risk.
    Biggest change: <b>${g.lead.icon} ${esc(g.lead.label)}</b> for ${esc(FACTORS[g.lead.factor].n.toLowerCase())}, because the ${esc(g.lead.label.toLowerCase())} ${esc(g.lead.why)}.`;
  n.hidden = false;
}

// ── 📄 PLACES REPORT (tiny printable page) ─────────────
function openPlacesReport(r) {
  const sc = levelScale();
  const bad = r.along.filter(a => !a.good), good = r.along.filter(a => a.good);
  const reported = r.along.filter(a => a.kind.startsWith("r_")).length;
  const row = a => `<div class="rpt-row">
      <span class="k">${a.km} km<small>${esc(a.time)}</small></span>
      <span>${a.icon}</span>
      <span class="t"><b>${esc(a.label.replace(" (reported)", " 📢"))}</b>${a.name ? ` — ${esc(a.name)}` : ""}
        <br><small>${esc(a.why)}${a.length_km ? ` · ${a.length_km} km stretch` : ""}</small></span>
      <span class="s" style="color:${LEVELS[levelOf(a.score_here, sc)].c};">${a.score_here}</span></div>`;
  const w = r.worst;
  const now = new Date().toLocaleString([], { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
  $("rpt").innerHTML = `
    <div class="rpt" role="dialog" aria-label="Places along this route report">
      <div class="rpt-top">
        <div><div class="rpt-title">📄 Places Along the Route</div>
          <div class="rpt-meta">Invisible Impact Predictor · ${esc(now)}</div></div>
        <div class="rpt-score" style="color:${rColor(r.risk)};">${r.avg_score}<small>avg score · ${esc(r.risk)}</small></div>
      </div>
      <div class="rpt-trip"><b>From:</b> ${esc(loc.name)}<br><b>To:</b> ${esc(dest ? dest.name : "—")}<br>
        ${esc(routeData.mode_label)} · Route ${selRoute + 1} · ${r.distance_km} km · ${fmtDur(r.duration_min)} · leaving ${esc(routeData.depart_local)}</div>
      <div class="lvlstrip">${(r._stretches || []).map(st => `<i style="width:${((st.to - st.from) / (r.distance_km || 1) * 100).toFixed(2)}%;background:${LEVELS[st.lvl].c};"></i>`).join("")}</div>
      <div class="rpt-sum">
        <div><b style="color:#D64532;">${bad.length}</b><span>⚠ places to watch</span></div>
        <div><b style="color:#2E9E5B;">${good.length}</b><span>✓ relief spots</span></div>
        <div><b>${r.peak_score}</b><span>peak score</span></div>
      </div>
      ${bad.length ? `<div class="rpt-h" style="color:#D64532;">⚠ Watch out (${bad.length})</div>${bad.map(row).join("")}` : ""}
      ${good.length ? `<div class="rpt-h" style="color:#2E9E5B;">✓ Relief spots (${good.length})</div>${good.map(row).join("")}` : ""}
      ${!r.along.length ? `<div class="muted" style="margin:10px 0;">No notable places found along this route.</div>` : ""}
      ${w ? `<div class="rpt-tip">🎯 <b>Most affected point:</b> ${w.km} km along, around ${esc(w.time)} (score ${w.score}).
        Main factor: ${esc(FACTORS[w.main_driver].n)}.${good.length ? ` Rest at ${esc(good[0].label.toLowerCase().replace(" (reported)", ""))} (${good[0].km} km) if you need a break.` : ""}</div>` : ""}
      <div class="rpt-foot">Score 0–100 at each place, at the time you'd pass it. ${reported ? `📢 = reported by people nearby (${reported}). ` : ""}Effects of places are estimates.</div>
      <div class="rpt-btns">
        <button class="btn" onclick="window.print()">🖨 Print / PDF</button>
        <button class="btn ghost" onclick="copyPlacesReport()">📋 Copy</button>
        <button class="btn ghost" onclick="closePlacesReport()">✕ Close</button>
      </div>
    </div>`;
  $("rpt").onclick = ev => { if (ev.target.id === "rpt") closePlacesReport(); };   // click outside closes
  $("rpt").hidden = false;
}
function closePlacesReport() { $("rpt").hidden = true; }
document.addEventListener("keydown", ev => { if (ev.key === "Escape" && $("rpt") && !$("rpt").hidden) closePlacesReport(); });
async function copyPlacesReport() {
  const r = routeData.routes[selRoute];
  const line = a => `• ${a.km} km (${a.time}) ${a.icon} ${a.label.replace(" (reported)", " [reported]")}${a.name ? " — " + a.name : ""} · score ${a.score_here}`;
  const txt = `📄 Places along the route\n${loc.name} → ${dest ? dest.name : ""}\n` +
    `${routeData.mode_label} · ${r.distance_km} km · ${fmtDur(r.duration_min)} · avg score ${r.avg_score}\n\n` +
    `⚠ Watch out:\n${r.along.filter(a => !a.good).map(line).join("\n") || "• none"}\n\n` +
    `✓ Relief spots:\n${r.along.filter(a => a.good).map(line).join("\n") || "• none"}\n— Invisible Impact Predictor`;
  try { await navigator.clipboard.writeText(txt); toast("Report copied"); } catch { toast("Couldn't copy"); }
}

function fmtDur(m) { return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; }

// ── 🌙 DARK MODE ───────────────────────────────────────
function isDark() { return document.documentElement.classList.contains("dark"); }
function toggleTheme() {
  const dark = !isDark();
  document.documentElement.classList.toggle("dark", dark);
  try { localStorage.setItem("iip_theme", dark ? "dark" : "light"); } catch {}
  $("theme-btn").innerHTML = `<svg class="ic"><use href="#i-${dark ? "sun" : "moon"}"/></svg>`;
  if (lmap && baseLayers) {                       // swap Clean ↔ Night map if one of them is showing
    const from = baseLayers[dark ? "Clean" : "Night"], to = baseLayers[dark ? "Night" : "Clean"];
    if (lmap.hasLayer(from)) { lmap.removeLayer(from); to.addTo(lmap); }
  }
}
