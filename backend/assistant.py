"""Rule-based health assistant. Every answer is built from the live snapshot."""
from __future__ import annotations

import re

FACTOR_NAMES = {"uv": "UV radiation", "heat": "heat", "air": "air pollution"}


def _uv_advice(uv: float) -> str:
    if uv < 3:
        return "UV is low right now — no special protection needed."
    if uv < 6:
        return "UV is moderate. Use SPF 30+ and sunglasses if you'll be out more than 30 minutes."
    if uv < 8:
        return "UV is HIGH. Use SPF 50+, a hat and sunglasses; reapply sunscreen every 2 hours."
    return "UV is VERY HIGH. Avoid direct sun if you can; cover up fully and use SPF 50+."


def _heat_advice(hi: float) -> str:
    if hi < 27:
        return "Heat is not a concern right now."
    if hi < 32:
        return "Warm. Keep water with you and take breaks in shade."
    if hi < 41:
        return ("Heat stress is likely with exertion. Drink water every 20–30 minutes, "
                "wear loose light cotton and rest in shade often.")
    return ("DANGEROUS heat. Avoid outdoor exertion, stay in shade or indoors, "
            "drink water regularly and watch for dizziness or headache.")


def _air_advice(aqi: int, category: str) -> str:
    if aqi <= 50:
        return f"Air quality is {category} (AQI {aqi}). Fine for all outdoor activity."
    if aqi <= 100:
        return (f"Air quality is {category} (AQI {aqi}). Fine for most people; "
                "very sensitive people should limit long exertion near traffic.")
    if aqi <= 200:
        return (f"Air quality is {category} (AQI {aqi}). People with asthma, heart or lung "
                "conditions should reduce outdoor exertion. Consider an N95 mask in traffic.")
    return (f"Air quality is {category} (AQI {aqi}). Everyone should limit outdoor activity "
            "and wear an N95 mask outside. Keep windows closed.")


def _parse_hour(m: str) -> int | None:
    """'3pm', '3 pm', '11:30 am', '15:00' → hour 0–23 (None if no time mentioned)."""
    hit = re.search(r"\b(\d{1,2})(?::\d{2})?\s*(am|pm)\b", m)
    if hit:
        h = int(hit.group(1)) % 12
        return h + 12 if hit.group(2) == "pm" else h if int(hit.group(1)) <= 12 else None
    hit = re.search(r"\b([01]?\d|2[0-3]):[0-5]\d\b", m)
    return int(hit.group(1)) if hit else None


def reply(message: str, snap: dict, impact: dict, fc: dict) -> str:
    m = message.lower()
    c = snap["current"]
    loc = snap["location"]["name"]
    score, risk = impact["total_score"], impact["risk_level"]
    best, worst = fc.get("best_hour"), fc.get("worst_hour")
    note = ("\n\n(The live source is unreachable — this is the last real data, from up to a few hours ago.)"
            if snap.get("stale") else "")

    if any(w in m for w in ["rain", "umbrella", "storm", "weather", "wind", "cloud"]):
        wet = [h for h in fc["hours"][:12] if (h.get("rain_prob") or 0) >= 40]
        if (c.get("weather_code") or 0) >= 51:          # WMO 51+ = drizzle, rain, showers, storms
            text = (f"It's raining in {loc} right now ({c['icon']} {c['condition']}), {c['temperature']}°C, "
                    f"humidity {c['humidity']}%, wind {c['wind_speed']} km/h.")
            dry = next((h for h in fc["hours"][1:12] if (h.get("rain_prob") or 0) < 20), None)
            return text + (f"\n\nIt should be mostly dry from about {dry['label']}." if dry else
                           "\n\nRain may continue for the next several hours.") + note
        text = (f"Now in {loc}: {c['icon']} {c['condition']}, {c['temperature']}°C "
                f"(feels like {c['apparent_temperature']}°C), humidity {c['humidity']}%, "
                f"wind {c['wind_speed']} km/h, rain chance {c.get('rain_prob') or 0}%.")
        text += (f"\n\nRain is likely around {wet[0]['label']} ({wet[0]['rain_prob']}%)." if wet
                 else "\n\nNo rain is likely in the next 12 hours.")
        return text + note

    if any(w in m for w in ["sun", "uv", "sunscreen", "sunburn"]):
        peak = max(fc["hours"], key=lambda h: h["uv_index"]) if fc["hours"] else None
        text = f"UV index in {loc} right now: {c['uv_index']}.\n\n{_uv_advice(c['uv_index'])}"
        if peak and peak["uv_index"] > c["uv_index"]:
            text += f"\n\nUV will peak at about {peak['uv_index']} around {peak['label']}."
        return text + note

    if any(w in m for w in ["heat", "hot", "temperature", "fatigue", "tired", "sweat", "water", "cold"]):
        return (f"Temperature {c['temperature']}°C, humidity {c['humidity']}% → heat index "
                f"(feels like) {c['heat_index']}°C.\n\n{_heat_advice(c['heat_index'])}" + note)

    if any(w in m for w in ["air", "aqi", "pollution", "pm2", "pm10", "mask", "smoke", "breath"]):
        return (f"PM2.5 now: {c['pm25']} µg/m³ (24-h average {c['pm25_24h']}).\n\n"
                + _air_advice(c["aqi"], c.get("aqi_category", "")) + note)

    if any(w in m for w in ["route", "path", "road", "safest", "navigate", "walk to"]):
        return ("Open the 🗺️ Map tab and search your destination. It shows the real routes with the live "
                "weather and air quality along each one and around it, and which one is healthiest." + note)

    if any(w in m for w in ["outdoor", "outside", "go out", "best time", "when", "jog", "walk", "exercise"]):
        if not best:
            return "I don't have enough forecast data for a recommendation right now." + note
        text = (f"Best hour to be outside (next 24 h, 5 AM–9 PM): {best['label']} — "
                f"predicted score {best['score']} ({best['risk']}).")
        if worst and worst["score"] >= 55:
            text += (f"\n\nAvoid around {worst['label']} — score {worst['score']}, "
                     f"mostly from {FACTOR_NAMES[worst['main_driver']]}.")
        return text + note

    asked_hour = _parse_hour(m)
    if asked_hour is not None:
        match = next((h for h in fc["hours"] if h["hour"] == asked_hour), None)
        if not match:
            return "That time is outside my 24-hour forecast window." + note
        when = "now" if match["label"] == "Now" else f"at {match['label']}"
        return (f"Predicted impact score {when}: {match['score']} ({match['risk']}).\n\n"
                f"• UV index: {match['uv_index']}\n• Feels like: {match['heat_index']}°C\n"
                f"• Air quality (NAQI): {match['aqi']}\n\n"
                f"Main factor: {FACTOR_NAMES[match['main_driver']]}." + note)

    if any(w in m for w in ["predict", "forecast", "later", "future", "hour"]):
        nxt = fc["hours"][1:7]
        lines = [f"• {h['label']}: {h['score']} ({h['risk']})" for h in nxt]
        return ("Your predicted impact score for the coming hours:\n\n" + "\n".join(lines)
                + (f"\n\nPeak: {worst['score']} at {worst['label']}." if worst else "") + note)

    if any(w in m for w in ["nois", "loud", "sound", "crowd", "busy"]):
        return ("I don't have live noise or crowd data — there's no reliable public feed for them, so I "
                "don't guess. On the map, main roads, markets and bus stands along your route are marked "
                "so you know where to expect them." + note)

    driver = FACTOR_NAMES[impact["main_driver"]]
    return (f"Your impact score in {loc} is {score} ({risk}). The biggest factor right now is {driver}.\n\n"
            f"• {_uv_advice(c['uv_index'])}\n• {_heat_advice(c['heat_index'])}\n"
            f"• {_air_advice(c['aqi'], c.get('aqi_category', ''))}\n\n"
            "Ask me about the weather, rain, sun, heat, air, or the best time to go out." + note)
