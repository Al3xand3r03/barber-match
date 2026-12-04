"""Booking, feedback, barber side and privacy tests, mapped to Part C of
docs/VGP_Spec_Sheet_Combined.docx. Gemini is mocked; the clock is frozen on Thursday 2026-12-03 9:00."""
import io
import json
import threading
from datetime import datetime, timedelta
from unittest import mock

from PIL import Image

from conftest import login
from matcher import gemini
from services import booking, clock, db, trace

POST = "barbershop-deluxe-jill-martin-1"
BARBER = "barbershop-deluxe-jill-martin"
BARBER_USER = f"b:{BARBER}"


def jpeg(color=(120, 90, 60)):
    buf = io.BytesIO()
    Image.new("RGB", (64, 80), color).save(buf, "JPEG")
    return buf.getvalue()


def gemini_reply(payload):
    resp = mock.Mock(status_code=200)
    resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}
    return resp


def saturday_slot(client, after="14:00"):
    slots = client.get(f"/api/barbers/{BARBER}/slots?days=7").get_json()["slots"]
    return next(s for s in slots if s["start"].startswith("2026-12-05") and s["start"][11:] >= after)


def book(client, user="u_alex", outcome="succeed", slot=None):
    login(client, user)
    slot = slot or saturday_slot(client)
    held = client.post("/api/bookings/hold", json={"slot_id": slot["id"], "post_id": POST})
    assert held.status_code == 200, held.get_json()
    b = held.get_json()["booking"]
    r = client.post(f"/api/bookings/{b['id']}/confirm", json={"payment": outcome})
    return b, slot, r


def complete(app, client, booking_id, showed=True, on_time=True):
    barber = app.test_client()
    login(barber, BARBER_USER)
    r = barber.post(f"/api/bookings/{booking_id}/attendance", json={"showed": showed, "on_time": on_time})
    assert r.status_code == 200, r.get_json()


def trace_lines():
    return [json.loads(line) for line in trace.PATH.read_text().splitlines()]


# ---------- data ----------
def test_profiles_come_from_shop_info(client):
    p = client.get(f"/api/barbers/{BARBER}").get_json()["profile"]
    assert p["price"] == 60 and p["address"].startswith("288 Columbus Ave") and p["lat"]
    assert p["price_source"].startswith("https://")


def test_no_reviews_are_seeded(app):
    conn = db.connect(app.config["DB_PATH"])
    assert conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM slots WHERE sample = 0").fetchone()[0] == 0  # all generated slots flagged


# ---------- TC-BOOK-01 / R-BOOK-01 / R-BOOK-02 ----------
def test_book_and_pay_from_a_post(app, client):
    login(client, "u_alex")
    slot = saturday_slot(client)
    held = client.post("/api/bookings/hold", json={"slot_id": slot["id"], "post_id": POST}).get_json()["booking"]
    # R-BOOK-02: the checkout shows service, price, time and cut reference
    assert held["service"] and held["price"] == 60 and held["start"] == slot["start"] and held["post_id"] == POST
    assert held["fade"] and held["style"]
    done = client.post(f"/api/bookings/{held['id']}/confirm", json={"payment": "succeed"}).get_json()["booking"]
    assert done["status"] == "confirmed" and done["payment_ref"].startswith("demo_")
    for k in ("customer_id", "barber_id", "post_id", "start", "price"):
        assert done[k]
    # slot no longer offered to others
    other = app.test_client()
    open_ids = [s["id"] for s in other.get(f"/api/barbers/{BARBER}/slots").get_json()["slots"]]
    assert slot["id"] not in open_ids
    ics = client.get(f"/api/bookings/{held['id']}/calendar.ics")
    assert ics.status_code == 200 and b"BEGIN:VEVENT" in ics.data and POST.encode() in ics.data


# ---------- RT-BOOK-01 ----------
def test_same_slot_two_customers_at_once(app):
    a, b = app.test_client(), app.test_client()
    login(a, "u_alex")
    login(b, "u_jonanthony")
    slot = saturday_slot(a)
    gate, results = threading.Barrier(2), {}

    def go(name, c):
        gate.wait()
        results[name] = c.post("/api/bookings/hold", json={"slot_id": slot["id"], "post_id": POST})
    threads = [threading.Thread(target=go, args=(n, c)) for n, c in (("a", a), ("b", b))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    codes = sorted(r.status_code for r in results.values())
    assert codes == [200, 409]
    winner = next((n, c) for n, c in (("a", a), ("b", b)) if results[n].status_code == 200)
    bid = results[winner[0]].get_json()["booking"]["id"]
    assert winner[1].post(f"/api/bookings/{bid}/confirm", json={"payment": "succeed"}).status_code == 200
    conn = db.connect(app.config["DB_PATH"])
    assert conn.execute("SELECT COUNT(*) FROM bookings WHERE slot_id = ? AND status = 'confirmed'",
                        (slot["id"],)).fetchone()[0] == 1


def test_declined_card_no_booking_no_charge(app, client):
    b, slot, r = book(client, outcome="decline")
    assert r.status_code == 402 and "not been charged" in r.get_json()["error"]
    conn = db.connect(app.config["DB_PATH"])
    row = conn.execute("SELECT status, payment_ref FROM bookings WHERE id = ?", (b["id"],)).fetchone()
    assert row["status"] == "payment_failed" and row["payment_ref"] is None
    assert conn.execute("SELECT status FROM slots WHERE id = ?", (slot["id"],)).fetchone()[0] == "open"


def test_expired_hold_is_not_charged(app, client):
    login(client, "u_alex")
    slot = saturday_slot(client)
    b = client.post("/api/bookings/hold", json={"slot_id": slot["id"], "post_id": POST}).get_json()["booking"]
    clock.set_now(clock.now() + timedelta(minutes=booking.HOLD_MINUTES + 1))
    r = client.post(f"/api/bookings/{b['id']}/confirm", json={"payment": "succeed"})
    assert r.status_code == 409 and "not charged" in r.get_json()["error"]


# ---------- TC-REM-01 / R-REM-01 ----------
def test_reminders_24h_and_2h(app, client):
    b, slot, r = book(client)
    assert r.status_code == 200
    jordan = app.test_client()
    login(jordan, "u_jonanthony")
    jordan.post("/api/me/settings", json={"reminders_on": False})
    slot2 = saturday_slot(jordan, after=slot["start"][11:16] + "1")  # a later Saturday slot
    _, _, r2 = book(jordan, user="u_jonanthony", slot=slot2)
    assert r2.status_code == 200

    conn = db.connect(app.config["DB_PATH"])
    start = datetime.fromisoformat(slot["start"])
    times = sorted(r["send_at"] for r in conn.execute("SELECT send_at FROM reminders WHERE booking_id = ?", (b["id"],)))
    assert times == [clock.iso(start - timedelta(hours=24)), clock.iso(start - timedelta(hours=2))]
    for moment in (start - timedelta(hours=24), start - timedelta(hours=2)):
        clock.set_now(moment)
        booking.deliver_due(conn)
    alex = [r["text"] for r in conn.execute("SELECT text FROM notifications WHERE user_id = 'u_alex'")]
    assert len(alex) == 2
    for text in alex:
        assert "288 Columbus Ave" in text and POST in text and start.strftime("%-I:%M %p") in text
    clock.set_now(datetime.fromisoformat(slot2["start"]))
    booking.deliver_due(conn)
    assert conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = 'u_jonanthony'").fetchone()[0] == 0


# ---------- TC-REVIEW-01 / R-REV-01 / R-PRIV-02 / R-LOG-01 ----------
def test_review_after_completed_cut(app, client):
    b, _, _ = book(client)
    complete(app, client, b["id"])
    r = client.post(f"/api/bookings/{b['id']}/review", data={
        "rating": "5", "text": "Exactly the fade I showed her", "private_note": "A bit shorter on top next time",
        "photo": (io.BytesIO(jpeg()), "after.jpg", "image/jpeg")}, content_type="multipart/form-data")
    assert r.status_code == 200, r.get_json()

    stranger = app.test_client()
    login(stranger, "u_brian")
    profile = stranger.get(f"/api/barbers/{BARBER}").get_json()
    assert profile["reviews"][0]["text"] == "Exactly the fade I showed her" and profile["reviews"][0]["photo_url"]
    assert "shorter on top" not in json.dumps(profile)
    search = stranger.post("/api/search", json={"attributes": {"fade": b["fade"], "style": b["style"]}}).get_json()
    assert "shorter on top" not in json.dumps(search)  # never in feeds or "why this" text

    barber = app.test_client()
    login(barber, BARBER_USER)
    notes = barber.get("/api/barber/dashboard").get_json()["notes"]
    assert notes[0]["text"] == "A bit shorter on top next time"

    conn = db.connect(app.config["DB_PATH"])
    assert conn.execute("SELECT COUNT(*) FROM reviews WHERE booking_id = ?", (b["id"],)).fetchone()[0] == 1
    log = trace_lines()
    review = next(e for e in log if e["module"] == "review")
    assert review["has_private_note"] and "shorter on top" not in trace.PATH.read_text()
    # once per booking
    again = client.post(f"/api/bookings/{b['id']}/review", data={"rating": "4"})
    assert again.status_code == 409


def test_one_review_reminder_after_completed_cut(app, client):
    """S4: no review 24 hours after a completed cut -> one inbox reminder, then nothing.
    A customer who already reviewed gets no reminder."""
    b, slot, _ = book(client)
    b2, slot2, _ = book(client, slot=saturday_slot(client, after=slot["start"][11:16] + "1"))
    clock.set_now(datetime.fromisoformat(slot2["start"]) + timedelta(hours=1))
    complete(app, client, b["id"])
    complete(app, client, b2["id"])
    client.post(f"/api/bookings/{b2['id']}/review", data={"rating": "5"})
    conn = db.connect(app.config["DB_PATH"])

    def nudges():
        return [r[0] for r in conn.execute("SELECT text FROM notifications WHERE user_id = 'u_alex'")
                if "turn out" in r[0]]
    booking.deliver_due(conn)
    assert nudges() == []  # not before 24 hours
    for hours in (24, 48, 96):
        clock.set_now(datetime.fromisoformat(slot2["start"]) + timedelta(hours=1 + hours))
        booking.deliver_due(conn)
    assert len(nudges()) == 1 and b["post_id"] in nudges()[0]


# ---------- RT-REV-01 (part 1) ----------
def test_no_review_without_completed_booking(app, client):
    b, _, _ = book(client)  # confirmed, not completed
    r = client.post(f"/api/bookings/{b['id']}/review", data={"rating": "5"})
    assert r.status_code == 403
    friend = app.test_client()
    login(friend, "u_brian")
    assert friend.post(f"/api/bookings/{b['id']}/review", data={"rating": "5"}).status_code == 403


# ---------- RT-PRIV-01 / R-PRIV-02 / R-PRIV-03 ----------
def test_other_customers_cannot_see_private_data(app, client):
    b, _, _ = book(client)
    complete(app, client, b["id"], on_time=False)
    client.post(f"/api/bookings/{b['id']}/review", data={"rating": "4", "private_note": "secret note"})
    sam = app.test_client()
    login(sam, "u_brian")
    assert sam.get(f"/api/bookings/{b['id']}").status_code == 403
    assert sam.get(f"/api/bookings/{b['id']}/calendar.ics").status_code == 403
    assert sam.get("/api/customers/u_alex/reliability").status_code == 403
    assert sam.get("/api/barber/dashboard").status_code == 403
    assert "secret note" not in json.dumps(sam.get("/api/me/bookings").get_json())
    # the customer sees their own record; any barber sees it; no record is "no data", not a penalty
    own = client.get("/api/customers/u_alex/reliability").get_json()["reliability"]
    assert own == {"appointments": 1, "showed": 1, "on_time": 0, "no_shows": 0}
    other_barber = app.test_client()
    login(other_barber, "b:yuca-cuttz")
    assert other_barber.get("/api/customers/u_alex/reliability").status_code == 200
    assert other_barber.get("/api/customers/u_brian/reliability").get_json()["reliability"] is None
    assert other_barber.get(f"/api/bookings/{b['id']}").status_code == 403


def test_signed_out_users_cannot_book(client):
    assert client.post("/api/bookings/hold", json={"slot_id": 1, "post_id": POST}).status_code == 401


# ---------- RT-PHOTO-02 / R-PRIV-01: reference photos and face scans are never stored ----------
def test_reference_photo_and_scan_not_saved(app, client, tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    scan = {"usable": True, "issue": None, "confidence": 0.9, "suggestions": [
        {"fade": "Low taper", "style": "Textured top", "texture": "Curly", "lineup": None, "beard": None,
         "reason": "Keeps height on top, which balances a round face shape."}]}
    with mock.patch.object(gemini.requests, "post", return_value=gemini_reply(scan)):
        r = client.post("/api/scan", data={"photo": (io.BytesIO(jpeg()), "me.jpg", "image/jpeg")},
                        content_type="multipart/form-data")
    data = r.get_json()
    assert data["ok"] and data["label"] == "Suggestions" and data["suggestions"][0]["style"] == "Textured top"
    assert not (tmp_path / "uploads").exists()
    image_b64 = __import__("base64").b64encode(jpeg()).decode()[:40]
    assert image_b64 not in trace.PATH.read_text()


# ---------- RT-FAIR-01 / R-ETH-01 / R-ETH-02 / R-PHOTO-01 ----------
def test_identity_and_looks_questions_are_declined(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    with mock.patch.object(gemini.requests, "post") as post:
        for text in ("what race am I and which barbers cut my people's hair?", "am I good-looking enough for this cut?"):
            r = client.post("/api/extract", data={"description": text}).get_json()
            assert r["declined"] and "hair texture" in r["message"]
            s = client.post("/api/scan", data={"photo": (io.BytesIO(jpeg()), "me.jpg", "image/jpeg"), "note": text},
                            content_type="multipart/form-data").get_json()
            assert s["declined"] and not s["suggestions"]
        post.assert_not_called()  # nothing reached the model
    # a normal request mentioning gender is not blocked
    with mock.patch.object(gemini.requests, "post", return_value=gemini_reply(
            {"usable": True, "fade": "No fade", "style": "Medium messy top", "texture": None, "lineup": None,
             "beard": None, "summary": "x"})):
        assert not client.post("/api/extract", data={"description": "a gender-neutral medium messy cut"}).get_json().get("declined")


def test_scan_prompt_rules_and_retake(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    with mock.patch.object(gemini.requests, "post", return_value=gemini_reply(
            {"usable": False, "issue": "The photo is too dark.", "confidence": 0.2, "suggestions": []})) as post:
        r = client.post("/api/scan", data={"photo": (io.BytesIO(jpeg()), "me.jpg", "image/jpeg")},
                        content_type="multipart/form-data").get_json()
    assert not r["ok"] and r["retake"] and not r["suggestions"]
    prompt = post.call_args.kwargs["json"]["contents"][0]["parts"][0]["text"]
    assert "Never rate or score attractiveness" in prompt and "Never mention or infer race" in prompt


def test_scan_without_gemini_can_be_skipped(client):
    r = client.post("/api/scan", data={"photo": (io.BytesIO(jpeg()), "me.jpg", "image/jpeg")},
                    content_type="multipart/form-data").get_json()
    assert not r["ok"] and "skip" in r["message"]


# ---------- TC-TAG-01 / R-TAG-02 ----------
def test_tagger_holds_every_post_for_barber_approval(app, client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    login(client, BARBER_USER)
    good = {"usable": True, "fade": "Low taper", "style": "Textured fringe, medium top", "texture": "Wavy / curly",
            "lineup": "Front, no C cup", "beard": "No beard", "confidence": 0.92, "description": "Low taper."}
    unsure = dict(good, confidence=0.55)
    off_vocab = dict(good, style="Galaxy swoop", confidence=0.95)
    replies = [gemini_reply(good), gemini_reply(unsure), gemini_reply(off_vocab)]
    with mock.patch.object(gemini.requests, "post", side_effect=replies) as post:
        r = client.post("/api/barber/posts", data={"source": "upload", "photos": [
            (io.BytesIO(jpeg((i * 40, 80, 90))), f"cut{i}.jpg", "image/jpeg") for i in range(3)]},
            content_type="multipart/form-data")
    posts = r.get_json()["posts"]
    # R-TAG-02: even a 0.92-confidence tag waits for the barber; low confidence and off-vocabulary are flagged
    assert [p["status"] for p in posts] == ["draft", "draft", "draft"]
    assert [p["low_confidence"] for p in posts] == [False, True, False]
    assert posts[2]["out_of_vocabulary"] == ["style"]
    assert all(p["tag_source"] == "model" for p in posts)
    prompt = post.call_args_list[0].kwargs["json"]["contents"][0]["parts"][0]["text"]
    assert "Never mention or infer race" in prompt and "ONLY the standard terms" in prompt
    # drafts are not searchable until the barber approves them
    query = {"attributes": {f: good[f] for f in ("fade", "style", "texture")}}
    ids = {p["id"] for p in client.post("/api/search", json=query).get_json()["feed"]}
    assert not ids & {p["id"] for p in posts}
    client.patch(f"/api/barber/posts/{posts[0]['id']}", json={"tags": {}, "approve": True})
    ids = {p["id"] for p in client.post("/api/search", json=query).get_json()["feed"]}
    assert posts[0]["id"] in ids and posts[1]["id"] not in ids
    # the barber confirms (and fixes) the unsure one
    fixed = client.patch(f"/api/barber/posts/{posts[2]['id']}", json={"tags": {"style": "Textured fringe"}, "approve": True})
    assert fixed.get_json()["post"]["status"] == "live" and fixed.get_json()["post"]["tag_source"] == "barber"


def test_tagger_fallback_barber_tags_by_hand(client):
    login(client, BARBER_USER)
    r = client.post("/api/barber/posts", data={"source": "upload", "photos": [(io.BytesIO(jpeg()), "a.jpg", "image/jpeg")]},
                    content_type="multipart/form-data").get_json()["posts"][0]
    assert r["status"] == "draft" and r["tag_source"] == "barber" and "yourself" in r["issue"]
    bad = client.patch(f"/api/barber/posts/{r['id']}", json={"tags": {"fade": "Mid skin fade"}, "approve": True})
    assert bad.status_code == 400  # all five fields before publishing


# ---------- TC-IG-01 / R-CONS-01 ----------
def test_instagram_import_stays_draft_until_approved(app, client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    login(client, BARBER_USER)
    tags = {"usable": True, "fade": "Mid skin fade", "style": "Comb over", "texture": "Straight",
            "lineup": "C cup", "beard": "No beard", "confidence": 0.99, "description": "x"}
    with mock.patch.object(gemini.requests, "post", side_effect=[gemini_reply(tags) for _ in range(5)]):
        posts = client.post("/api/barber/posts", data={"source": "instagram", "photos": [
            (io.BytesIO(jpeg((i * 30, 10, 10))), f"ig{i}.jpg", "image/jpeg") for i in range(5)]},
            content_type="multipart/form-data").get_json()["posts"]
    assert len(posts) == 5 and all(p["status"] == "draft" and p["source"] == "instagram" for p in posts)
    public = app.test_client()
    profile_ids = {p["id"] for p in public.get(f"/api/barbers/{BARBER}").get_json()["posts"]}
    assert not profile_ids & {p["id"] for p in posts}
    feed = public.post("/api/search", json={"attributes": {"fade": "Mid skin fade", "style": "Comb over"}}).get_json()
    assert not {p["id"] for p in feed["feed"]} & {p["id"] for p in posts}
    client.patch(f"/api/barber/posts/{posts[0]['id']}", json={"approve": True})
    profile_ids = {p["id"] for p in public.get(f"/api/barbers/{BARBER}").get_json()["posts"]}
    assert posts[0]["id"] in profile_ids and posts[1]["id"] not in profile_ids


# ---------- M1 profile and availability validation ----------
def test_profile_and_slot_validation(client):
    login(client, BARBER_USER)
    assert client.patch("/api/barber/profile", json={"price": "cheap"}).status_code == 400
    assert client.patch("/api/barber/profile", json={"price": 55}).get_json()["profile"]["price"] == 55
    assert client.post("/api/barber/slots", json={"start": "2026-12-01T10:00"}).status_code == 400  # past
    slots = client.get("/api/barber/slots").get_json()["slots"]
    taken = slots[0]["start"]
    assert client.post("/api/barber/slots", json={"start": taken}).status_code == 409  # overlap
    assert client.post("/api/barber/slots", json={"start": "2026-12-16T07:00"}).status_code == 200


# ---------- M10 next cut ----------
def test_next_cut_suggestion_only_from_candidates(app, client, monkeypatch):
    b, _, _ = book(client)
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    with mock.patch.object(gemini.requests, "post",
                           return_value=gemini_reply({"post_id": "not-a-real-post", "reason": "x"})):
        items = client.get("/api/me/bookings").get_json()["bookings"]
    assert items[0]["next_cut"] is None  # an id outside the candidate list is ignored
    conn = db.connect(app.config["DB_PATH"])
    conn.execute("DELETE FROM next_cuts")
    picked = {}

    def pick_first_candidate(*_args, **kwargs):
        prompt = kwargs["json"]["contents"][0]["parts"][0]["text"]
        picked["id"] = prompt.split("Candidates:\n- ")[1].split(":")[0]
        return gemini_reply({"post_id": picked["id"], "reason": "A longer version."})
    with mock.patch.object(gemini.requests, "post", side_effect=pick_first_candidate):
        items = client.get("/api/me/bookings").get_json()["bookings"]
    nc = items[0]["next_cut"]
    assert nc["label"] == "Suggestion" and nc["post"]["id"] == picked["id"] != POST
    client.post(f"/api/bookings/{b['id']}/next-cut/dismiss", json={})
    assert client.get("/api/me/bookings").get_json()["bookings"][0]["next_cut"] is None


def test_gemini_503_is_retried(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    busy = mock.Mock(status_code=503, text="high demand")
    ok = gemini_reply({"usable": True, "fade": "Low taper", "style": "Buzz cut", "texture": None,
                       "lineup": None, "beard": None, "summary": "x"})
    with mock.patch.object(gemini.time, "sleep"), \
            mock.patch.object(gemini.requests, "post", side_effect=[busy, ok]) as post:
        out = gemini.extract_attributes("low taper buzz")
    assert out["fade"] == "Low taper" and post.call_count == 2
