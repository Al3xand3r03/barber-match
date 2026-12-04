# Barber Match

MKTG 4604 Value Generation Project. A customer uploads a photo of the haircut they want, or describes it. They see matching work from Boston barbers, filtered by budget, area and time, and book from the post they like. After the cut they rate it, and the rating improves future matches. Barbers manage their profile, availability and posts; AI suggests tags for each post, and nothing is published until the barber approves it.

The spec is `docs/VGP_Spec_Sheet_Combined.docx`. It merges the earlier demo spec and the Group 7 full-product spec into one plan with a single rule register. The diagrams are also in `docs/figures/`.

## What's real and what's simulated

| Part | Status |
|---|---|
| 140 labeled haircuts and photos from 10 shops | Real (team spreadsheet) |
| Prices, services, neighborhoods, addresses | Real, from the spreadsheet's Shop Info tab (listed prices with sources) |
| Map coordinates | Looked up from those addresses with OpenStreetMap |
| Availability | **Sample**: generated open hours for the next two weeks, which barbers can edit |
| Payment | **Demo checkout**: no card details are collected and nothing is charged |
| Reminders | Delivered to an in-app inbox (no SMS or push provider) |
| Instagram import | **Stand-in**: the barber picks the photos they authorize, and each one stays a draft until approved. A real connection needs Instagram's API and Meta app review |
| Accounts | Demo sign-in: four sample customers (Alex, JonAnthony, Brian, Deba) and one account per barber profile |
| Reviews | None pre-seeded; they come only from completed demo bookings |

## How it works

1. **Customer input (S1):** a photo and/or a description, an optional hair texture, plus budget, starting point and radius, and day and time window. The optional **haircut scan (M4)** suggests cuts from a face photo. It never rates looks, and the photo is not saved.
2. **Attribute extraction (M5, Gemini):** the input becomes the five fields barbers used to label their work (Fade, Top / Style, Texture, Lineup, Beard), in the Haircut Terms only. Vague text gets a clarifying question. A request for something other than a haircut (food, nails, a car repair) is refused with a short message in the second person, and no results are shown. Questions about race, ethnicity, gender, age or looks are declined before reaching the model.
3. **Confirm:** the customer edits any field or clears the ones they don't care about.
4. **Score (rule):** each haircut gets a 0–1 match per field, weighted Style 40%, Fade 30%, Texture 15%, Lineup 10%, Beard 5%. Blank fields are skipped. Anything under 45% is dropped.
5. **Filter (M6):** price, distance, an open slot in the time window, and optionally "only my hair type". Filters are never relaxed silently. If nothing passes, the app says how many matches each filter removed and asks which to widen.
6. **Rank (M7):** 0.90 × match + 0.06 × outcome + 0.04 × proximity. Outcome is the barber's average rating on reviewed cuts similar to this request. Proximity falls to 0 at 10 miles. Subscription tier is never used. If ranking fails, results are sorted by distance and rating, and the fallback is logged.
7. **Feed and map (S2):** up to 20 haircuts, each with a "why this" line (style or fade, hair type, price, distance, next opening), plus the top 5 barbers.
8. **Book (M8, S3):** pick a time. The slot is held for 5 minutes, and the checkout shows service, price, time and cut reference. The booking is confirmed only if payment succeeds; otherwise there's no charge. It includes a calendar file and reminders 24 h and 2 h before.
9. **After the cut (M9, S4, S5):** the barber records attendance. The customer leaves a public review (optional after-photo) and an optional private note that only that barber sees. A customer who hasn't reviewed after 24 hours gets one inbox reminder, then nothing. **Next-cut (M10)** suggests one post.

## Run it

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then paste your Gemini key into .env
python app.py
```

Then open http://localhost:5001 and use **Demo sign-in** at the top right to switch between a customer and a barber. Every search shows **How this result was decided**: each step, tagged Model, Rule or Person, with what it decided (for the demo).

For the demo, `HOST=0.0.0.0 python app.py` lets phones on the same Wi-Fi open the app (the address is printed at startup), so a shark can upload their own photo. Anyone on that network can then reach it, so use it only for the demo.

To get a free Gemini key, go to https://aistudio.google.com/app/apikey. Without a key, typed descriptions still match through a keyword parser. Photo matching, the haircut scan, AI post tagging and next-cut suggestions need the key. Gemini sometimes answers 503 "high demand"; the app retries twice, and submitting again usually works.

App data (bookings, reviews and edited slots) lives in `data/app.db`. Delete that file to reset the demo; it is rebuilt on the next start.

## Update the barber data

The dataset (`data/haircuts.json`, `data/barbers.json`) and the 140 compressed photos (`static/photos/`) are already built and committed. The source spreadsheet is about 180 MB, over GitHub's 100 MB file limit, so it stays out of the repo.

To rebuild after editing the spreadsheet (same layout, same Haircut Terms and Shop Info tabs):

```bash
python scripts/geocode_shops.py /path/to/Data_for_MKTG_Barber_App.xlsx   # only if an address changed
python scripts/build_dataset.py /path/to/Data_for_MKTG_Barber_App.xlsx
```

Then delete `data/app.db` so the database reloads the new posts and prices.

## Tests

```bash
pytest
```

55 tests, mapped to the Part C test IDs in the combined spec. `tests/test_matcher.py` covers matching, filters and ranking. `tests/test_platform.py` covers booking, reminders, feedback, the barber side and privacy. Gemini calls are mocked and the clock is frozen, so the tests need no key or network.

## Project layout

```
app.py                     Flask server and API routes
matcher/features.py        Parses the five text fields into comparable features
matcher/score.py           Field similarity, weights, reasons
matcher/gemini.py          Gemini REST calls and prompts (extraction, tagging, scan, next cut)
matcher/fallback.py        Keyword parser used when Gemini is off or fails
services/search.py         M6 filters and M7 ranking (rule + outcomes, with fallback)
services/booking.py        M8 slot holds, demo checkout, calendar file, reminders
services/feedback.py       M9 reviews, private notes, attendance and reliability
services/barbers.py        M1 profile and availability, M2 import stand-in, M3 post tagger
services/advisor.py        M4 haircut scan, M10 next cut, identity / looks guard
services/db.py             SQLite schema and seed data
services/trace.py          R-LOG-01 trace log (logs/trace.jsonl)
scripts/                   Spreadsheet -> dataset, address geocoding
static/                    Front end, barber photos, Leaflet (BSD-2) for the map
tests/                     pytest suite
docs/                      Spec sheets
TRACE.md                   Prompt and decision log (spec Part D)
```

## Notes

- Reference photos and face scans are held in memory, sent to Gemini and discarded. They are never saved or logged. Photos barbers upload and after-photos customers add to a public review are re-encoded (dropping location data) and saved in `static/uploads/`, which is not committed.
- `.env`, `data/app.db`, `logs/` and `static/uploads/` are in `.gitignore`.
- If Google renames the model, change `GEMINI_MODEL` in `.env`.
