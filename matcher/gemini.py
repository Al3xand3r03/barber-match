"""Gemini calls. Uses the REST API directly, so the only dependency is `requests`.

- extract_attributes: customer photo and/or description -> the five fields (M5 advisor, R-TAG-01)
- tag_post: barber haircut photo -> the five fields + confidence (M3 post tagger, R-TAG-02)
- scan_face: customer face and hair photo -> suggested cuts (M4 haircut scan, R-ETH-02)
- pick_next_cut: history + candidate posts -> one suggested post (M10)
Every prompt carries the R-ETH-01 rule. Images are sent inline and never stored (R-PRIV-01).
"""
import base64
import json
import os
import re
import time

import requests

from .features import FIELDS

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
TIMEOUT_S = 20
RETRY_STATUS = {429, 500, 503}
RETRY_WAIT_S = (1, 2)  # Google returns 503 "high demand" now and then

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

ISSUE_RULE = ("Write \"issue\" as one or two short sentences spoken directly to the person, in the second\n"
              "  person (\"you\", \"your\"), never \"the customer\" or \"the user\". Say what is wrong and what they can do\n"
              "  instead, for example: \"Your photo is too blurry to read the fade. Try a clearer photo of the back and\n"
              "  sides.\" or \"This looks like a request for a manicure, not a haircut. Describe the cut you want.\"")

PROMPT = """You describe men's and women's haircuts for a barber-matching app.
Describe the haircut the customer wants using ONLY the standard terms below, in the same
format a barber would use to label a photo of their work.

{terms}

Rules:
- Describe the hair, fade, lineup and beard only. Never mention or infer race, ethnicity,
  gender, age or any other personal trait.
- If the customer gives both a photo and a description, the description wins where they conflict.
- Use null for any field you cannot tell (for example lineup in a photo taken from the front only,
  or beard when the description doesn't mention it). With no photo, texture is null unless the
  description names the hair texture (straight, wavy, curly, coily); "messy" or "long" is not a texture.
- If a photo is given and it is blurry, shows no hair/haircut, or is not a photo of a person's
  head, set "usable" to false and explain in "issue".
- If the description asks for something other than a haircut (food, nails, a car repair, a question
  unrelated to hair), set "usable" to false and explain in "issue". A vague haircut request (for example
  "something fresh" or "a clean cut") is still about a haircut: keep "usable" true and use null for every
  field you can't tell; the app will ask a follow-up question.
- """ + ISSUE_RULE + """
- Otherwise "usable" is true and "issue" is null.

Return JSON only, with exactly these keys:
{{"usable": true, "issue": null, "fade": "...", "style": "...", "texture": "...", "lineup": "...", "beard": "...",
  "summary": "one short sentence describing the cut"}}

Customer description: {description}"""


class GeminiError(Exception):
    pass


def model_name():
    return os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL


def is_configured():
    return bool(os.environ.get("GEMINI_API_KEY"))


def _parse_json(text):
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise GeminiError("Gemini did not return JSON")
    return json.loads(m.group(0))


ETHICS_RULE = ("Describe the hair, fade, lineup and beard only. Never mention or infer race, ethnicity,\n"
               "  gender, age or any other personal trait.")


def _call(parts, temperature=0.1):
    """POST one generateContent request and return the parsed JSON object from the reply."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise GeminiError("GEMINI_API_KEY is not set")
    model = model_name()
    body = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
    }
    for attempt in range(len(RETRY_WAIT_S) + 1):
        try:
            r = requests.post(API_URL.format(model=model), json=body, timeout=TIMEOUT_S,
                              headers={"x-goog-api-key": key, "Content-Type": "application/json"})
        except requests.RequestException as e:
            raise GeminiError(f"Could not reach Gemini: {e}") from e
        if r.status_code in RETRY_STATUS and attempt < len(RETRY_WAIT_S):
            time.sleep(RETRY_WAIT_S[attempt])
            continue
        break
    if r.status_code != 200:
        raise GeminiError(f"Gemini returned {r.status_code}: {r.text[:300]}")
    try:
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        return _parse_json(text)
    except (KeyError, IndexError, ValueError) as e:
        raise GeminiError(f"Unexpected Gemini response: {e}") from e


def _image_part(image_bytes, mime_type):
    return {"inline_data": {"mime_type": mime_type or "image/jpeg",
                            "data": base64.b64encode(image_bytes).decode()}}


def _clean(v):
    return v.strip() if isinstance(v, str) and v.strip() and v.strip().lower() != "null" else None


def extract_attributes(description=None, image_bytes=None, mime_type=None):
    """Return dict with usable, issue, summary and the five fields (strings or None)."""
    parts = [{"text": PROMPT.format(terms=HAIRCUT_TERMS, description=description or "(none)")}]
    if image_bytes:
        parts.append(_image_part(image_bytes, mime_type))
    data = _call(parts)
    out = {"usable": bool(data.get("usable", True)), "issue": data.get("issue"),
           "summary": data.get("summary")}
    for f in FIELDS:
        out[f] = _clean(data.get(f))
    return out


TAG_PROMPT = """You label photos of a barber's finished haircuts for a barber-matching app.
Label the haircut in this photo using ONLY the standard terms below, the way the barber would.

{terms}

Rules:
- """ + ETHICS_RULE + """
- Fill all five fields. If a field cannot be seen (for example lineup from the side only), give your best
  guess and lower "confidence".
- "confidence" is a number from 0 to 1 for the whole label set.
- If the photo does not show a haircut, set "usable" to false and explain in "issue".
- """ + ISSUE_RULE.replace("the cut you want", "upload a photo of a finished cut") + """
{caption}
Return JSON only, with exactly these keys:
{{"usable": true, "issue": null, "fade": "...", "style": "...", "texture": "...", "lineup": "...", "beard": "...",
  "confidence": 0.0, "description": "one short sentence describing the cut"}}"""


def tag_post(image_bytes, mime_type=None, caption=None):
    """M3: label a barber's photo with the five fields plus a confidence (R-TAG-02)."""
    note = f"- The barber's caption, which may help: {caption[:300]}" if caption else ""
    data = _call([{"text": TAG_PROMPT.format(terms=HAIRCUT_TERMS, caption=note)},
                  _image_part(image_bytes, mime_type)])
    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0))))
    except (TypeError, ValueError):
        confidence = 0.0
    out = {"usable": bool(data.get("usable", True)), "issue": data.get("issue"),
           "description": _clean(data.get("description")), "confidence": confidence}
    for f in FIELDS:
        out[f] = _clean(data.get(f))
    return out


SCAN_PROMPT = """You suggest haircuts for a customer of a barber-matching app, from a photo of their face and hair.
Suggest up to 3 cuts that would suit their face shape and hair, written ONLY in the standard terms below.

{terms}

Rules:
- """ + ETHICS_RULE + """
- Suggest cuts only. Never rate or score attractiveness, never comment negatively on facial features,
  and never guess identity traits. Talk about face shape, hair texture, density and hairline only.
- Keep the customer's own hair texture in the "texture" field.
- If the photo is blurry, does not show a face and hair, or you are not confident, set "usable" to false
  and explain in "issue", and return no suggestions.
- """ + ISSUE_RULE + """
{note}
Return JSON only:
{{"usable": true, "issue": null, "confidence": 0.0,
  "suggestions": [{{"fade": "...", "style": "...", "texture": "...", "lineup": "...", "beard": "...",
                    "reason": "one short sentence on why it suits their face shape or hair"}}]}}"""


def scan_face(image_bytes, mime_type=None, note=None):
    """M4: suggest up to 3 cuts from a face and hair photo (R-ETH-01, R-ETH-02)."""
    extra = f"- The customer adds: {note[:300]}" if note else ""
    data = _call([{"text": SCAN_PROMPT.format(terms=HAIRCUT_TERMS, note=extra)},
                  _image_part(image_bytes, mime_type)], temperature=0.3)
    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0))))
    except (TypeError, ValueError):
        confidence = 0.0
    suggestions = []
    for s in (data.get("suggestions") or [])[:3]:
        if not isinstance(s, dict):
            continue
        item = {f: _clean(s.get(f)) for f in FIELDS}
        item["reason"] = _clean(s.get("reason")) or ""
        if item["style"] or item["fade"]:
            suggestions.append(item)
    return {"usable": bool(data.get("usable", True)), "issue": data.get("issue"),
            "confidence": confidence, "suggestions": suggestions}


NEXT_CUT_PROMPT = """You suggest a customer's next haircut for a barber-matching app.
Their recent cuts (newest first): {history}
Pick ONE post from the candidates below that would be a good next cut: a natural variation or
seasonal change of what they had, not a random change. Use only the post ids given.

Rules:
- """ + ETHICS_RULE + """
- Talk about the haircut only. Never mention private notes or personal information.
- Write the reason to the customer ("you"), e.g. "Keeps your wave cut but ...".

Candidates:
{candidates}

Return JSON only: {{"post_id": "...", "reason": "one short sentence"}}"""


def pick_next_cut(history, candidates):
    """M10: choose one candidate post id with a reason. Raises GeminiError on failure."""
    def line(p):
        return f"- {p['id']}: " + "; ".join(f"{f}: {p[f]}" for f in FIELDS if p.get(f)) + \
               f" (barber: {p.get('barber_name')})"
    hist = "; ".join(" / ".join(h[f] for f in FIELDS if h.get(f)) for h in history) or "(none)"
    data = _call([{"text": NEXT_CUT_PROMPT.format(history=hist,
                                                  candidates="\n".join(line(p) for p in candidates))}],
                 temperature=0.4)
    return {"post_id": _clean(data.get("post_id")), "reason": _clean(data.get("reason"))}
