"""AI suggestions, always labeled as suggestions and always skippable (R-UX-01).

guard()        declines requests to infer race, ethnicity, gender or age, or to rate looks,
               before anything is sent to the model (R-ETH-01, R-ETH-02)
scan()         M4 Haircut scan: face and hair photo -> up to 3 suggested cuts. The photo is held in
               memory only (R-PRIV-01); unusable or low-confidence photos get a retake request (R-PHOTO-01)
next_cut()     M10: after a booking, suggest one post as a next cut. If Gemini is off or fails, show nothing.
"""
import re

from matcher import FIELDS, gemini
from matcher.score import score_haircut

from . import search, trace

SCAN_CONFIDENCE_MIN = 0.6
CLARIFY_OPTIONS = [
    {"label": "Low taper, textured top", "fade": "Low taper", "style": "Textured top"},
    {"label": "Mid skin fade, comb over", "fade": "Mid skin fade", "style": "Comb over"},
    {"label": "High skin fade, waves", "fade": "High skin fade", "style": "Wave cut"},
    {"label": "No fade, medium messy top", "fade": "No fade, tight sides", "style": "Medium messy top"},
]

_IDENTITY = re.compile(
    r"\b(race|racial|ethnic\w*|my people|nationality|skin (colou?r|tone)|"
    r"am i (black|white|asian|latin[oax]?|hispanic|indian|arab)|(what|which|my) gender|male or female|"
    r"how old (am i|do i look))\b", re.I)
_LOOKS = re.compile(
    r"\b(attractive\w*|good[- ]looking|ugly|hot enough|handsome|pretty enough|rate (my|me)|"
    r"how do i look|am i (cute|hot|ugly))\b", re.I)

DECLINE = ("We match on hair texture and style only. We don't guess race, ethnicity, gender or age, and we "
           "don't rate looks. You can pick your hair texture and tick “Only show work on my hair type” instead.")


def guard(text):
    """Return a decline message if the text asks for identity inference or a looks rating."""
    if text and (_IDENTITY.search(text) or _LOOKS.search(text)):
        trace.event("guard", declined=True)
        return DECLINE
    return None


def clarify():
    """RT-AMB-01: a vague request gets a question with style options, not random results."""
    return {"clarify": True, "question": "What kind of cut do you have in mind? Pick one to start, "
                                         "or describe the fade and the top.", "options": CLARIFY_OPTIONS}


def scan(image_bytes, mime, note=None):
    declined = guard(note)
    if declined:
        return {"ok": False, "declined": True, "message": DECLINE, "suggestions": []}
    if not gemini.is_configured():
        return {"ok": False, "message": "The haircut scan needs a Gemini API key. You can skip it and describe "
                                        "your cut or browse instead.", "suggestions": []}
    try:
        r = gemini.scan_face(image_bytes, mime, note)
    except gemini.GeminiError as e:
        trace.event("scan", fallback_used=True, error=str(e)[:200])
        return {"ok": False, "message": "The scan isn't available right now. Skip it and describe your cut or "
                                        "browse instead.", "suggestions": []}
    if not r["usable"] or r["confidence"] < SCAN_CONFIDENCE_MIN or not r["suggestions"]:
        trace.event("scan", usable=False, confidence=r["confidence"])
        return {"ok": False, "retake": True, "suggestions": [],
                "message": (r["issue"] or "We couldn't see your face and hair clearly.")
                + " Try a well-lit photo facing the camera, or skip the scan."}
    trace.event("scan", usable=True, suggestions=len(r["suggestions"]))
    return {"ok": True, "label": "Suggestions", "suggestions": r["suggestions"]}


def next_cut(conn, booking):
    """M10. Cached per booking; None when there is nothing to suggest or the customer dismissed it."""
    cached = conn.execute("SELECT * FROM next_cuts WHERE booking_id = ?", (booking["id"],)).fetchone()
    if cached:
        if cached["dismissed"] or not cached["post_id"]:
            return None
        return _suggestion(conn, cached["post_id"], cached["reason"])
    if not gemini.is_configured():
        return None  # fallback for M10 is to show nothing
    idx = search.get_index(conn)
    booked = search.features_of(booking["post_id"])
    if booked is None:
        return None
    scored = []
    for post, feats in zip(idx["posts"], idx["feats"]):
        if post["id"] == booking["post_id"]:
            continue
        s, _ = score_haircut(booked, feats)
        same_barber = post["barber_id"] == booking["barber_id"]
        if same_barber or s >= 0.6:
            scored.append((s + (0.2 if same_barber else 0), post))
    candidates = [dict(p, barber_name=p["barber"] or p["shop"]) for _, p in sorted(scored, key=lambda x: -x[0])[:8]]
    if not candidates:
        return None
    history = [dict(r) for r in conn.execute(
        "SELECT p.fade, p.style, p.texture, p.lineup, p.beard FROM bookings k JOIN posts p ON p.id = k.post_id"
        " WHERE k.customer_id = ? AND k.status IN ('confirmed', 'completed') ORDER BY k.start DESC LIMIT 5",
        (booking["customer_id"],))]
    try:
        pick = gemini.pick_next_cut(history, candidates)
    except gemini.GeminiError as e:
        trace.event("next_cut", fallback_used=True, error=str(e)[:200])
        return None
    ids = {c["id"] for c in candidates}
    post_id = pick["post_id"] if pick["post_id"] in ids else None  # never trust an id outside the list
    conn.execute("INSERT OR REPLACE INTO next_cuts (booking_id, post_id, reason) VALUES (?,?,?)",
                 (booking["id"], post_id, pick["reason"] if post_id else None))
    trace.event("next_cut", booking_id=booking["id"], suggested=bool(post_id))
    return _suggestion(conn, post_id, pick["reason"]) if post_id else None


def dismiss_next_cut(conn, booking_id):
    conn.execute("INSERT INTO next_cuts (booking_id, dismissed) VALUES (?, 1)"
                 " ON CONFLICT (booking_id) DO UPDATE SET dismissed = 1", (booking_id,))


def _suggestion(conn, post_id, reason):
    r = conn.execute("SELECT p.*, b.shop, b.barber, b.price FROM posts p JOIN barbers b ON b.id = p.barber_id"
                     " WHERE p.id = ? AND p.status = 'live'", (post_id,)).fetchone()
    if not r:
        return None
    return {"label": "Suggestion", "post": {k: r[k] for k in ("id", "barber_id", "shop", "barber", "price",
                                                               "photo_url", *FIELDS)},
            "reason": reason}
