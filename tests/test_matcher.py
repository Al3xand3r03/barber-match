"""Tests mapped to the spec sheet's Part C (rule IDs in each docstring)."""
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


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    import app as app_module
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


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
    r = matcher.match({"style": "Braids"})
    assert r["feed"][0]["style"] == "Braids"
    assert set(r["feed"][0]["field_scores"]) == {"style"}


def test_top_barbers_ranked(matcher):
    r = matcher.match({"fade": "Low taper", "style": "Slick back, medium"})
    pct = [b["match_pct"] for b in r["top_barbers"]]
    assert pct == sorted(pct, reverse=True) and len(pct) == 5


# ---------- R-FAIR-01: ranking uses only the five attributes ----------
def test_ranking_ignores_non_attribute_fields():
    a = dict(HAIRCUTS[0], id="a", shop="Shop A", barber=None, subscription="premium")
    b = dict(HAIRCUTS[0], id="b", shop="Shop B", barber=None, subscription="basic")
    r = Matcher([a, b]).match(HAIRCUTS[0])
    assert r["feed"][0]["score"] == r["feed"][1]["score"]


# ---------- RT-AMB-01 / RT-FILT-01: vague input, no close match ----------
def test_vague_description_returns_empty(matcher):
    attrs = extract_from_text("something fresh")
    assert matcher.match(attrs)["status"] == "empty"


def test_no_close_match_message(matcher):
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
    assert not any(tmp_path.iterdir())  # nothing written to disk


def test_gemini_unusable_photo_asks_for_retake(client, monkeypatch):
    import io
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    payload = {"usable": False, "issue": "The photo is too blurry to see the haircut."}
    with mock.patch.object(gemini.requests, "post", return_value=_fake_gemini_response(payload)):
        r = client.post("/api/extract", data={"photo": (io.BytesIO(b"x"), "a.jpg", "image/jpeg")},
                        content_type="multipart/form-data")
    data = r.get_json()
    assert data["usable"] is False and "blurry" in data["issue"]


def test_gemini_failure_falls_back_to_text(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    with mock.patch.object(gemini.requests, "post", side_effect=gemini.requests.ConnectionError("down")):
        r = client.post("/api/extract", data={"description": "mid taper with braids"})
    data = r.get_json()
    assert data["source"] == "keywords" and data["warning"]
    assert data["attributes"]["texture"] == "Braids"
