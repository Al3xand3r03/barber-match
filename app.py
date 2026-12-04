"""Barber Match: upload a photo or describe a cut, get a ranked feed of barbers.

Run:  python app.py   then open http://localhost:5000
"""
import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory

from matcher import FIELDS, Matcher
from matcher import gemini
from matcher.fallback import extract_from_text

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

DATA_PATH = ROOT / "data" / "haircuts.json"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("barber-match")

app = Flask(__name__, static_folder="static", static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = MAX_IMAGE_BYTES + 1024 * 1024

HAIRCUTS = json.loads(DATA_PATH.read_text())
MATCHER = Matcher(HAIRCUTS)


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/health")
def health():
    return jsonify(ok=True, gemini=gemini.is_configured(), haircuts=len(HAIRCUTS),
                   shops=len({h["shop"] for h in HAIRCUTS}))


@app.post("/api/extract")
def extract():
    """Photo and/or description -> five text attributes (Fade, Style, Texture, Lineup, Beard).

    The photo is read into memory, sent to Gemini and discarded; it is never saved (R-PRIV-02).
    """
    description = (request.form.get("description") or "").strip()[:1000]
    texture_override = (request.form.get("texture") or "").strip()
    file = request.files.get("photo")
    image_bytes, mime = None, None
    if file and file.filename:
        mime = file.mimetype
        if mime not in ALLOWED_IMAGE_TYPES:
            return jsonify(error="Upload a JPG, PNG, WEBP or HEIC photo."), 400
        image_bytes = file.read()
        if len(image_bytes) > MAX_IMAGE_BYTES:
            return jsonify(error="Photo is over 8 MB."), 400

    if not description and not image_bytes:
        return jsonify(error="Upload a photo or describe the cut you want."), 400

    source, warning = "gemini", None
    result = None
    if gemini.is_configured():
        try:
            result = gemini.extract_attributes(description, image_bytes, mime)
        except gemini.GeminiError as e:
            log.warning("Gemini failed: %s", e)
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
    log.info("extract source=%s attrs=%s", source, attributes)
    return jsonify(usable=True, attributes=attributes, summary=result.get("summary"),
                   source=source, warning=warning)


@app.post("/api/match")
def match():
    """Confirmed attributes -> ranked feed of haircut posts and top barbers."""
    body = request.get_json(silent=True) or {}
    attributes = {f: (body.get(f) or "") for f in FIELDS}
    result = MATCHER.match(attributes)
    log.info("match status=%s results=%d", result["status"], len(result["feed"]))
    return jsonify(result)


@app.get("/api/terms")
def terms():
    """Distinct values per field, used as suggestions in the edit form."""
    return jsonify({f: sorted({h[f] for h in HAIRCUTS if h[f]}) for f in FIELDS})


@app.errorhandler(413)
def too_large(_):
    return jsonify(error="Photo is over 8 MB."), 413


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="127.0.0.1", port=port, debug=os.environ.get("FLASK_DEBUG") == "1")
