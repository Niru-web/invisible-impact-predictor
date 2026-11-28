"""SQLite storage for the user profile, daily check-ins and score history."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

DB_PATH = os.environ.get("IIP_DB_PATH",
                         os.path.join(os.path.dirname(__file__), "data", "iip.db"))

DEFAULT_PROFILE = {
    "name": "",
    "resting_heart_rate": 70,
    "skin_type": 4,
    "sensitivity": {"uv": 50, "heat": 50, "air": 50},
}


@contextmanager
def _conn():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_db() -> None:
    with _conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS profiles (user_id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS checkins (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, ts TEXT,
            fatigue INTEGER, mood INTEGER, heart_rate INTEGER);
        CREATE TABLE IF NOT EXISTS readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, ts TEXT,
            score INTEGER, uv REAL, heat_index REAL, aqi INTEGER);
        CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, kind TEXT, lat REAL, lon REAL,
            note TEXT, created TEXT, expires TEXT, confirms INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS trips (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, ts TEXT, data TEXT NOT NULL);
        """)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(reports)")}
        if "gone" not in cols:                       # migrate databases made before "gone" votes
            c.execute("ALTER TABLE reports ADD COLUMN gone INTEGER DEFAULT 0")


# ─── PROFILE ─────────────────────────────────────────────────────────────
def get_profile(user_id: str) -> dict:
    with _conn() as c:
        row = c.execute("SELECT data FROM profiles WHERE user_id=?", (user_id,)).fetchone()
    stored = json.loads(row["data"]) if row else {}
    return {
        **DEFAULT_PROFILE, **stored,
        "sensitivity": {k: stored.get("sensitivity", {}).get(k, v) for k, v in DEFAULT_PROFILE["sensitivity"].items()},
        "user_id": user_id,
    }


def list_profiles() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT user_id, data FROM profiles ORDER BY user_id").fetchall()
    return [{"user_id": r["user_id"], "name": json.loads(r["data"]).get("name", "")} for r in rows]


def save_profile(user_id: str, data: dict) -> dict:
    data = {k: v for k, v in data.items() if k != "user_id"}
    with _conn() as c:
        c.execute("INSERT INTO profiles(user_id, data) VALUES(?, ?) "
                  "ON CONFLICT(user_id) DO UPDATE SET data=excluded.data",
                  (user_id, json.dumps(data)))
    return get_profile(user_id)


# ─── CHECK-INS ───────────────────────────────────────────────────────────
def add_checkin(user_id: str, fatigue, mood, heart_rate) -> None:
    with _conn() as c:
        c.execute("INSERT INTO checkins(user_id, ts, fatigue, mood, heart_rate) VALUES(?,?,?,?,?)",
                  (user_id, datetime.now().isoformat(timespec="seconds"), fatigue, mood, heart_rate))


def latest_checkin_today(user_id: str) -> dict | None:
    """Most recent check-in from the last 12 hours (older ones no longer apply)."""
    since = (datetime.now() - timedelta(hours=12)).isoformat(timespec="seconds")
    with _conn() as c:
        row = c.execute("SELECT ts, fatigue, mood, heart_rate FROM checkins "
                        "WHERE user_id=? AND ts>=? ORDER BY ts DESC LIMIT 1",
                        (user_id, since)).fetchone()
    return dict(row) if row else None


# ─── READINGS / HISTORY ──────────────────────────────────────────────────
def log_reading(user_id: str, score: int, uv: float, heat_index: float, aqi: int,
                min_gap_minutes: int = 5) -> None:
    now = datetime.now()
    with _conn() as c:
        last = c.execute("SELECT ts FROM readings WHERE user_id=? ORDER BY ts DESC LIMIT 1",
                         (user_id,)).fetchone()
        if last and now - datetime.fromisoformat(last["ts"]) < timedelta(minutes=min_gap_minutes):
            return
        c.execute("INSERT INTO readings(user_id, ts, score, uv, heat_index, aqi) VALUES(?,?,?,?,?,?)",
                  (user_id, now.isoformat(timespec="seconds"), score, uv, heat_index, aqi))


def today_stats(user_id: str) -> dict:
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    with _conn() as c:
        rows = c.execute("SELECT ts, score, uv, heat_index, aqi FROM readings "
                         "WHERE user_id=? AND ts>=? ORDER BY ts", (user_id, start)).fetchall()
    if not rows:
        return {"readings": 0, "avg_score": None, "peak_score": None,
                "peak_uv": None, "peak_heat_index": None, "worst_aqi": None, "timeline": []}
    return {
        "readings": len(rows),
        "avg_score": round(sum(r["score"] for r in rows) / len(rows)),
        "peak_score": max(r["score"] for r in rows),
        "peak_uv": max(r["uv"] for r in rows),
        "peak_heat_index": max(r["heat_index"] for r in rows),
        "worst_aqi": max(r["aqi"] for r in rows),
        "timeline": [{"time": r["ts"][11:16], "score": r["score"]} for r in rows],
    }


# ─── COMMUNITY PULSE (crowd-reported hazards / relief spots) ─────────────
def add_report(user_id: str, kind: str, lat: float, lon: float, note: str, ttl_h: float) -> dict:
    now = datetime.now()
    with _conn() as c:
        cur = c.execute("INSERT INTO reports(user_id, kind, lat, lon, note, created, expires) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (user_id, kind, lat, lon, note, now.isoformat(timespec="seconds"),
                         (now + timedelta(hours=ttl_h)).isoformat(timespec="seconds")))
        rid = cur.lastrowid
    return get_report(rid)


def get_report(rid: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM reports WHERE id=?", (rid,)).fetchone()
    return dict(row) if row else None


def confirm_report(rid: int, ttl_h: float) -> dict | None:
    """'Still there' — counts a confirmation and pushes the expiry forward."""
    exp = (datetime.now() + timedelta(hours=ttl_h)).isoformat(timespec="seconds")
    with _conn() as c:
        c.execute("UPDATE reports SET confirms = confirms + 1, expires = MAX(expires, ?) WHERE id=?",
                  (exp, rid))
    return get_report(rid)


def mark_gone(rid: int) -> dict | None:
    """'It's gone' vote. A report is hidden once gone votes outweigh confirmations by 2."""
    with _conn() as c:
        c.execute("UPDATE reports SET gone = gone + 1 WHERE id=?", (rid,))
    return get_report(rid)


def recent_report_count(user_id: str, minutes: int = 60) -> int:
    since = (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM reports WHERE user_id=? AND created>=?",
                         (user_id, since)).fetchone()[0]


def active_reports(s: float, w: float, n: float, e: float) -> list[dict]:
    now = datetime.now().isoformat(timespec="seconds")
    with _conn() as c:
        rows = c.execute("SELECT * FROM reports WHERE expires > ? AND lat BETWEEN ? AND ? "
                         "AND lon BETWEEN ? AND ? AND COALESCE(gone, 0) < confirms + 2 "
                         "ORDER BY created DESC LIMIT 500",
                         (now, s, n, w, e)).fetchall()
    return [dict(r) for r in rows]


# ─── BODY LOG (trips the user actually took) ─────────────────────────────
def add_trip(user_id: str, data: dict) -> None:
    with _conn() as c:
        c.execute("INSERT INTO trips(user_id, ts, data) VALUES(?,?,?)",
                  (user_id, datetime.now().isoformat(timespec="seconds"), json.dumps(data)))


def trips_since(user_id: str, days: int) -> list[dict]:
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    with _conn() as c:
        rows = c.execute("SELECT ts, data FROM trips WHERE user_id=? AND ts>=? ORDER BY ts",
                         (user_id, since)).fetchall()
    return [{"ts": r["ts"], **json.loads(r["data"])} for r in rows]
