// ── AI CHAT ────────────────────────────────────────────
function addMsg(txt, isUser) {
  const box = $("chatbox");
  const d = document.createElement("div");
  d.className = "msg " + (isUser ? "mu" : "ma");
  if (!isUser) {
    const a = document.createElement("div"); a.className = "ava"; a.textContent = "II"; d.appendChild(a);
  }
  const b = document.createElement("div");
  b.className = isUser ? "ub" : "ab";
  b.textContent = txt;            // textContent = no HTML injection
  d.appendChild(b);
  box.appendChild(d);
  box.scrollTop = box.scrollHeight;
  return d;
}
const chatHistory = [];         // this session's conversation, sent back so follow-up questions make sense
// What the user is looking at on the Route page, so "is my route safe?" has an answer.
function routeContext() {
  if (!dest) return null;
  const ctx = { destination: dest.name, travel_mode: travelMode };
  if (typeof isTransit === "function" && isTransit()) return ctx;
  const r = routeData && routeData.routes && routeData.routes[selRoute];
  if (!r || !r.safety) return ctx;
  const sf = r.safety;
  return { ...ctx, route: `Route ${selRoute + 1} of ${routeData.routes.length}`, leaving: routeData.depart_local,
    distance: `${r.distance_km} km, ${r.duration_min} min`, verdict: sf.headline,
    km: `safe ${sf.km.safe}, caution ${sf.km.caution}, avoid ${sf.km.avoid}`,
    reasons: sf.reasons.map(x => x.text).slice(0, 5).join(" | "),
    recommendation: routeData.recommendation ? routeData.recommendation.text : "",
    best_time: routeData.best_time ? routeData.best_time.text : "" };
}
async function send() {
  const inp = $("ci");
  const msg = inp.value.trim();
  if (!msg) return;
  inp.value = "";
  addMsg(msg, true);
  const think = addMsg("…", false);
  think.querySelector(".ab").innerHTML = `<div class="think"><div class="da"></div><div class="da"></div><div class="da"></div></div>`;
  try {
    const d = await SEND("POST", "/api/ai-chat", { message: msg, user_id: USER, lat: loc.lat, lon: loc.lon, location: loc.name,
      history: chatHistory.slice(-12), route: routeContext() });
    think.remove();
    const el = addMsg(d.response, false);
    const tag = document.createElement("div");
    tag.className = "msrc";
    tag.textContent = d.source === "claude" ? "AI answer (Claude) using live data" : d.ai === "off"
      ? "Basic answer from live data. Add an Anthropic API key to answer any question." : "Basic answer from live data";
    el.querySelector(".ab").appendChild(tag);
    chatHistory.push({ role: "user", text: msg }, { role: "assistant", text: d.response });
  } catch {
    think.remove();
    addMsg("I can't reach the backend right now, so I don't have live data. Start the server and try again.", false);
  }
}
function askChip(q) {
  go("ai");
  setTimeout(() => { $("ci").value = q; send(); }, 120);
}

// ── INIT ───────────────────────────────────────────────
$("loc-name").textContent = loc.name;
$("theme-btn").innerHTML = `<svg class="ic"><use href="#i-${isDark() ? "sun" : "moon"}"/></svg>`;
$("voice-lang").value = voiceLang;
renderFamilyChips();
preloadArea();
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
addMsg("Hi! I'm your Invisible Impact assistant. Ask me anything: your route, the weather, air quality, the best time to go out, or any general question. I use the live data for your location and the route you're looking at.", false);
loadDash();
setInterval(() => { if (!document.hidden) loadDash(); }, 5 * 60 * 1000);
