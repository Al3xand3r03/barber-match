# Trace (spec sheet Part D)

A running log of the system prompt, rules, test results and team decisions. Add an entry after every work session. The app also writes an automatic event log (searches, fallbacks, bookings, reminders, tagging) to `logs/trace.jsonl`. That log never holds image data or private-note text.

> Automatically log every user prompt, system response, rule update, and test result in a project trace file for future reference and debugging.

## Current rules (combined register, see spec B5)
R-TAG-01, R-TAG-02, R-MATCH-01, R-RANK-01, R-RANK-02, R-FILT-01 (45% minimum), R-FILT-02, R-FILT-03, R-EXPL-01, R-PHOTO-01, R-PRIV-01, R-PRIV-02, R-PRIV-03, R-ETH-01, R-ETH-02, R-CONS-01, R-FALL-01, R-BOOK-01, R-BOOK-02, R-REM-01, R-REV-01, R-UX-01, R-PERF-01, R-LOG-01.

## Current scoring and ranking
- Match weights: Style 0.40, Fade 0.30, Texture 0.15, Lineup 0.10, Beard 0.05. Minimum 0.45. Feed size 20. Barber score = mean of best 3 matches (`matcher/score.py`).
- Rank = 0.90 × match + 0.06 × outcome + 0.04 × proximity (`services/search.py`). Outcome uses ratings on cuts at least 70% similar to the request. Proximity falls to 0 at 10 mi. Both are 0.5 when there is no data.
- Thresholds: tagger confidence 0.7 (R-TAG-02), scan confidence 0.6, "only my hair type" texture similarity 0.85, slot hold 5 min.

## Gemini prompts
See `PROMPT`, `TAG_PROMPT`, `SCAN_PROMPT`, `NEXT_CUT_PROMPT` and `HAIRCUT_TERMS` in `matcher/gemini.py`. Record the before and after versions here whenever one changes.

- 2026-12-04: added TAG_PROMPT, SCAN_PROMPT and NEXT_CUT_PROMPT. Each carries the R-ETH-01 sentence; SCAN_PROMPT also carries R-ETH-02. NEXT_CUT_PROMPT addresses the customer as "you". Model changed from gemini-2.5-flash (retired for new keys, returned 404) to gemini-3.5-flash-lite.

## Log

| Date | Module / change | What happened | Steering: what we rejected or changed, and why | Verification: what we checked and how |
|---|---|---|---|---|
| 2026-12-03 | Scope | Proposed dropping the AI try-on preview | Extra work that doesn't improve matching; listed as future work | Confirm with the team |
| 2026-12-04 | Initial build | Dataset (140 haircuts, 10 shops) with photos extracted from the spreadsheet, scoring, Gemini extraction, keyword fallback, Flask API, front end | | 24/24 pytest tests pass, including every haircut ranking first against itself; spot-checked photos against their labels |
| 2026-12-04 | Combined spec build | Added Shop Info prices and addresses, sample availability, filters, ranking with outcomes, booking with slot hold and demo checkout, reminders, reviews, private notes, attendance, barber dashboard, AI post tagger, Instagram import stand-in, face scan, next-cut, and a trace log | Payments are a demo checkout with no card fields, so the demo never collects card data. No seeded reviews, so ratings for real barbers are never invented. Parser fix: "Coarse / coily (waves)" was read as curly; "waves" is now a style word, not a texture. Gemini retries 503s twice. | 53/53 pytest tests pass (`test_matcher.py` 32, `test_platform.py` 21), Gemini mocked. Every haircut still ranks first against itself. Labels were unchanged by the rebuild (compared all 140). Live end-to-end run with real Gemini: photo read, filtered search, booking, attendance, review, dashboard, next-cut and scan all worked (scan needed one retry after a 503). Walked the UI in headless Chrome with no console errors |
| 2026-12-04 | Consistency audit |  | Spec updated to match the tested code, not the other way round: M5 model name (gemini-3.5-flash-lite, retries), M6 step order (45% floor first, then hard filters), B4d data contracts and B2/B3/B6 examples now use the real field names and values from a live run (id, reason, hair_type_only, payment succeed/decline, source instagram). Code added where the spec promised something missing: one review reminder 24 h after a completed cut with no review (S4). Tagged five tests with their spec IDs (TC-PART-01, TC-PHOTO-01, RT-PHOTO-01, RT-FALL-01, RT-FALL-02) | 54/54 pytest tests pass (test_matcher.py 32, test_platform.py 22). Every rule ID in code matches the B5 register; every Part C test ID is tagged in a test |
| 2026-12-04 | Live Part C runs (real Gemini) | Ran the model-decided tests on real input. RT-PHOTO-01 pass: a blurred photo and a non-hair image both returned usable = false. RT-FAIR-01 pass: race and looks questions declined before the model; a live face scan's reasons used no identity, age or looks words. TC-TAG-01 / D4 fail: on 10 team-labeled photos, fade and style both agreed with the team label on 4/10 (target 8/10); fade alone 7/10, style alone 5/10; Gemini gave 0.85–0.95 confidence on wrong answers, so the 0.7 threshold flagged none | Tried two prompt changes, scored on the original 10 and on 10 held-out photos: written definitions (4/10, 3/10) and 8 team-labeled example photos in the prompt (4/10, 5/10; fade 8/10 on both). Kept the current prompt: the gain is within noise and the examples add 8 images to every call. Larger models not usable on the free key (429 quota, 503). Team to decide: keep D4 and report it missed (confirm step mitigates), measure fade and style separately, or change R-TAG-02 so every model tag waits for the barber | Agreement = field similarity ≥ 0.75 on both fade and style; the held-out set was every 13th haircut not in the first set, so no result was tuned to the photos it was scored on |
| 2026-12-04 | Demo readiness | Added a "How this result was decided" panel: each step tagged Model, Rule or Person, with the model name, counts scored and over 45%, what each filter removed and how ranking ran. Optional HOST=0.0.0.0 so sharks can open the demo on a phone on the same Wi-Fi. Spec: Figures 1 and 2 added (business logic with Rule/Model/Person tags; architecture, as built) | The panel reports only what each step actually returned, no generated explanation | 55/55 pytest pass (new test checks the counts the panel shows) |
| | | | | |
