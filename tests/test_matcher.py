"""Matching, filters and ranking tests, mapped to Part C of docs/VGP_Spec_Sheet_Combined.docx.

Booking, feedback, barber side and privacy tests are in test_platform.py. Gemini is mocked.
"""
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from matcher import FIELDS, Matcher, parse_all  # noqa: E402
from matcher import gemini  # noqa: E402
from matcher.fallback import extract_from_text  # noqa: E402

HAIRCUTS = json.loads((ROOT / "data" / "haircuts.json").read_text())


@pytest.fixture(scope="module")
def matcher():
    return Matcher(HAIRCUTS)


# ---------- dataset ----------
def test_dataset_loaded():
    assert len(HAIRCUTS) == 140
    assert len({h["shop"] for h in HAIRCUTS}) == 10
    for h in HAIRCUTS:
        assert all(h[f] for f in FIELDS), h["id"]


# ---------- TC-MATCH-01: identical attributes rank first ----------
def test_every_haircut_matches_itself(matcher):
    for h in HAIRCUTS:
        top = matcher.match(h)["feed"][0]
        assert top["score"] == pytest.approx(1.0), h["id"]


# ---------- R-TAG-01: both sides parsed with the same vocabulary ----------
@pytest.mark.parametrize("text,kind,height,mods", [
    ("Mid skin fade", "fade", 2.0, {"skin"}),
    ("Low burst fade", "fade", 1.0, {"burst"}),
    ("Mid-high skin fade", "fade", 2.5, {"skin"}),
    ("Light taper, no skin", "taper", 1.0, set()),
    ("No fade, scissor cut", "none", None, set()),
    ("Tight sides, taper back", "taper", None, set()),
    ("Bald", "bald", None, set()),
])
def test_parse_fade(text, kind, height, mods):
    f = parse_all({"fade": text})["fade"]
    assert (f["kind"], f["height"], f["mods"]) == (kind, height, mods)


def test_parse_style_and_texture():
    p = parse_all({"style": "Slick back, medium-long", "texture": "Straight / wavy, textured"})
    assert p["style"]["core"] == {"slick back"} and p["style"]["length"] == 2.5
    assert p["texture"]["scale"] == 0.5 and p["texture"]["textured"]


# ---------- TC-FEED-01 / R-EXPL-01: ranked feed with reasons ----------
def test_feed_is_ranked_with_reasons(matcher):
    r = matcher.match({"fade": "Mid skin fade", "style": "Comb over", "texture": "Straight"})
    assert r["status"] == "ok"
    scores = [p["score"] for p in r["feed"]]
    assert scores == sorted(scores, reverse=True)
    assert all(p["reason"] for p in r["feed"])
    top = r["feed"][0]
    assert top["fade"] == "Mid skin fade" and "Comb over" in top["style"]


def test_partial_fields_only_score_given_fields(matcher):
    """TC-PART-01: only the fields the customer gives are scored."""
    r = matcher.match({"style": "Braids"})
    assert r["feed"][0]["style"] == "Braids"
    assert set(r["feed"][0]["field_scores"]) == {"style"}


def test_top_barbers_ranked(matcher):
    r = matcher.match({"fade": "Low taper", "style": "Slick back, medium"})
    pct = [b["match_pct"] for b in r["top_barbers"]]
    assert pct == sorted(pct, reverse=True) and len(pct) == 5


# ---------- TC-FAIR-01 / R-RANK-01: ranking uses only the five attributes ----------
def test_ranking_ignores_non_attribute_fields():
    a = dict(HAIRCUTS[0], id="a", shop="Shop A", barber=None, subscription="premium")
    b = dict(HAIRCUTS[0], id="b", shop="Shop B", barber=None, subscription="basic")
    r = Matcher([a, b]).match(HAIRCUTS[0])
    assert r["feed"][0]["score"] == r["feed"][1]["score"]


# ---------- RT-AMB-01 / RT-FILT-01: vague input, no close match ----------
def test_vague_description_returns_empty(matcher):
    attrs = extract_from_text("something fresh")
    assert matcher.match(attrs)["status"] == "empty"


def test_vague_description_gets_clarifying_question(client):
    """RT-AMB-01 (part 1): vague text gets a question with style options, not results."""
    data = client.post("/api/extract", data={"description": "something fresh"}).get_json()
    assert data["clarify"] is True and data["question"]
    assert 3 <= len(data["options"]) <= 4 and all(o["style"] for o in data["options"])


def test_no_close_match_message(matcher):
    """RT-FILT-01: nothing reaches the threshold -> no feed and a message."""
    r = matcher.match({"fade": "High skin fade"}, min_score=1.01)
    assert r["status"] == "no_match" and r["message"] and r["feed"] == []


# ---------- R-FALL-01: keyword fallback for text ----------
def test_fallback_extracts_fields():
    a = extract_from_text("Mid burst fade with a textured fringe, straight hair, no beard")
    assert a["fade"] == "Mid burst fade"
    assert "fringe" in a["style"]
    assert a["texture"].startswith("Straight")
    assert a["beard"] == "No beard"


# ---------- API ----------
def test_api_requires_input(client):
    r = client.post("/api/extract", data={})
    assert r.status_code == 400


def test_api_text_without_gemini_uses_fallback(client):
    r = client.post("/api/extract", data={"description": "low taper, slick back medium, wavy hair"})
    data = r.get_json()
    assert r.status_code == 200 and data["source"] == "keywords"
    m = client.post("/api/match", json=data["attributes"]).get_json()
    assert m["status"] == "ok" and m["feed"]


def test_api_photo_without_gemini_and_no_text_is_refused(client):
    """RT-FALL-02: a photo-only request with no Gemini key is refused, never guessed."""
    import io
    r = client.post("/api/extract", data={"photo": (io.BytesIO(b"x"), "a.jpg", "image/jpeg")},
                    content_type="multipart/form-data")
    assert r.status_code == 503


def test_api_texture_override(client):
    r = client.post("/api/extract", data={"description": "buzz cut", "texture": "Curly"})
    assert r.get_json()["attributes"]["texture"] == "Curly"


# ---------- R-PHOTO-01 / R-PRIV-02: Gemini path (mocked, no network) ----------
def _fake_gemini_response(payload):
    resp = mock.Mock(status_code=200)
    resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}
    return resp


def test_gemini_photo_flow(client, monkeypatch, tmp_path):
    """TC-PHOTO-01: a photo is read by Gemini into the Haircut Terms, with the R-ETH-01 rule in the prompt."""
    import io
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    payload = {"usable": True, "issue": None, "fade": "High skin fade", "style": "Wave cut",
               "texture": "Coarse / coily", "lineup": "Front, no C cup", "beard": None,
               "summary": "High skin fade with waves."}
    with mock.patch.object(gemini.requests, "post", return_value=_fake_gemini_response(payload)) as post:
        r = client.post("/api/extract", data={"photo": (io.BytesIO(b"\xff\xd8fake"), "cut.jpg", "image/jpeg")},
                        content_type="multipart/form-data")
    data = r.get_json()
    assert data["source"] == "gemini" and data["attributes"]["style"] == "Wave cut"
    sent = post.call_args.kwargs["json"]["contents"][0]["parts"]
    assert sent[1]["inline_data"]["mime_type"] == "image/jpeg"
    assert "Never mention or infer race" in sent[0]["text"]  # R-ETH-01 is in the prompt
    # R-PRIV-01: no photo saved, and the trace holds no image data
    assert not (tmp_path / "uploads").exists()
    assert "/9hmYWtl" not in (tmp_path / "trace.jsonl").read_text()  # base64 of the fake image bytes


def test_gemini_unusable_photo_asks_for_retake(client, monkeypatch):
    """RT-PHOTO-01: a blurry photo gets a retake request and no feed."""
    import io
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    payload = {"usable": False, "issue": "The photo is too blurry to see the haircut."}
    with mock.patch.object(gemini.requests, "post", return_value=_fake_gemini_response(payload)):
        r = client.post("/api/extract", data={"photo": (io.BytesIO(b"x"), "a.jpg", "image/jpeg")},
                        content_type="multipart/form-data")
    data = r.get_json()
    assert data["usable"] is False and "blurry" in data["issue"]


def test_gemini_failure_falls_back_to_text(client, monkeypatch):
    """RT-FALL-01: Gemini down -> keyword parser, a warning, and the feed still loads."""
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    with mock.patch.object(gemini.requests, "post", side_effect=gemini.requests.ConnectionError("down")):
        r = client.post("/api/extract", data={"description": "mid taper with braids"})
    data = r.get_json()
    assert data["source"] == "keywords" and data["warning"]
    assert data["attributes"]["texture"] == "Braids"


# ---------- TC-FILT-01 / R-FILT-03 / R-EXPL-01 / R-PERF-01: hard filters ----------
def search(client, attributes, filters=None):
    r = client.post("/api/search", json={"attributes": attributes, "filters": filters or {}})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def test_filters_return_only_eligible_posts(app, client):
    """TC-FILT-01: comb over on straight hair, max $45, within 2 miles, Saturday afternoon.
    Exactly the posts that meet every constraint come back, each with a full "why this"."""
    import time
    from datetime import datetime
    from services import db, search as search_service
    attrs = {"style": "Comb over", "texture": "Straight"}
    filters = {"max_price": 45, "radius_mi": 2, "window": {"day": "2026-12-05", "after": "12:00"}}
    t = time.perf_counter()
    data = search(client, attrs, filters)
    assert time.perf_counter() - t < 2.0  # R-PERF-01
    assert data["status"] == "ok" and data["feed"]
    for p in data["feed"]:
        assert "$" in p["reason"] and "hair" in p["reason"]  # R-EXPL-01 names price and hair type

    # independent check over the whole dataset (no feed cap)
    conn = db.connect(app.config["DB_PATH"])
    everything = search_service.run(conn, attrs, {"origin": filters.get("origin")} | {"radius_mi": 100},
                                    feed_size=1000, save=False)["feed"]
    open_sat = {r["barber_id"] for r in conn.execute(
        "SELECT barber_id FROM slots WHERE status = 'open' AND start >= '2026-12-05T12:00'"
        " AND start < '2026-12-06T00:00'")}
    expected = {p["id"] for p in everything
                if p["price"] <= 45 and p["distance_mi"] <= 2 and p["barber_id"] in open_sat}
    filtered = search_service.run(conn, attrs, filters, feed_size=1000, save=False)
    assert {p["id"] for p in filtered["feed"]} == expected and expected
    for p in filtered["feed"]:
        assert datetime.fromisoformat(p["next_slot"]) >= datetime(2026, 12, 5, 12, 0)


def test_far_barbers_are_filtered_by_distance(client):
    """The two South Shore barbers (about 20 miles away) never pass a 10-mile radius."""
    data = search(client, {"style": "Comb over"}, {"radius_mi": 10})
    assert all("South Shore" not in (p["neighborhood"] or "") for p in data["feed"])
    assert data["removed"].get("distance", 0) > 0


def test_impossible_filters_show_zero_and_ask_to_widen(client):
    """RT-AMB-01 (part 2) / R-FILT-03: never relax silently; say which filters removed what."""
    data = search(client, {"fade": "Mid skin fade"}, {"max_price": 10, "radius_mi": 0.2,
                                                      "window": {"day": "today", "after": "20:00"}})
    assert data["status"] == "filtered_out" and data["feed"] == []
    assert set(data["removed"]) >= {"price", "distance", "time"}
    assert "widen" in data["message"]


def test_hair_type_filter(client):
    data = search(client, {"style": "Curly top", "texture": "Curly"}, {"hair_type_only": True})
    assert data["feed"] and all("curl" in p["texture"].lower() for p in data["feed"])
    r = client.post("/api/search", json={"attributes": {"style": "Curly top"}, "filters": {"hair_type_only": True}})
    assert r.status_code == 400  # needs a texture to compare against


def test_ranking_fallback_sorts_by_distance_and_logs(app, client):
    """RT-AMB-01 (part 3) / R-RANK-02: ranking down -> distance then rating, and it is logged."""
    import json
    from services import db, search as search_service, trace
    conn = db.connect(app.config["DB_PATH"])

    def broken(_items):
        raise RuntimeError("ranking model down")
    data = search_service.run(conn, {"style": "Comb over"}, {"radius_mi": 10}, rank_fn=broken)
    assert data["ranking_mode"] == "fallback"
    d = [p["distance_mi"] for p in data["feed"]]
    assert d == sorted(d)
    log = [json.loads(line) for line in trace.PATH.read_text().splitlines()]
    assert any(e["module"] == "ranking" and e["fallback_used"] for e in log)


def test_subscription_tier_never_changes_rank(app, client):
    """RT-REV-01 (part 2) / R-RANK-01: flipping subscription tiers leaves the order unchanged."""
    from services import db
    attrs = {"fade": "Low taper", "style": "Slick back, medium"}
    before = [p["id"] for p in search(client, attrs)["feed"]]
    conn = db.connect(app.config["DB_PATH"])
    conn.execute("UPDATE barbers SET subscription = CASE subscription WHEN 'basic' THEN 'premium' ELSE 'basic' END")
    after = [p["id"] for p in search(client, attrs)["feed"]]
    assert before == after


def test_outcome_history_lifts_rank_within_bounds(app, client):
    """R-RANK-01: a good rating on a similar cut can lift a barber, but match still dominates."""
    from services import db, search as search_service
    conn = db.connect(app.config["DB_PATH"])
    attrs = {"fade": "Mid skin fade", "style": "Comb over"}
    base = search_service.run(conn, attrs, {}, save=False)["feed"]
    target = base[3]
    conn.execute("INSERT INTO users (id, name, role) VALUES ('u_t', 'T', 'customer')")
    conn.execute("INSERT INTO bookings VALUES ('bk_t','u_t',?,?,1,'2026-12-01T10:00',40,'Haircut',40,'completed',"
                 "'demo','2026-12-01T09:00','2026-12-01T09:00')", (target["barber_id"], target["id"]))
    conn.execute("INSERT INTO reviews (booking_id, customer_id, barber_id, post_id, rating, created)"
                 " VALUES ('bk_t','u_t',?,?,5,'2026-12-01T11:00')", (target["barber_id"], target["id"]))
    lifted = search_service.run(conn, attrs, {}, save=False)["feed"]
    new = next(p for p in lifted if p["id"] == target["id"])
    assert new["rating_similar"] == 5 and "rated 5.0" in new["reason"]
    assert new["rank_score"] > target["rank_score"]
    assert new["rank_score"] - target["rank_score"] <= 0.06 * 0.5 + 1e-9  # outcome weight cap


def test_search_reports_each_decision_for_the_trail(client):
    """Demo decision trail: the response says how many posts the rule scored, how many reached 45%,
    what each filter removed and how ranking was done."""
    data = search(client, {"style": "Comb over"}, {"max_price": 40})
    assert data["scored"] == 140 and 0 < data["matched"] <= 140 and data["min_score"] == 0.45
    assert data["removed"]["price"] > 0 and data["eligible"] == data["matched"] - data["removed"]["price"]
    assert data["ranking_mode"] == "rule"
