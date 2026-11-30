"""
AI assistant answers from Claude, grounded in the app's live data.

The rule-based assistant (assistant.py) only understands a few topics. When an Anthropic API key is set
(ANTHROPIC_API_KEY, or backend/anthropic_key.txt), questions go to Claude together with the live
conditions for the user's place, the 24-hour forecast, their sensitivity profile and the route they are
looking at, so answers about "here and now" use real numbers. Without a key, or if the API fails, the
app falls back to the rule-based assistant and says so.
"""
from __future__ import annotations

import os

MODEL = "claude-opus-5-5"
KEY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "anthropic_key.txt")
MAX_HISTORY = 12            # earlier turns sent back for context (user + assistant messages)

SYSTEM = """You are the assistant inside Invisible Impact Predictor, a web app that rates journeys Safe / Caution / Avoid \
from live weather and air-quality data (Open-Meteo forecast, CAMS air quality, official monitoring stations), and also \
shows train and flight options, rain radar and NASA satellite fires.

How to answer:
- Answer any question the user asks, correctly and directly, including general questions that have nothing to do \
with the app. Say plainly when you are not sure.
- For anything about current or forecast conditions where the user is, use only the numbers in the LIVE DATA block. \
Never invent a live value, a station reading or a forecast. If the data needed isn't there (another city, a time \
beyond the forecast), say so and suggest where in the app to look (search that place, or use the Route page).
- Use the official limits the app uses: India NAQI bands (CPCB), PM2.5 limit 60 µg/m³ (24 h, NAAQS), NOAA heat index \
(32 °C extreme caution, 41 °C danger), WHO UV index (8+ very high), Beaufort wind.
- Give health advice at a general-information level. For symptoms that sound serious, advise seeing a doctor.
- Keep answers short and practical: a direct answer first, then at most a few short points. Plain text, no tables, \
no markdown headings. Reply in the user's language (English, Tamil, Hindi or Tanglish) when they write in it.
- Use the earlier messages in the conversation to answer follow-up questions naturally.

About the app (for questions on how to use it or how it works):
- Dashboard: live weather, air quality, impact score and alerts. Forecast: the next 12 hours and the best time to go out.
- Route: choose Walk, Cycle, Vehicle, Train or Flight and search a destination. Road routes come from OSRM; each \
route is split into up to 60 sections, each rated with the forecast for the hour you reach it. Tabs: Analysis \
(verdict, reasons, best time to leave, NASA fire check), Compare (routes side by side), Journey (play the trip, voice \
guide), More (trip receipt, places). Layers button: heatmap, weather points, OpenStreetMap places, monitoring \
stations, live rain radar (RainViewer) and NASA FIRMS satellite fires.
- Train: real timetables from Transitous (open GTFS data, incl. Indian Railways; scheduled times, no live delays) and \
nearby stations from OpenStreetMap. Flight: nearest airports (OurAirports), real flights only with an AviationStack key.
- Best time to leave: every departure in the next 12 hours is re-rated with the same official limits; waiting is \
suggested only when clearly safer or cleaner.
- The app never shows made-up values: missing data is "not assessed". Places, reports and fires never change ratings.
- Profile: sensitivity settings, body log of trips, accuracy check (forecast vs measured stations), phone QR code.
- Built with FastAPI (Python) and Leaflet; deployed on Render; source on GitHub."""


def api_key() -> str:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip().strip('"').strip("'")
    if key:
        return key
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except OSError:
        pass
    return ""


def available() -> bool:
    if not api_key():
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def _fmt(v, unit=""):
    return "unknown" if v is None else f"{v}{unit}"


def live_block(snap: dict, impact: dict, fc: dict, profile: dict, route: dict | None) -> str:
    """The live context Claude may use, as plain text. Only real values; missing ones say 'unknown'."""
    c, loc = snap["current"], snap["location"]
    lines = [
        f"Place: {loc.get('name')} ({loc.get('lat')}, {loc.get('lon')}). Local time of this reading: {c.get('time') or 'unknown'}.",
        f"Data status: {'last known data, the live source is unreachable' if snap.get('stale') else 'live'}.",
        f"Now: {_fmt(c.get('condition'))}, temperature {_fmt(c.get('temperature'), ' °C')}, feels like "
        f"{_fmt(c.get('apparent_temperature'), ' °C')}, heat index {_fmt(c.get('heat_index'), ' °C')}, humidity "
        f"{_fmt(c.get('humidity'), ' %')}, rain chance {_fmt(c.get('rain_prob'), ' %')}, wind {_fmt(c.get('wind_speed'), ' km/h')}, "
        f"UV index {_fmt(c.get('uv_index'))}.",
        f"Air: PM2.5 {_fmt(c.get('pm25'), ' µg/m³')}, PM10 {_fmt(c.get('pm10'), ' µg/m³')}, India NAQI {_fmt(c.get('aqi'))} "
        f"({_fmt(c.get('aqi_category'))}).",
        f"App impact score now: {impact.get('total_score')} / 100 ({impact.get('risk_level')}), main factor "
        f"{impact.get('main_driver')}.",
    ]
    hours = (fc or {}).get("hours") or []
    if hours:
        lines.append("Next hours (label: score, UV, heat index °C, NAQI): " + "; ".join(
            f"{h['label']}: {h['score']}, UV {h.get('uv_index')}, HI {h.get('heat_index')}, AQI {h.get('aqi')}"
            for h in hours[:24:2]))
    if fc and fc.get("best_hour"):
        b = fc["best_hour"]
        lines.append(f"Best hour to be outside (5 AM–9 PM): {b['label']} (score {b['score']}).")
    sens = (profile or {}).get("sensitivity") or {}
    if sens:
        lines.append("User sensitivity (1 = normal): " + ", ".join(f"{k} {v}" for k, v in sens.items()))
    if route:
        lines.append("Route the user is looking at: " + "; ".join(f"{k}: {v}" for k, v in route.items() if v not in (None, "")))
    return "LIVE DATA (from the app, use these values only)\n" + "\n".join(lines)


def ask(message: str, history: list, snap: dict, impact: dict, fc: dict, profile: dict,
        route: dict | None = None) -> str:
    """Claude's answer. Raises on API errors (the caller falls back to the rule-based assistant)."""
    import anthropic

    client = anthropic.Anthropic(api_key=api_key(), timeout=60.0, max_retries=2)
    msgs = []
    for h in (history or [])[-MAX_HISTORY:]:
        role, text = h.get("role"), str(h.get("text") or "")[:2000]
        if role in ("user", "assistant") and text and (not msgs or msgs[-1]["role"] != role):
            msgs.append({"role": role, "content": text})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    if msgs and msgs[-1]["role"] == "user":
        msgs.pop()                                        # the new message replaces an unanswered one
    msgs.append({"role": "user", "content": message})
    resp = client.beta.messages.create(
        model=MODEL,
        max_tokens=4000,
        system=[{"type": "text", "text": SYSTEM},
                {"type": "text", "text": live_block(snap, impact, fc, profile, route)}],
        messages=msgs,
        output_config={"effort": "low"},                  # chat: quick answers
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",                              # on a policy decline, another model answers
    )
    if resp.stop_reason == "refusal":
        return "I can't help with that one. Ask me something else, about your trip, the weather, air quality or anything general."
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    if not text:
        raise RuntimeError("empty answer")
    if resp.stop_reason == "max_tokens":
        text += " …"
    return text
