"""Barber side.

M1 Profile service: price, service, length, availability (validated).
M2 Instagram importer (DEMO STAND-IN): the barber picks the photos they authorize; each becomes a
   draft that is never shown until the barber approves it (R-CONS-01). A real connection needs
   Instagram's API and Meta app review, which is future work.
M3 Post tagger: Gemini suggests the five fields and a confidence for each uploaded photo. Every
   post waits as a draft until the barber confirms the tags (R-TAG-02, changed 2026-12-04: in the
   live TC-TAG-01 run Gemini gave 0.85-0.95 confidence on wrong tags, so a 0.7 threshold let them
   through). Confidence below 0.7 and words outside the Haircut Terms are flagged on the draft.
   If Gemini is off or fails, the barber tags by hand.
"""
import csv
import io
import json
import re
import secrets
from datetime import timedelta
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from matcher import FIELDS, gemini

from . import clock, db, trace
from .booking import BookingError
from .feedback import reliability

ROOT = Path(__file__).resolve().parent.parent
UPLOADS = ROOT / "static" / "uploads"
CONFIDENCE_MIN = 0.7
PHOTO_MAX_PX = 640


# ---------- photos ----------
def save_photo(image_bytes, folder):
    """Re-encode as JPEG (drops EXIF, including any GPS location) and return its URL."""
    try:
        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("RGB")
    except (UnidentifiedImageError, OSError):
        raise BookingError("That file isn't a photo we can read. Upload a JPG, PNG or WEBP.", 400)
    img.thumbnail((PHOTO_MAX_PX, PHOTO_MAX_PX))
    out_dir = UPLOADS / folder
    out_dir.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(8) + ".jpg"
    img.save(out_dir / name, "JPEG", quality=82, optimize=True)
    return f"/uploads/{folder}/{name}"


# ---------- tag vocabulary (R-TAG-02) ----------
_vocab = None


def vocabulary():
    """Allowed words per field: the Haircut Terms plus every word the team used in its labels."""
    global _vocab
    if _vocab is None:
        terms = {}
        for line in gemini.HAIRCUT_TERMS.splitlines():
            m = re.match(r"(Fade|Top / Style|Texture|Lineup|Beard):(.*)", line)
            key = {"Fade": "fade", "Top / Style": "style", "Texture": "texture",
                   "Lineup": "lineup", "Beard": "beard"}.get(m.group(1)) if m else None
            if key:
                terms[key] = m.group(2)
                last = key
            elif terms:
                terms[last] += " " + line
        haircuts = json.loads(db.HAIRCUTS_PATH.read_text())
        _vocab = {f: set(_words(terms.get(f, "") + " " + " ".join(h[f] for h in haircuts))) for f in FIELDS}
    return _vocab


def _words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def out_of_vocabulary(tags):
    """Fields that are empty or use a word outside the vocabulary."""
    vocab = vocabulary()
    bad = []
    for f in FIELDS:
        words = _words(tags.get(f) or "")
        if not words or any(w not in vocab[f] for w in words):
            bad.append(f)
    return bad


# ---------- posts ----------
def add_posts(conn, barber_id, files, source="upload", caption=None):
    """files: list of (bytes, mime). Returns the created posts."""
    created = []
    for image_bytes, mime in files:
        url = save_photo(image_bytes, "posts")
        tags = {f: None for f in FIELDS}
        description, confidence, tag_source, issue = None, None, "barber", None
        if gemini.is_configured():
            try:
                t = gemini.tag_post(image_bytes, mime, caption)
                if t["usable"]:
                    tags = {f: t[f] for f in FIELDS}
                    description, confidence, tag_source = t["description"], t["confidence"], "model"
                else:
                    issue = t["issue"] or "We couldn't see a haircut in this photo."
            except gemini.GeminiError as e:
                issue = "Automatic tagging is unavailable; please tag this cut yourself."
                trace.event("tagger", fallback_used=True, error=str(e)[:200])
        else:
            issue = "Automatic tagging is off (no Gemini key); please tag this cut yourself."
        bad = out_of_vocabulary(tags)
        # flags shown on the draft; the barber confirms every post either way (R-TAG-02, R-CONS-01)
        low_confidence = confidence is None or confidence < CONFIDENCE_MIN
        needs_review = True
        live = False
        pid = f"{barber_id}-u{secrets.token_hex(3)}"
        conn.execute(
            "INSERT INTO posts (id, barber_id, photo_url, fade, style, texture, lineup, beard, description, status,"
            " source, tag_source, confidence, approved, created, sort) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, barber_id, url, *[tags[f] for f in FIELDS], description, "live" if live else "draft",
             source, tag_source, confidence, int(live), clock.iso(clock.now()), 100000))
        trace.event("tagger", post_id=pid, source=source, tag_source=tag_source, confidence=confidence,
                    out_of_vocabulary=bad, status="live" if live else "draft")
        created.append({**get_post(conn, pid), "issue": issue, "needs_review": needs_review,
                        "low_confidence": low_confidence, "out_of_vocabulary": bad})
    db.bump_posts()
    return created


def get_post(conn, post_id):
    r = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
    return dict(r) if r else None


def update_post(conn, barber_id, post_id, tags, approve):
    post = get_post(conn, post_id)
    if not post or post["barber_id"] != barber_id:
        raise BookingError("Post not found.", 404)
    new = {f: ((tags.get(f) if f in tags else post[f]) or "").strip()[:120] or None for f in FIELDS}
    changed = any(new[f] != post[f] for f in FIELDS)
    status, approved = post["status"], post["approved"]
    if approve:
        missing = [f for f in FIELDS if not new[f]]
        if missing:
            raise BookingError("Fill in all five fields before publishing: " + ", ".join(missing) + ".", 400)
        status, approved = "live", 1
    conn.execute("UPDATE posts SET fade=?, style=?, texture=?, lineup=?, beard=?, status=?, approved=?,"
                 " tag_source=? WHERE id=?", (*[new[f] for f in FIELDS], status, approved,
                                              "barber" if changed else post["tag_source"], post_id))
    db.bump_posts()
    trace.event("tagger", post_id=post_id, action="approve" if approve else "edit", edited=changed)
    return get_post(conn, post_id)


def delete_post(conn, barber_id, post_id):
    post = get_post(conn, post_id)
    if not post or post["barber_id"] != barber_id:
        raise BookingError("Post not found.", 404)
    if conn.execute("SELECT 1 FROM bookings WHERE post_id = ?", (post_id,)).fetchone():
        raise BookingError("This post is the cut reference for a booking, so it can't be deleted.")
    conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    db.bump_posts()


# ---------- profile and availability (M1) ----------
def profile(conn, barber_id):
    r = conn.execute("SELECT * FROM barbers WHERE id = ?", (barber_id,)).fetchone()
    return dict(r) if r else None


def update_profile(conn, barber_id, data):
    fields = {}
    if "price" in data:
        try:
            price = float(data["price"])
        except (TypeError, ValueError):
            raise BookingError("Price must be a number.", 400)
        if not 5 <= price <= 500:
            raise BookingError("Price must be between $5 and $500.", 400)
        fields["price"] = round(price, 2)
    if "minutes" in data:
        try:
            minutes = int(data["minutes"])
        except (TypeError, ValueError):
            raise BookingError("Length must be a whole number of minutes.", 400)
        if not 10 <= minutes <= 240:
            raise BookingError("Length must be between 10 and 240 minutes.", 400)
        fields["minutes"] = minutes
    if "service" in data:
        service = str(data["service"] or "").strip()[:120]
        if not service:
            raise BookingError("Describe the service.", 400)
        fields["service"] = service
    if fields:
        conn.execute(f"UPDATE barbers SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?",
                     (*fields.values(), barber_id))
        db.bump_posts()  # price is shown on posts
        trace.event("profile", barber_id=barber_id, changed=sorted(fields))
    return profile(conn, barber_id)


def slots_for(conn, barber_id, days=14):
    now = clock.now()
    rows = conn.execute(
        "SELECT s.*, k.id AS booking_id, u.name AS customer_name FROM slots s LEFT JOIN bookings k"
        " ON k.slot_id = s.id AND k.status IN ('confirmed', 'completed', 'no_show') LEFT JOIN users u"
        " ON u.id = k.customer_id WHERE s.barber_id = ? AND s.start > ? AND s.start < ? ORDER BY s.start",
        (barber_id, clock.iso(now), clock.iso(now + timedelta(days=days)))).fetchall()
    return [dict(r) for r in rows]


def add_slot(conn, barber_id, start_text, minutes=None):
    try:
        start = clock.parse(start_text)
    except (TypeError, ValueError):
        raise BookingError("Pick a valid date and time.", 400)
    if start <= clock.now():
        raise BookingError("New slots must be in the future.", 400)
    minutes = int(minutes or profile(conn, barber_id)["minutes"] or 40)
    end = start + timedelta(minutes=minutes)
    for r in conn.execute("SELECT start, minutes FROM slots WHERE barber_id = ? AND start > ? AND start < ?",
                          (barber_id, clock.iso(start - timedelta(hours=6)), clock.iso(end))):
        s = clock.parse(r["start"])
        if s < end and start < s + timedelta(minutes=r["minutes"]):
            raise BookingError(f"That overlaps your slot at {s.strftime('%-I:%M %p')}.", 409)
    conn.execute("INSERT INTO slots (barber_id, start, minutes, status) VALUES (?,?,?, 'open')",
                 (barber_id, clock.iso(start), minutes))


def remove_slot(conn, barber_id, slot_id):
    cur = conn.execute("DELETE FROM slots WHERE id = ? AND barber_id = ? AND status = 'open'", (slot_id, barber_id))
    if cur.rowcount != 1:
        raise BookingError("Only open slots can be removed.", 409)


# ---------- dashboard ----------
def dashboard(conn, barber_id):
    now = clock.iso(clock.now())
    bookings = [dict(r) for r in conn.execute(
        "SELECT k.*, u.name AS customer_name, p.photo_url, p.fade, p.style, a.showed, a.on_time"
        " FROM bookings k JOIN users u ON u.id = k.customer_id JOIN posts p ON p.id = k.post_id"
        " LEFT JOIN attendance a ON a.booking_id = k.id"
        " WHERE k.barber_id = ? AND k.status IN ('confirmed', 'completed', 'no_show') ORDER BY k.start",
        (barber_id,))]
    for b in bookings:
        b["customer_reliability"] = reliability(conn, b["customer_id"])  # visible to barbers (R-PRIV-03)
    done = [b for b in bookings if b["status"] in ("completed", "no_show")]
    ratings = conn.execute("SELECT AVG(rating) AS avg, COUNT(*) AS n FROM reviews WHERE barber_id = ?",
                           (barber_id,)).fetchone()
    posts = [dict(r) for r in conn.execute(
        "SELECT * FROM posts WHERE barber_id = ? ORDER BY status = 'live', sort, created", (barber_id,))]
    tagged = [p for p in posts if p["tag_source"] in ("model", "barber") and p["source"] != "spreadsheet"]
    metrics = {
        "bookings": len(bookings),
        "upcoming": sum(1 for b in bookings if b["status"] == "confirmed" and b["start"] > now),
        "new_customers": len({b["customer_id"] for b in bookings}),
        "completed": sum(1 for b in done if b["status"] == "completed"),
        "no_show_rate": round(sum(1 for b in done if b["status"] == "no_show") / len(done), 3) if done else None,
        "avg_rating": round(ratings["avg"], 2) if ratings["avg"] else None, "reviews": ratings["n"],
        "posts_live": sum(1 for p in posts if p["status"] == "live"),
        "drafts": sum(1 for p in posts if p["status"] == "draft"),
        "model_tags_kept": (round(sum(1 for p in tagged if p["tag_source"] == "model") / len(tagged), 3)
                            if tagged else None),
    }
    return {"profile": profile(conn, barber_id), "metrics": metrics, "bookings": bookings, "posts": posts}


def bookings_csv(conn, barber_id):
    rows = conn.execute(
        "SELECT k.id, k.start, k.service, k.price, k.status, u.name AS customer, k.post_id FROM bookings k"
        " JOIN users u ON u.id = k.customer_id WHERE k.barber_id = ? AND k.status IN"
        " ('confirmed', 'completed', 'no_show', 'cancelled') ORDER BY k.start", (barber_id,)).fetchall()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["booking_id", "start", "service", "price", "status", "customer", "cut_reference_post"])
    for r in rows:
        w.writerow(list(r))
    return out.getvalue()
