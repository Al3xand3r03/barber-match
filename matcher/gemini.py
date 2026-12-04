"""Gemini call: turn a customer photo and/or description into the same five text
attributes the barber profiles use. Uses the REST API directly, so the only
dependency is `requests`.
"""
import base64
import json
import os
import re

import requests

from .features import FIELDS

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-2.5-flash"
TIMEOUT_S = 30

HAIRCUT_TERMS = """\
Fade: Height + type: Low / Mid / Mid-high / High + fade or taper; add "skin", "burst" or "shadow" if used \
(e.g. Mid skin fade, Low burst fade). No fade: "No fade" + sides (tight sides, short sides, scissor cut). \
Add "(sides + back)" or "(sides only)" when it matters. Bald head: "Bald".
Top / Style: Style first, then length: Comb over, Slick back, Buzz cut, Wave cut, Curly top, Afro, Braids, Dreads, \
Mullet, High top, Undercut (e.g. Slick back, medium-long). Designs: ", design" or ", design (sides / back / front)". \
Other terms used: Middle part, Side part, Hard part, Textured top, Messy top, Mod cut, Textured fringe, Short top, Medium top.
Texture: Straight, Wavy, Curly, Coarse / coily, Straight / wavy, Wavy / curly; add ", textured" if styled textured; \
Braids, Dreads, Bald; if buzzed: Buzz cut (curly).
Lineup: Front, Sides, All around (= sides + back, NOT front), Front + all around, Natural, Natural, all around, \
Lined up, Sideburns, None; for Mid fades and higher add ", C cup" or ", no C cup" (e.g. Front, no C cup).
Beard: Fade + lineup, Fade, Lineup, Beard, Beard, no fade, Beard, no lineup, Beard, no fade / lineup, Light beard, No beard."""

PROMPT = """You describe men's and women's haircuts for a barber-matching app.
Describe the haircut the customer wants using ONLY the standard terms below, in the same
format a barber would use to label a photo of their work.

{terms}

Rules:
- Describe the hair, fade, lineup and beard only. Never mention or infer race, ethnicity,
  gender, age or any other personal trait.
- If the customer gives both a photo and a description, the description wins where they conflict.
- Use null for any field you cannot tell (for example lineup in a photo taken from the front only,
  or beard when the description doesn't mention it).
- If a photo is given and it is blurry, shows no hair/haircut, or is not a photo of a person's
  head, set "usable" to false and explain in "issue". Otherwise "usable" is true and "issue" is null.

Return JSON only, with exactly these keys:
{{"usable": true, "issue": null, "fade": "...", "style": "...", "texture": "...", "lineup": "...", "beard": "...",
  "summary": "one short sentence describing the cut"}}

Customer description: {description}"""


class GeminiError(Exception):
    pass


def is_configured():
    return bool(os.environ.get("GEMINI_API_KEY"))


def _parse_json(text):
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise GeminiError("Gemini did not return JSON")
    return json.loads(m.group(0))


def extract_attributes(description=None, image_bytes=None, mime_type=None):
    """Return dict with usable, issue, summary and the five fields (strings or None)."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise GeminiError("GEMINI_API_KEY is not set")
    model = os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)

    parts = [{"text": PROMPT.format(terms=HAIRCUT_TERMS, description=description or "(none)")}]
    if image_bytes:
        parts.append({"inline_data": {"mime_type": mime_type or "image/jpeg",
                                      "data": base64.b64encode(image_bytes).decode()}})
    body = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    try:
        r = requests.post(API_URL.format(model=model), json=body, timeout=TIMEOUT_S,
                          headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    except requests.RequestException as e:
        raise GeminiError(f"Could not reach Gemini: {e}") from e
    if r.status_code != 200:
        raise GeminiError(f"Gemini returned {r.status_code}: {r.text[:300]}")
    try:
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        data = _parse_json(text)
    except (KeyError, IndexError, ValueError) as e:
        raise GeminiError(f"Unexpected Gemini response: {e}") from e

    out = {"usable": bool(data.get("usable", True)), "issue": data.get("issue"),
           "summary": data.get("summary")}
    for f in FIELDS:
        v = data.get(f)
        out[f] = v.strip() if isinstance(v, str) and v.strip() and v.strip().lower() != "null" else None
    return out
