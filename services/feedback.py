"""M9 Feedback and history.

- Barbers record attendance after an appointment (S5). Showed up -> completed; didn't -> no_show.
- If a completed cut isn't reviewed within 24 hours, the customer gets one inbox reminder (S4), then nothing.
- Only the customer of a completed booking can review it, once (R-REV-01).
- Private notes are visible only to the customer who wrote them and the barber they address (R-PRIV-02).
- Reliability is attendance and punctuality only; barbers see it, a customer sees only their own;
  no record means no data, never a penalty (R-PRIV-03).
"""
from datetime import timedelta

from . import clock, trace
from .booking import BookingError

MAX_TEXT = 1000
REVIEW_REMINDER_AFTER = timedelta(hours=24)


def _review_reminder_text(conn, b):
    r = conn.execute("SELECT shop, barber FROM barbers WHERE id = ?", (b["barber_id"],)).fetchone()
    return (f"How did your cut with {r['barber'] or r['shop']} turn out? Leave a rating in My appointments "
            f"(post {b['post_id']}).")


def record_attendance(conn, barber_id, booking_id, showed, on_time):
    b = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if not b or b["barber_id"] != barber_id:
        raise BookingError("Booking not found.", 404)
    if b["status"] not in ("confirmed", "completed", "no_show"):
        raise BookingError("Attendance can only be recorded for a confirmed appointment.")
    now = clock.iso(clock.now())
    showed = bool(showed)
    on_time = bool(on_time) if showed else None
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("INSERT INTO attendance (booking_id, barber_id, customer_id, showed, on_time, created)"
                 " VALUES (?,?,?,?,?,?) ON CONFLICT (booking_id) DO UPDATE SET showed = excluded.showed,"
                 " on_time = excluded.on_time", (booking_id, barber_id, b["customer_id"], int(showed),
                                                  None if on_time is None else int(on_time), now))
    conn.execute("UPDATE bookings SET status = ?, updated = ? WHERE id = ?",
                 ("completed" if showed else "no_show", now, booking_id))
    conn.execute("UPDATE reminders SET status = 'cancelled' WHERE booking_id = ? AND status = 'scheduled'"
                 " AND kind != 'review'", (booking_id,))
    if showed:  # S4: a customer who hasn't reviewed gets one inbox reminder 24 hours later, then nothing
        conn.execute("INSERT OR IGNORE INTO reminders (booking_id, kind, send_at, status, text) VALUES (?,?,?,?,?)",
                     (booking_id, "review", clock.iso(clock.now() + REVIEW_REMINDER_AFTER), "scheduled",
                      _review_reminder_text(conn, b)))
    conn.execute("COMMIT")
    trace.event("attendance", booking_id=booking_id, showed=showed, on_time=on_time)


def reliability(conn, customer_id):
    """Attendance record across all barbers. None when nothing has been recorded."""
    r = conn.execute("SELECT COUNT(*) AS n, SUM(showed) AS showed, SUM(COALESCE(on_time, 0)) AS on_time"
                     " FROM attendance WHERE customer_id = ?", (customer_id,)).fetchone()
    if not r["n"]:
        return None
    return {"appointments": r["n"], "showed": r["showed"], "on_time": r["on_time"],
            "no_shows": r["n"] - r["showed"]}


def review(conn, customer_id, booking_id, rating, text=None, private_note=None, photo_url=None):
    b = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if not b or b["customer_id"] != customer_id:
        raise BookingError("Only the customer of a completed booking can review it.", 403)
    if b["status"] != "completed":
        raise BookingError("You can review this barber after the appointment is completed.", 403)
    if conn.execute("SELECT 1 FROM reviews WHERE booking_id = ?", (booking_id,)).fetchone():
        raise BookingError("You've already reviewed this booking.")
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        raise BookingError("Pick a rating from 1 to 5.", 400)
    if not 1 <= rating <= 5:
        raise BookingError("Pick a rating from 1 to 5.", 400)
    now = clock.iso(clock.now())
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("INSERT INTO reviews (booking_id, customer_id, barber_id, post_id, rating, text, photo_url, created)"
                 " VALUES (?,?,?,?,?,?,?,?)", (booking_id, customer_id, b["barber_id"], b["post_id"], rating,
                                                (text or "").strip()[:MAX_TEXT] or None, photo_url, now))
    if private_note and private_note.strip():
        conn.execute("INSERT INTO private_notes (booking_id, customer_id, barber_id, text, created)"
                     " VALUES (?,?,?,?,?)", (booking_id, customer_id, b["barber_id"],
                                             private_note.strip()[:MAX_TEXT], now))
    conn.execute("COMMIT")
    # the trace records that a note exists, never its text (R-PRIV-02)
    trace.event("review", booking_id=booking_id, rating=rating, has_photo=bool(photo_url),
                has_private_note=bool(private_note and private_note.strip()))


def public_reviews(conn, barber_id=None, post_id=None):
    """Public reviews only: rating, text, after-photo, date. Never private notes or reliability."""
    where, args = ("r.barber_id = ?", (barber_id,)) if barber_id else ("r.post_id = ?", (post_id,))
    rows = conn.execute(
        f"SELECT r.rating, r.text, r.photo_url, r.created, r.post_id, u.name FROM reviews r"
        f" JOIN users u ON u.id = r.customer_id WHERE {where} ORDER BY r.created DESC", args).fetchall()
    return [{"rating": r["rating"], "text": r["text"], "photo_url": r["photo_url"], "date": r["created"][:10],
             "post_id": r["post_id"], "by": r["name"], "verified": True} for r in rows]


def notes_for_barber(conn, barber_id):
    return [dict(r) for r in conn.execute(
        "SELECT n.booking_id, n.text, n.created, u.name AS customer_name FROM private_notes n"
        " JOIN users u ON u.id = n.customer_id WHERE n.barber_id = ? ORDER BY n.created DESC", (barber_id,))]


def customer_history(conn, customer_id):
    """The customer's own bookings with their review and private note (S4, Save history)."""
    rows = conn.execute(
        "SELECT k.*, b.shop, b.barber, b.address, p.photo_url, p.fade, p.style, p.texture, p.lineup, p.beard,"
        " r.rating, r.text AS review_text, r.photo_url AS review_photo, n.text AS private_note"
        " FROM bookings k JOIN barbers b ON b.id = k.barber_id JOIN posts p ON p.id = k.post_id"
        " LEFT JOIN reviews r ON r.booking_id = k.id LEFT JOIN private_notes n ON n.booking_id = k.id"
        " WHERE k.customer_id = ? AND k.status NOT IN ('held', 'expired') ORDER BY k.start DESC",
        (customer_id,)).fetchall()
    return [dict(r) for r in rows]
