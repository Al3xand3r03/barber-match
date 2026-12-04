"""M8 Booking service.

hold()     locks a slot for HOLD_MINUTES while the customer checks out (R-BOOK-01)
confirm()  books it only if the hold is still the customer's and the demo payment succeeds;
           otherwise there is no charge and the slot is released (R-BOOK-01)
Reminders are scheduled 24 h and 2 h before (R-REM-01) and delivered to the in-app inbox
by deliver_due(), which the app runs every 30 seconds. The same inbox carries the one review
reminder that feedback.py schedules after a completed cut.

Payments are a DEMO checkout: no card data is collected. The customer presses
"Pay (test)" or "Simulate declined card".
"""
import secrets
from datetime import timedelta

from . import clock, trace

HOLD_MINUTES = 5
REMINDERS = (("24h", timedelta(hours=24)), ("2h", timedelta(hours=2)))


class BookingError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def _booking(conn, booking_id):
    row = conn.execute(
        "SELECT k.*, b.shop, b.barber, b.address, b.neighborhood, p.photo_url, p.fade, p.style, p.texture,"
        " p.lineup, p.beard, u.name AS customer_name FROM bookings k JOIN barbers b ON b.id = k.barber_id"
        " JOIN posts p ON p.id = k.post_id JOIN users u ON u.id = k.customer_id WHERE k.id = ?",
        (booking_id,)).fetchone()
    return dict(row) if row else None


def get(conn, booking_id):
    return _booking(conn, booking_id)


def cut_label(b):
    return " · ".join(x for x in (b.get("fade"), b.get("style")) if x)


def available_slots(conn, barber_id, days=7):
    now = clock.now()
    rows = conn.execute(
        "SELECT id, start, minutes FROM slots WHERE barber_id = ? AND start > ? AND start < ?"
        " AND (status = 'open' OR (status = 'held' AND hold_expires < ?)) ORDER BY start",
        (barber_id, clock.iso(now), clock.iso(now + timedelta(days=days)), clock.iso(now))).fetchall()
    return [dict(r) for r in rows]


def hold(conn, customer_id, slot_id, post_id):
    """Lock the slot for this customer and create a pending booking (R-BOOK-01, R-BOOK-02)."""
    now = clock.now()
    post = conn.execute(
        "SELECT p.id, p.barber_id, p.status, b.price, b.service, b.minutes FROM posts p"
        " JOIN barbers b ON b.id = p.barber_id WHERE p.id = ?", (post_id,)).fetchone()
    if not post or post["status"] != "live":
        raise BookingError("That haircut post isn't available.", 404)
    conn.execute("BEGIN IMMEDIATE")
    try:
        slot = conn.execute("SELECT * FROM slots WHERE id = ?", (slot_id,)).fetchone()
        if not slot or slot["barber_id"] != post["barber_id"]:
            raise BookingError("That time isn't one of this barber's slots.", 404)
        if clock.parse(slot["start"]) <= now:
            raise BookingError("That time has already passed. Choose another time.")
        expires = clock.iso(now + timedelta(minutes=HOLD_MINUTES))
        cur = conn.execute(
            "UPDATE slots SET status = 'held', held_by = ?, hold_expires = ? WHERE id = ?"
            " AND (status = 'open' OR (status = 'held' AND (hold_expires < ? OR held_by = ?)))",
            (customer_id, expires, slot_id, clock.iso(now), customer_id))
        if cur.rowcount != 1:
            raise BookingError("Someone else just took that time. Choose another time.")
        # any earlier pending booking on this slot (an expired hold) is closed
        conn.execute("UPDATE bookings SET status = 'expired', updated = ? WHERE slot_id = ? AND status = 'held'",
                     (clock.iso(now), slot_id))
        booking_id = "bk_" + secrets.token_hex(4)
        conn.execute(
            "INSERT INTO bookings (id, customer_id, barber_id, post_id, slot_id, start, minutes, service, price,"
            " status, created, updated) VALUES (?,?,?,?,?,?,?,?,?,'held',?,?)",
            (booking_id, customer_id, post["barber_id"], post_id, slot_id, slot["start"],
             post["minutes"] or slot["minutes"], post["service"], post["price"], clock.iso(now), clock.iso(now)))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    trace.event("booking", action="hold", booking_id=booking_id, slot_id=slot_id)
    b = _booking(conn, booking_id)
    b["hold_expires"] = expires
    return b


def demo_charge(amount, outcome):
    """Stand-in for a payment provider. Nothing is charged; no card data exists."""
    if outcome == "decline":
        return {"ok": False, "message": "The test card was declined. You have not been charged."}
    return {"ok": True, "ref": "demo_" + secrets.token_hex(5), "amount": amount}


def confirm(conn, customer_id, booking_id, payment_outcome="succeed"):
    now = clock.now()
    b = _booking(conn, booking_id)
    if not b or b["customer_id"] != customer_id:
        raise BookingError("Booking not found.", 404)
    if b["status"] != "held":
        raise BookingError("This booking is no longer waiting for payment. Choose a time again.")
    slot = conn.execute("SELECT * FROM slots WHERE id = ?", (b["slot_id"],)).fetchone()
    if slot["status"] != "held" or slot["held_by"] != customer_id or slot["hold_expires"] < clock.iso(now):
        conn.execute("UPDATE bookings SET status = 'expired', updated = ? WHERE id = ?", (clock.iso(now), booking_id))
        trace.event("booking", action="expired", booking_id=booking_id)
        raise BookingError("Your hold on this time ran out and you were not charged. Choose a time again.")

    charge = demo_charge(b["price"], payment_outcome)
    if not charge["ok"]:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE slots SET status = 'open', held_by = NULL, hold_expires = NULL"
                     " WHERE id = ? AND held_by = ?", (b["slot_id"], customer_id))
        conn.execute("UPDATE bookings SET status = 'payment_failed', updated = ? WHERE id = ?",
                     (clock.iso(now), booking_id))
        conn.execute("COMMIT")
        trace.event("booking", action="payment_failed", booking_id=booking_id)
        raise BookingError(charge["message"] + " Choose a time to try again.", 402)

    conn.execute("BEGIN IMMEDIATE")
    cur = conn.execute("UPDATE slots SET status = 'booked', hold_expires = NULL WHERE id = ? AND status = 'held'"
                       " AND held_by = ?", (b["slot_id"], customer_id))
    if cur.rowcount != 1:
        conn.execute("ROLLBACK")
        raise BookingError("That time was just taken. You were not charged.")
    conn.execute("UPDATE bookings SET status = 'confirmed', payment_ref = ?, updated = ? WHERE id = ?",
                 (charge["ref"], clock.iso(now), booking_id))
    schedule_reminders(conn, booking_id, now)
    conn.execute("COMMIT")
    trace.event("booking", action="confirmed", booking_id=booking_id)
    return _booking(conn, booking_id)


def reminder_text(b, kind):
    when = clock.parse(b["start"]).strftime("%a %b %-d at %-I:%M %p")
    lead = "Tomorrow" if kind == "24h" else "In 2 hours"
    return (f"{lead}: {when}, {b['barber'] or b['shop']} at {b['shop']}, {b['address']}. "
            f"Your cut: {cut_label(b)} (post {b['post_id']}).")


def schedule_reminders(conn, booking_id, now):
    """R-REM-01: 24 h and 2 h before. A reminder whose time has already passed is skipped."""
    b = _booking(conn, booking_id)
    start = clock.parse(b["start"])
    for kind, delta in REMINDERS:
        send_at = start - delta
        status = "scheduled" if send_at > now else "skipped"
        conn.execute("INSERT OR IGNORE INTO reminders (booking_id, kind, send_at, status, text) VALUES (?,?,?,?,?)",
                     (booking_id, kind, clock.iso(send_at), status, reminder_text(b, kind)))


def deliver_due(conn):
    """Send every scheduled reminder whose time has come, unless the customer turned reminders off."""
    now = clock.iso(clock.now())
    due = conn.execute(
        "SELECT r.id, r.text, r.kind, k.id AS booking_id, k.customer_id, k.status AS booking_status,"
        " u.reminders_on, EXISTS (SELECT 1 FROM reviews v WHERE v.booking_id = k.id) AS reviewed"
        " FROM reminders r JOIN bookings k ON k.id = r.booking_id JOIN users u"
        " ON u.id = k.customer_id WHERE r.status = 'scheduled' AND r.send_at <= ?", (now,)).fetchall()
    sent = 0
    for r in due:
        if r["kind"] == "review":  # S4 nudge: only for a completed cut that still has no review
            wanted = r["booking_status"] == "completed" and not r["reviewed"]
        else:
            wanted = r["booking_status"] == "confirmed"
        if not r["reminders_on"] or not wanted:
            conn.execute("UPDATE reminders SET status = 'skipped' WHERE id = ?", (r["id"],))
            continue
        conn.execute("INSERT INTO notifications (user_id, text, created) VALUES (?,?,?)",
                     (r["customer_id"], r["text"], now))
        conn.execute("UPDATE reminders SET status = 'sent', sent_at = ? WHERE id = ?", (now, r["id"]))
        trace.event("reminder", booking_id=r["booking_id"], kind=r["kind"])
        sent += 1
    return sent


def cancel(conn, customer_id, booking_id):
    b = _booking(conn, booking_id)
    if not b or b["customer_id"] != customer_id:
        raise BookingError("Booking not found.", 404)
    if b["status"] not in ("held", "confirmed"):
        raise BookingError("Only upcoming bookings can be cancelled.")
    now = clock.iso(clock.now())
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE slots SET status = 'open', held_by = NULL, hold_expires = NULL WHERE id = ?", (b["slot_id"],))
    conn.execute("UPDATE bookings SET status = 'cancelled', updated = ? WHERE id = ?", (now, booking_id))
    conn.execute("UPDATE reminders SET status = 'cancelled' WHERE booking_id = ? AND status = 'scheduled'",
                 (booking_id,))
    conn.execute("COMMIT")
    trace.event("booking", action="cancelled", booking_id=booking_id)


def ics(b):
    """Calendar file for a confirmed booking."""
    start = clock.parse(b["start"])
    end = start + timedelta(minutes=b["minutes"] or 40)
    fmt = "%Y%m%dT%H%M%S"

    def esc(t):
        return str(t or "").replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", " ")
    description = f"{b['service']} - ${b['price']:.0f}. Cut reference: {cut_label(b)} (post {b['post_id']})."
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Barber Match//Demo//EN", "BEGIN:VEVENT",
        f"UID:{b['id']}@barber-match.demo", f"DTSTAMP:{clock.now().strftime(fmt)}",
        f"DTSTART;TZID=America/New_York:{start.strftime(fmt)}",
        f"DTEND;TZID=America/New_York:{end.strftime(fmt)}",
        f"SUMMARY:{esc('Haircut with ' + (b['barber'] or b['shop']))}",
        f"LOCATION:{esc(b['shop'] + ', ' + b['address'])}",
        f"DESCRIPTION:{esc(description)}",
        "BEGIN:VALARM", "TRIGGER:-PT2H", "ACTION:DISPLAY", "DESCRIPTION:Haircut in 2 hours", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"
