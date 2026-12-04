# Barber Match

Customer demo for the MKTG 4604 Value Generation Project. A customer uploads a photo of the haircut they want, or describes it, and gets a ranked feed of matching work from Boston barbers.

## How it works

1. **Customer input:** a photo and/or a description, plus an optional hair texture.
2. **Attribute extraction (Gemini):** the photo or description is turned into the five fields barbers used to label their work: Fade, Top / Style, Texture, Lineup and Beard. Gemini is told to use only the standard terms from the spreadsheet's *Haircut Terms* tab.
3. **Confirm:** the customer can edit any field, or clear the ones they don't care about.
4. **Score and rank (rule, no AI):** both sides are parsed into comparable features (fade height and type, style and length, a texture scale, lineup tokens, beard). Each of the 140 haircuts gets a 0–1 score per field. The fields are weighted Style 40%, Fade 30%, Texture 15%, Lineup 10% and Beard 5%, and blank fields are skipped.
5. **Feed:** up to 20 haircuts scoring 45% or higher, each with a one-sentence reason. Next to them are the top 5 barbers or shops, ranked by the average of each one's 3 best matches.

The spec sheet is in `docs/VGP_Spec_Sheet_Barber_Match.docx`.

## Run it

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then paste your Gemini key into .env
python app.py
```

Then open http://localhost:5000.

To get a free Gemini key, go to https://aistudio.google.com/app/apikey. Without a key the app still works for typed descriptions, using a keyword parser, but photo matching needs the key.

## Update the barber data

The dataset (`data/haircuts.json`) and the 140 compressed photos (`static/photos/`) are already built and committed. The source spreadsheet is about 180 MB because of the embedded photos. That's over GitHub's 100 MB file limit, so it's in `.gitignore` and stays on your machine.

To rebuild after editing the spreadsheet (same layout, same Haircut Terms):

```bash
cp /path/to/Data_for_MKTG_Barber_App.xlsx data/
python scripts/build_dataset.py
```

The script reads every shop tab, matches each embedded photo to the column it sits above, and writes both the JSON and the photos.

## Tests

```bash
pytest
```

There are 24 tests, mapped to the Part C test IDs in the spec. Gemini calls are mocked, so the tests don't need a key or a network connection.

## Project layout

```
app.py                  Flask server: /api/extract, /api/match, /api/health, /api/terms
matcher/features.py     Parses the five text fields into comparable features
matcher/score.py        Field similarity, weights, ranking, top barbers, reasons
matcher/gemini.py       Gemini REST call and extraction prompt (Haircut Terms built in)
matcher/fallback.py     Keyword parser used when Gemini is off or fails
scripts/build_dataset.py  Spreadsheet -> data/haircuts.json + static/photos/
static/                 Front end (HTML, CSS, JavaScript) and barber photos
tests/                  pytest suite
docs/                   Spec sheet
TRACE.md                Prompt and decision log (spec Part D)
```

## Push to GitHub

```bash
git init
git add .
git commit -m "Barber Match customer demo"
git branch -M main
git remote add origin https://github.com/<your-username>/barber-match.git
git push -u origin main
```

`.env` is in `.gitignore`, so your API key stays out of the repo.

## Notes

- Customer photos are held in memory, sent to Gemini and then discarded. They are never saved or logged.
- If Google renames the model, change `GEMINI_MODEL` in `.env`. The default is `gemini-2.5-flash`.
- Out of scope for the demo: booking, payment, feedback, prices, location filtering, barber onboarding, Instagram import and the AI try-on preview.
