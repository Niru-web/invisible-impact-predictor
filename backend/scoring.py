"""
Scoring logic: heat index, India NAQI, personalised impact score, forecast.
Pure functions only (no network / database) so they are easy to test.
"""
from __future__ import annotations

import math

# ─── HEAT INDEX (NOAA Rothfusz regression) ───────────────────────────────
def heat_index_c(temp_c: float, rh: float) -> float:
    """'Feels like' temperature in °C from air temperature and relative humidity."""
    t = temp_c * 9 / 5 + 32
    simple = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + rh * 0.094)
    if (simple + t) / 2 < 80:
        hi = simple
    else:
        hi = (-42.379 + 2.04901523 * t + 10.14333127 * rh - 0.22475541 * t * rh
              - 0.00683783 * t * t - 0.05481717 * rh * rh + 0.00122874 * t * t * rh
              + 0.00085282 * t * rh * rh - 0.00000199 * t * t * rh * rh)
        if rh < 13 and 80 <= t <= 112:
            hi -= ((13 - rh) / 4) * math.sqrt((17 - abs(t - 95)) / 17)
        elif rh > 85 and 80 <= t <= 87:
            hi += ((rh - 85) / 10) * ((87 - t) / 5)
    # Below ~27 °C the heat index is not meaningful; use the air temperature.
    hi_c = (hi - 32) * 5 / 9
    return round(max(hi_c, temp_c) if temp_c >= 27 else temp_c, 1)


# ─── INDIA NATIONAL AIR QUALITY INDEX (CPCB) ─────────────────────────────
# (conc_low, conc_high, index_low, index_high) — 24-hour averages in µg/m³
_PM25_BP = [(0, 30, 0, 50), (30, 60, 50, 100), (60, 90, 100, 200),
            (90, 120, 200, 300), (120, 250, 300, 400), (250, 500, 400, 500)]
_PM10_BP = [(0, 50, 0, 50), (50, 100, 50, 100), (100, 250, 100, 200),
            (250, 350, 200, 300), (350, 430, 300, 400), (430, 600, 400, 500)]
_NAQI_CATEGORIES = [(50, "Good"), (100, "Satisfactory"), (200, "Moderate"),
                    (300, "Poor"), (400, "Very Poor"), (500, "Severe")]


def _sub_index(conc: float, table) -> int:
    conc = max(0.0, conc)
    for c_lo, c_hi, i_lo, i_hi in table:
        if conc <= c_hi:
            return round(i_lo + (conc - c_lo) * (i_hi - i_lo) / (c_hi - c_lo))
    return 500


def naqi(pm25: float, pm10: float) -> dict:
    """India NAQI from PM2.5 and PM10 (overall index = worst sub-index)."""
    s25, s10 = _sub_index(pm25, _PM25_BP), _sub_index(pm10, _PM10_BP)
    aqi = max(s25, s10)
    category = next(name for limit, name in _NAQI_CATEGORIES if aqi <= limit)
    return {"aqi": aqi, "category": category,
            "dominant": "PM2.5" if s25 >= s10 else "PM10"}


# ─── IMPACT SCORE ────────────────────────────────────────────────────────
# Only factors with real, live data: UV, heat (feels-like) and air quality.
# (Noise and crowding have no public live data source, so they are not scored.)
BASE_WEIGHTS = {"uv": 0.30, "heat": 0.40, "air": 0.30}
DEFAULT_SENSITIVITY = {"uv": 50, "heat": 50, "air": 50}

# ─── SUN DOSE ────────────────────────────────────────────────────────────
# UV index 1 = 25 mW/m² erythemally weighted irradiance → 1 hour = 90 J/m² = 0.9 SED (WHO/WMO).
SED_PER_UVI_HOUR = 0.9
# Typical minimal erythemal dose (MED, the dose that reddens skin) per Fitzpatrick skin type, in SED.
SKIN_TYPES = {
    1: {"label": "Type I — always burns, never tans", "med": 2.0},
    2: {"label": "Type II — burns easily, tans minimally", "med": 2.5},
    3: {"label": "Type III — sometimes burns, tans gradually", "med": 3.5},
    4: {"label": "Type IV — rarely burns, tans easily", "med": 4.5},
    5: {"label": "Type V — very rarely burns, brown skin", "med": 6.0},
    6: {"label": "Type VI — almost never burns, dark brown skin", "med": 10.0},
}


def _clamp(v: float, lo: float = 0, hi: float = 100) -> float:
    return max(lo, min(hi, v))


def risk_level(score: float) -> str:
    return "Low" if score < 30 else "Moderate" if score < 55 else "High" if score < 70 else "Critical"


RISK_COLORS = {"Low": "#4A8C5C", "Moderate": "#D4940F", "High": "#F97316", "Critical": "#C94B2F"}


def personal_weights(sensitivity: dict | None) -> dict:
    """Each 0–100 sensitivity scales its base weight 0.5×–1.5×, then renormalise."""
    sens = {**DEFAULT_SENSITIVITY, **{k: v for k, v in (sensitivity or {}).items() if k in BASE_WEIGHTS}}
    raw = {k: w * (0.5 + _clamp(sens[k]) / 100) for k, w in BASE_WEIGHTS.items()}
    total = sum(raw.values())
    return {k: v / total for k, v in raw.items()}


def factor_scores(c: dict) -> dict:
    """c needs: uv_index, heat_index (or temperature), aqi — all from live data."""
    heat = c.get("heat_index") if c.get("heat_index") is not None else c.get("temperature") or 0
    return {
        "uv": _clamp((c.get("uv_index") or 0) / 11 * 100),
        # NOAA heat index: caution from 27 °C, danger from ~41 °C, extreme danger 54 °C
        "heat": _clamp((heat - 27) / (54 - 27) * 100),
        # India NAQI: 300+ is "Very Poor"
        "air": _clamp((c.get("aqi") or 0) / 300 * 100),
    }


def checkin_adjustment(checkin: dict | None, resting_hr: int = 70) -> float:
    """How today's self-reported state shifts the score (−10 … +15)."""
    if not checkin:
        return 0.0
    adj = 0.0
    if checkin.get("fatigue") is not None:      # 0 = fresh … 10 = exhausted
        adj += (checkin["fatigue"] - 5) * 1.2
    if checkin.get("mood") is not None:         # 0 = very low … 10 = great
        adj += (5 - checkin["mood"]) * 0.6
    if checkin.get("heart_rate"):
        adj += min(6, max(0, checkin["heart_rate"] - resting_hr - 15) * 0.3)
    return _clamp(adj, -10, 15)


def impact_score(c: dict, sensitivity: dict | None = None, adjustment: float = 0.0) -> dict:
    factors = factor_scores(c)
    weights = personal_weights(sensitivity)
    env_score = sum(factors[k] * weights[k] for k in factors)
    total = round(_clamp(env_score + adjustment))
    risk = risk_level(total)
    contributions = {k: round(factors[k] * weights[k], 1) for k in factors}
    return {
        "total_score": total,
        "environment_score": round(env_score),
        "personal_adjustment": round(adjustment, 1),
        "risk_level": risk,
        "color": RISK_COLORS[risk],
        "factors": {k: round(v) for k, v in factors.items()},
        "weights": {k: round(v, 3) for k, v in weights.items()},
        "contributions": contributions,
        "main_driver": max(contributions, key=contributions.get),
    }


# ─── FORECAST ────────────────────────────────────────────────────────────
def forecast(hourly: list[dict], sensitivity: dict | None, hours: int = 12) -> dict:
    """Score each upcoming hour and find the best hour to be outdoors (5 AM–9 PM)."""
    rows = []
    for h in hourly[:24]:
        imp = impact_score(h, sensitivity)
        rows.append({
            "time": h["time"], "label": h["label"], "hour": h["hour"],
            "score": imp["total_score"], "risk": imp["risk_level"],
            "uv_index": h["uv_index"], "heat_index": h["heat_index"], "aqi": h["aqi"],
            "temperature": h.get("temperature"), "apparent_temperature": h.get("apparent_temperature"),
            "rain_prob": h.get("rain_prob"), "icon": h.get("icon"), "condition": h.get("condition"),
            "pm25": h.get("pm25"), "wind_speed": h.get("wind_speed"),
            "main_driver": imp["main_driver"], "warning": imp["total_score"] >= 55,
        })
    daytime = [r for r in rows if 5 <= r["hour"] <= 21]
    best = min(daytime, key=lambda r: r["score"]) if daytime else None
    worst = max(rows, key=lambda r: r["score"]) if rows else None
    return {"hours": rows[:hours], "best_hour": best, "worst_hour": worst}
