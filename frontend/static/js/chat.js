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
async function send() {
  const inp = $("ci");
  const msg = inp.value.trim();
  if (!msg) return;
  inp.value = "";
  addMsg(msg, true);
  const think = addMsg("…", false);
  think.querySelector(".ab").innerHTML = `<div class="think"><div class="da"></div><div class="da"></div><div class="da"></div></div>`;
  try {
    const d = await SEND("POST", "/api/ai-chat", { message: msg, user_id: USER, lat: loc.lat, lon: loc.lon, location: loc.name });
    think.remove();
    addMsg(d.response, false);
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
addMsg("Hi! I'm your Invisible Impact assistant. I use live UV, heat and air-quality data for your location, plus your sensitivity profile. Ask me about sun, heat, air, routes or the best time to go out.", false);
loadDash();
setInterval(() => { if (!document.hidden) loadDash(); }, 5 * 60 * 1000);
