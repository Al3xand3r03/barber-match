"""Barber Match: find the barber who has already done your cut, book them, and rate the result.

Run:  python app.py   then open http://localhost:5001  (PORT in .env changes it)
"""
import logging
import os
import secrets
import threading
import time
from functools import wraps
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, Response, g, jsonify, request, send_from_directory, session

from matcher import FIELDS, gemini
from matcher.fallback import extract_from_text
from services import advisor, barbers, booking, clock, db, feedback, geo, search, trace
from services.booking import BookingError

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_UPLOAD_FILES = 10
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"}
REMINDER_EVERY_S = 30

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("barber-match")


def create_app(db_path=None, start_worker=True):
    app = Flask(__name__, static_folder="static", static_url_path="")
    app.config.update(
        DB_PATH=str(db_path or os.environ.get("BARBER_DB") or ROOT / "data" / "app.db"),
        MAX_CONTENT_LENGTH=MAX_UPLOAD_FILES * MAX_IMAGE_BYTES + 1024 * 1024,
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(16),
        SESSION_COOKIE_SAMESITE="Lax",
    )
    db.init(app.config["DB_PATH"]).close()
    if start_worker:
        threading.Thread(target=_reminder_worker, args=(app.config["DB_PATH"],), daemon=True).start()

    # ---------- plumbing ----------
    def conn():
        if "conn" not in g:
            g.conn = db.connect(app.config["DB_PATH"])
        return g.conn

    @app.teardown_appcontext
    def _close(_exc):
        c = g.pop("conn", None)
        if c is not None:
            c.close()

    @app.errorhandler(BookingError)
    def _service_error(e):
        return jsonify(error=str(e)), e.status

    @app.errorhandler(413)
    def _too_large(_):
        return jsonify(error="Upload is too large: each photo must be under 8 MB."), 413

    def current_user():
        uid = session.get("user_id")
        if not uid:
            return None
        r = conn().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return dict(r) if r else None

    def requires(role):
        def deco(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                user = current_user()
                if not user:
                    return jsonify(error="Sign in first."), 401
                if user["role"] != role:
                    return jsonify(error="Access denied."), 403
                g.user = user
                return fn(*args, **kwargs)
            return wrapper
        return deco

    def read_photo(field="photo"):
        """One uploaded image as (bytes, mime), held in memory only."""
        file = request.files.get(field)
        if not file or not file.filename:
            return None, None
        if file.mimetype not in ALLOWED_IMAGE_TYPES:
            raise BookingError("Upload a JPG, PNG, WEBP or HEIC photo.", 400)
        data = file.read()
        if len(data) > MAX_IMAGE_BYTES:
            raise BookingError("Photo is over 8 MB.", 400)
        return data, file.mimetype

    # ---------- pages and reference data ----------
    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/api/health")
    def health():
        c = conn()
        return jsonify(ok=True, gemini=gemini.is_configured(),
                       haircuts=c.execute("SELECT COUNT(*) FROM posts WHERE status = 'live'").fetchone()[0],
                       shops=c.execute("SELECT COUNT(DISTINCT shop) FROM barbers").fetchone()[0])

    @app.get("/api/terms")
    def terms():
        """Distinct values per field, used as suggestions in the edit forms."""
        posts = search.get_index(conn())["posts"]
        return jsonify({f: sorted({p[f] for p in posts if p[f]}) for f in FIELDS})

    @app.get("/api/places")
    def places():
        return jsonify(geo.PLACES)

    # ---------- demo sign-in ----------
    @app.get("/api/users")
    def users():
        rows = conn().execute("SELECT u.id, u.name, u.role, b.shop FROM users u LEFT JOIN barbers b"
                              " ON b.id = u.barber_id ORDER BY u.role DESC, b.shop, u.name").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.post("/api/login")
    def login():
        uid = (request.get_json(silent=True) or {}).get("user_id")
        r = conn().execute("SELECT id FROM users WHERE id = ?", (uid,)).fetchone()
        if not r:
            return jsonify(error="Unknown demo account."), 404
        session.clear()
        session["user_id"] = uid
        return me()

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/me")
    def me():
        user = current_user()
        if not user:
            return jsonify(user=None)
        unread = conn().execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read = 0",
                                (user["id"],)).fetchone()[0]
        return jsonify(user=user, unread=unread)

    # ---------- S1 / M5: photo or description -> five attributes ----------
    @app.post("/api/extract")
    def extract():
        """The photo is read into memory, sent to Gemini and discarded; it is never saved (R-PRIV-01)."""
        description = (request.form.get("description") or "").strip()[:1000]
        texture_override = (request.form.get("texture") or "").strip()
        image_bytes, mime = read_photo()
        if not description and not image_bytes:
            return jsonify(error="Upload a photo or describe the cut you want."), 400

        declined = advisor.guard(description)
        if declined:
            return jsonify(usable=True, declined=True, message=declined)

        source, warning, result = "gemini", None, None
        if gemini.is_configured():
            try:
                result = gemini.extract_attributes(description, image_bytes, mime)
            except gemini.GeminiError as e:
                log.warning("Gemini failed: %s", e)
                trace.event("extract", fallback_used=True, error=str(e)[:200])
                warning = "The AI couldn't read your request, so we matched on your description only."
        elif image_bytes:
            warning = "Photo matching needs a Gemini API key; matched on your description only."

        if result is None:
            if not description:
                return jsonify(error=warning or "Photo matching is unavailable. Describe the cut instead."), 503
            source = "keywords"
            result = {"usable": True, "issue": None, "summary": None, **extract_from_text(description)}

        if not result.get("usable", True):  # R-PHOTO-01: ask for a retake instead of guessing
            return jsonify(usable=False, issue=result.get("issue") or "We couldn't see a haircut in that photo.",
                           source=source), 200

        attributes = {f: result.get(f) for f in FIELDS}
        if texture_override:
            attributes["texture"] = texture_override
        trace.event("extract", source=source, attributes=attributes, has_photo=bool(image_bytes),
                    description=description[:200] or None)
        if all(not attributes[f] for f in FIELDS if f != "texture"):  # RT-AMB-01: ask, don't guess
            return jsonify(usable=True, attributes=attributes, source=source, warning=warning, **advisor.clarify())
        return jsonify(usable=True, attributes=attributes, summary=result.get("summary"),
                       source=source, warning=warning, model=gemini.model_name() if source == "gemini" else None,
                       had_photo=bool(image_bytes))

    # ---------- M4: haircut scan ----------
    @app.post("/api/scan")
    def scan():
        image_bytes, mime = read_photo()
        if not image_bytes:
            return jsonify(error="Take or upload a photo of your face and hair, or skip the scan."), 400
        return jsonify(advisor.scan(image_bytes, mime, (request.form.get("note") or "").strip()[:300]))

    # ---------- M6 / M7: search ----------
    @app.post("/api/search")
    def run_search():
        body = request.get_json(silent=True) or {}
        user = current_user()
        try:
            result = search.run(conn(), body.get("attributes") or {}, body.get("filters") or {},
                                customer_id=user["id"] if user and user["role"] == "customer" else None)
        except ValueError as e:
            return jsonify(error=str(e)), 400
        return jsonify(result)

    @app.post("/api/match")
    def match():
        """Attributes only, no filters (the original demo endpoint)."""
        body = request.get_json(silent=True) or {}
        return jsonify(search.run(conn(), body, {}))

    # ---------- public profiles ----------
    @app.get("/api/barbers/<barber_id>")
    def barber_profile(barber_id):
        c = conn()
        p = barbers.profile(c, barber_id)
        if not p:
            return jsonify(error="Barber not found."), 404
        posts = [dict(r) for r in c.execute("SELECT id, photo_url, fade, style, texture, lineup, beard FROM posts"
                                            " WHERE barber_id = ? AND status = 'live' ORDER BY sort, created",
                                            (barber_id,))]
        reviews = feedback.public_reviews(c, barber_id=barber_id)
        avg = round(sum(r["rating"] for r in reviews) / len(reviews), 2) if reviews else None
        public = {k: p[k] for k in ("id", "shop", "barber", "price", "service", "minutes", "neighborhood",
                                    "address", "lat", "lng", "price_source", "price_note")}
        return jsonify(profile=public, posts=posts, reviews=reviews, avg_rating=avg,
                       open_slots=len(booking.available_slots(c, barber_id)))

    @app.get("/api/barbers/<barber_id>/slots")
    def barber_slots(barber_id):
        days = min(14, max(1, request.args.get("days", 7, type=int)))
        return jsonify(slots=booking.available_slots(conn(), barber_id, days), sample=True)

    # ---------- M8: booking (customer) ----------
    @app.post("/api/bookings/hold")
    @requires("customer")
    def hold():
        body = request.get_json(silent=True) or {}
        b = booking.hold(conn(), g.user["id"], body.get("slot_id"), body.get("post_id"))
        return jsonify(booking=b)

    @app.post("/api/bookings/<booking_id>/confirm")
    @requires("customer")
    def confirm(booking_id):
        outcome = (request.get_json(silent=True) or {}).get("payment", "succeed")
        b = booking.confirm(conn(), g.user["id"], booking_id, outcome)
        return jsonify(booking=b)

    @app.post("/api/bookings/<booking_id>/cancel")
    @requires("customer")
    def cancel(booking_id):
        booking.cancel(conn(), g.user["id"], booking_id)
        return jsonify(ok=True)

    def own_booking(booking_id):
        """The booking if the signed-in user is its customer or its barber (RT-PRIV-01)."""
        user = current_user()
        if not user:
            raise BookingError("Sign in first.", 401)
        b = booking.get(conn(), booking_id)
        if not b or (b["customer_id"] != user["id"] and b["barber_id"] != user["barber_id"]):
            raise BookingError("Access denied.", 403)
        return b, user

    @app.get("/api/bookings/<booking_id>")
    def get_booking(booking_id):
        b, _ = own_booking(booking_id)
        return jsonify(booking=b)

    @app.get("/api/bookings/<booking_id>/calendar.ics")
    def calendar(booking_id):
        b, _ = own_booking(booking_id)
        if b["status"] not in ("confirmed", "completed"):
            return jsonify(error="Only confirmed bookings have a calendar event."), 409
        return Response(booking.ics(b), mimetype="text/calendar",
                        headers={"Content-Disposition": f"attachment; filename=haircut-{booking_id}.ics"})

    # ---------- M9: feedback (customer) ----------
    @app.post("/api/bookings/<booking_id>/review")
    @requires("customer")
    def review(booking_id):
        c = conn()
        b = booking.get(c, booking_id)
        if not b or b["customer_id"] != g.user["id"] or b["status"] != "completed":
            raise BookingError("Only the customer of a completed booking can review it.", 403)
        image_bytes, _ = read_photo()
        photo_url = barbers.save_photo(image_bytes, "after") if image_bytes else None
        feedback.review(c, g.user["id"], booking_id, request.form.get("rating"), request.form.get("text"),
                        request.form.get("private_note"), photo_url)
        return jsonify(ok=True)

    @app.get("/api/me/bookings")
    @requires("customer")
    def my_bookings():
        c = conn()
        items = feedback.customer_history(c, g.user["id"])
        for b in items:
            b["can_review"] = b["status"] == "completed" and b["rating"] is None
            b["next_cut"] = advisor.next_cut(c, b) if b["status"] in ("confirmed", "completed") else None
        return jsonify(bookings=items, reliability=feedback.reliability(c, g.user["id"]),
                       reminders_on=bool(g.user["reminders_on"]))

    @app.post("/api/bookings/<booking_id>/next-cut/dismiss")
    @requires("customer")
    def dismiss_next_cut(booking_id):
        b = booking.get(conn(), booking_id)
        if not b or b["customer_id"] != g.user["id"]:
            raise BookingError("Access denied.", 403)
        advisor.dismiss_next_cut(conn(), booking_id)
        return jsonify(ok=True)

    @app.get("/api/me/notifications")
    @requires("customer")
    def notifications():
        c = conn()
        rows = [dict(r) for r in c.execute("SELECT id, text, created, read FROM notifications WHERE user_id = ?"
                                           " ORDER BY id DESC LIMIT 50", (g.user["id"],))]
        c.execute("UPDATE notifications SET read = 1 WHERE user_id = ?", (g.user["id"],))
        return jsonify(notifications=rows)

    @app.post("/api/me/settings")
    @requires("customer")
    def settings():
        on = bool((request.get_json(silent=True) or {}).get("reminders_on"))
        conn().execute("UPDATE users SET reminders_on = ? WHERE id = ?", (int(on), g.user["id"]))
        return jsonify(reminders_on=on)

    @app.get("/api/customers/<customer_id>/reliability")
    def customer_reliability(customer_id):
        """R-PRIV-03: barbers see any customer's record; a customer sees only their own."""
        user = current_user()
        if not user:
            return jsonify(error="Sign in first."), 401
        if user["role"] != "barber" and user["id"] != customer_id:
            return jsonify(error="Access denied."), 403
        return jsonify(reliability=feedback.reliability(conn(), customer_id))

    # ---------- barber side (M1, M2, M3, S5) ----------
    @app.get("/api/barber/dashboard")
    @requires("barber")
    def dashboard():
        c = conn()
        data = barbers.dashboard(c, g.user["barber_id"])
        data["notes"] = feedback.notes_for_barber(c, g.user["barber_id"])
        data["reviews"] = feedback.public_reviews(c, barber_id=g.user["barber_id"])
        return jsonify(data)

    @app.patch("/api/barber/profile")
    @requires("barber")
    def update_profile():
        return jsonify(profile=barbers.update_profile(conn(), g.user["barber_id"], request.get_json(silent=True) or {}))

    @app.get("/api/barber/slots")
    @requires("barber")
    def my_slots():
        return jsonify(slots=barbers.slots_for(conn(), g.user["barber_id"]))

    @app.post("/api/barber/slots")
    @requires("barber")
    def add_slot():
        body = request.get_json(silent=True) or {}
        barbers.add_slot(conn(), g.user["barber_id"], body.get("start"), body.get("minutes"))
        return jsonify(ok=True)

    @app.delete("/api/barber/slots/<int:slot_id>")
    @requires("barber")
    def remove_slot(slot_id):
        barbers.remove_slot(conn(), g.user["barber_id"], slot_id)
        return jsonify(ok=True)

    @app.post("/api/barber/posts")
    @requires("barber")
    def upload_posts():
        source = request.form.get("source", "upload")
        if source not in ("upload", "instagram"):
            return jsonify(error="Unknown source."), 400
        files = request.files.getlist("photos")
        if not files or len(files) > MAX_UPLOAD_FILES:
            return jsonify(error=f"Choose 1 to {MAX_UPLOAD_FILES} photos."), 400
        items = []
        for f in files:
            if f.mimetype not in ALLOWED_IMAGE_TYPES - {"image/heic", "image/heif"}:
                return jsonify(error="Upload JPG, PNG or WEBP photos."), 400
            data = f.read()
            if len(data) > MAX_IMAGE_BYTES:
                return jsonify(error=f"{f.filename} is over 8 MB."), 400
            items.append((data, f.mimetype))
        posts = barbers.add_posts(conn(), g.user["barber_id"], items, source, request.form.get("caption"))
        return jsonify(posts=posts)

    @app.patch("/api/barber/posts/<post_id>")
    @requires("barber")
    def edit_post(post_id):
        body = request.get_json(silent=True) or {}
        post = barbers.update_post(conn(), g.user["barber_id"], post_id, body.get("tags") or {},
                                   bool(body.get("approve")))
        return jsonify(post=post)

    @app.delete("/api/barber/posts/<post_id>")
    @requires("barber")
    def remove_post(post_id):
        barbers.delete_post(conn(), g.user["barber_id"], post_id)
        return jsonify(ok=True)

    @app.post("/api/bookings/<booking_id>/attendance")
    @requires("barber")
    def attendance(booking_id):
        body = request.get_json(silent=True) or {}
        feedback.record_attendance(conn(), g.user["barber_id"], booking_id, body.get("showed"), body.get("on_time"))
        return jsonify(ok=True)

    @app.get("/api/barber/bookings.csv")
    @requires("barber")
    def bookings_csv():
        return Response(barbers.bookings_csv(conn(), g.user["barber_id"]), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=bookings.csv"})

    return app


def _reminder_worker(db_path):
    """Deliver due reminders every 30 s and keep two weeks of sample availability."""
    last_day = None
    while True:
        try:
            c = db.connect(db_path)
            booking.deliver_due(c)
            today = clock.now().date()
            if today != last_day:
                db.ensure_availability(c)
                last_day = today
            c.close()
        except Exception:  # keep the worker alive; the next pass retries
            log.exception("reminder worker")
        time.sleep(REMINDER_EVERY_S)


def _lan_address():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; this only picks the outgoing interface
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


if __name__ == "__main__":
    app = create_app()
    port = int(os.environ.get("PORT", 5001))
    # HOST=0.0.0.0 lets phones on the same Wi-Fi open the demo (e.g. sharks uploading their own photo).
    # Anyone on that network can then reach the app, so only use it for the demo.
    host = os.environ.get("HOST", "127.0.0.1")
    if host == "0.0.0.0" and _lan_address():
        log.info("Phones on this Wi-Fi can open http://%s:%d", _lan_address(), port)
    app.run(host=host, port=port, debug=os.environ.get("FLASK_DEBUG") == "1", threaded=True)
