"""SQLite storage. The database file (data/app.db) is created on first run and not committed.

Seed data:
- barber profiles from data/barbers.json (Shop Info tab: listed prices and addresses)
- the 140 labeled haircuts from data/haircuts.json as live posts
- SAMPLE availability: the spreadsheet has no schedules, so each barber gets generated
  open hours for the next two weeks, with some slots already taken. Barbers edit them
  in their dashboard. Every generated slot is marked sample = 1.
- demo accounts: four sample customers and one account per barber profile
No reviews, ratings or bookings are seeded.
"""
import hashlib
import json
import sqlite3
from datetime import timedelta
from pathlib import Path

from . import clock

ROOT = Path(__file__).resolve().parent.parent
HAIRCUTS_PATH = ROOT / "data" / "haircuts.json"
BARBERS_PATH = ROOT / "data" / "barbers.json"

DEMO_CUSTOMERS = [("u_alex", "Alex"), ("u_jonanthony", "JonAnthony"), ("u_brian", "Brian"), ("u_deba", "Deba")]
RETIRED_CUSTOMERS = ["u_jordan", "u_sam"]  # earlier demo accounts, removed if they have no history
SAMPLE_DAYS = 14
SAMPLE_TAKEN_SHARE = 0.35

SCHEMA = """
CREATE TABLE IF NOT EXISTS barbers (
  id TEXT PRIMARY KEY, shop TEXT NOT NULL, barber TEXT, price REAL, service TEXT, minutes INTEGER,
  neighborhood TEXT, address TEXT, lat REAL, lng REAL,
  price_source TEXT, price_confidence TEXT, price_note TEXT, subscription TEXT DEFAULT 'basic');
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('customer', 'barber')),
  barber_id TEXT REFERENCES barbers(id), reminders_on INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS posts (
  id TEXT PRIMARY KEY, barber_id TEXT NOT NULL REFERENCES barbers(id), photo_url TEXT,
  fade TEXT, style TEXT, texture TEXT, lineup TEXT, beard TEXT, description TEXT,
  status TEXT NOT NULL CHECK (status IN ('live', 'draft')),
  source TEXT NOT NULL,            -- spreadsheet | upload | instagram
  tag_source TEXT NOT NULL,        -- team | model | barber
  confidence REAL, approved INTEGER NOT NULL DEFAULT 0, created TEXT, sort INTEGER);
CREATE TABLE IF NOT EXISTS slots (
  id INTEGER PRIMARY KEY, barber_id TEXT NOT NULL REFERENCES barbers(id), start TEXT NOT NULL,
  minutes INTEGER NOT NULL, status TEXT NOT NULL CHECK (status IN ('open', 'held', 'booked')),
  held_by TEXT, hold_expires TEXT, sample INTEGER NOT NULL DEFAULT 0, UNIQUE (barber_id, start));
CREATE TABLE IF NOT EXISTS seeded_days (barber_id TEXT, day TEXT, PRIMARY KEY (barber_id, day));
CREATE TABLE IF NOT EXISTS bookings (
  id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES users(id), barber_id TEXT NOT NULL,
  post_id TEXT NOT NULL, slot_id INTEGER NOT NULL, start TEXT NOT NULL, minutes INTEGER NOT NULL,
  service TEXT, price REAL NOT NULL, status TEXT NOT NULL, payment_ref TEXT,
  created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reminders (
  id INTEGER PRIMARY KEY, booking_id TEXT NOT NULL REFERENCES bookings(id), kind TEXT NOT NULL,
  send_at TEXT NOT NULL, status TEXT NOT NULL, text TEXT NOT NULL, sent_at TEXT,
  UNIQUE (booking_id, kind));
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, text TEXT NOT NULL, created TEXT NOT NULL,
  read INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY, booking_id TEXT NOT NULL UNIQUE REFERENCES bookings(id),
  customer_id TEXT NOT NULL, barber_id TEXT NOT NULL, post_id TEXT NOT NULL,
  rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5), text TEXT, photo_url TEXT, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS private_notes (
  id INTEGER PRIMARY KEY, booking_id TEXT NOT NULL UNIQUE REFERENCES bookings(id),
  customer_id TEXT NOT NULL, barber_id TEXT NOT NULL, text TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attendance (
  booking_id TEXT PRIMARY KEY REFERENCES bookings(id), barber_id TEXT NOT NULL, customer_id TEXT NOT NULL,
  showed INTEGER NOT NULL, on_time INTEGER, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS searches (
  id INTEGER PRIMARY KEY, customer_id TEXT, attributes TEXT, filters TEXT, status TEXT,
  results INTEGER, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS next_cuts (
  booking_id TEXT PRIMARY KEY, post_id TEXT, reason TEXT, dismissed INTEGER NOT NULL DEFAULT 0);
"""

_posts_version = 0


def posts_version():
    return _posts_version


def bump_posts():
    """Call after any change to posts so the search index is rebuilt."""
    global _posts_version
    _posts_version += 1


def connect(path):
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init(path):
    conn = connect(path)
    conn.executescript(SCHEMA)
    seed(conn)
    ensure_availability(conn)
    bump_posts()
    return conn


def seed(conn):
    barbers = json.loads(BARBERS_PATH.read_text())
    haircuts = json.loads(HAIRCUTS_PATH.read_text())
    now = clock.iso(clock.now())
    conn.execute("BEGIN")
    for b in barbers:  # INSERT OR IGNORE keeps a barber's own profile edits across restarts
        conn.execute(
            "INSERT OR IGNORE INTO barbers (id, shop, barber, price, service, minutes, neighborhood, address,"
            " lat, lng, price_source, price_confidence, price_note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (b["id"], b["shop"], b["barber"], b["price"], b["service"], b["minutes"], b["neighborhood"],
             b["address"], b["lat"], b["lng"], b["price_source"], b["price_confidence"], b["price_note"]))
        name = b["barber"] or b["shop"]
        conn.execute("INSERT OR IGNORE INTO users (id, name, role, barber_id) VALUES (?,?,?,?)",
                     (f"b:{b['id']}", name, "barber", b["id"]))
    for uid, name in DEMO_CUSTOMERS:
        conn.execute("INSERT OR IGNORE INTO users (id, name, role) VALUES (?,?,?)", (uid, name, "customer"))
    for uid in RETIRED_CUSTOMERS:
        conn.execute("DELETE FROM users WHERE id = ? AND NOT EXISTS (SELECT 1 FROM bookings WHERE customer_id = ?)"
                     " AND NOT EXISTS (SELECT 1 FROM notifications WHERE user_id = ?)", (uid, uid, uid))
    for i, h in enumerate(haircuts):
        conn.execute(
            "INSERT OR IGNORE INTO posts (id, barber_id, photo_url, fade, style, texture, lineup, beard,"
            " status, source, tag_source, confidence, approved, created, sort)"
            " VALUES (?,?,?,?,?,?,?,?,'live','spreadsheet','team',1.0,1,?,?)",
            (h["id"], h["barber_id"], h["photo_url"], h["fade"], h["style"], h["texture"], h["lineup"],
             h["beard"], now, i))
    conn.execute("COMMIT")


def _unit(*parts):
    """Stable pseudo-random number in [0, 1) from text, so sample data is the same on every run."""
    digest = hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF


def ensure_availability(conn, days=SAMPLE_DAYS):
    """Add SAMPLE open slots for any day in the next `days` not yet generated for a barber."""
    today = clock.now().replace(hour=0, minute=0)
    barbers = conn.execute("SELECT id, minutes FROM barbers").fetchall()
    conn.execute("BEGIN")
    for b in barbers:
        closed_weekday = int(_unit(b["id"], "closed") * 7)
        step = max(30, -(-(b["minutes"] or 40) // 15) * 15)  # service length rounded up to 15 min
        for d in range(days):
            day = today + timedelta(days=d)
            key = day.strftime("%Y-%m-%d")
            if conn.execute("SELECT 1 FROM seeded_days WHERE barber_id=? AND day=?", (b["id"], key)).fetchone():
                continue
            conn.execute("INSERT INTO seeded_days VALUES (?,?)", (b["id"], key))
            if day.weekday() == closed_weekday:
                continue
            open_h, close_h = (11, 16) if day.weekday() == 6 else (10, 19)
            t = day.replace(hour=open_h)
            while t + timedelta(minutes=step) <= day.replace(hour=close_h):
                taken = _unit(b["id"], clock.iso(t)) < SAMPLE_TAKEN_SHARE
                conn.execute(
                    "INSERT OR IGNORE INTO slots (barber_id, start, minutes, status, sample) VALUES (?,?,?,?,1)",
                    (b["id"], clock.iso(t), b["minutes"] or 40, "booked" if taken else "open"))
                t += timedelta(minutes=step)
    conn.execute("COMMIT")
