# Trace (spec sheet Part D)

A running log of the system prompt, rules, test results and team decisions. Add an entry after every work session. The app also writes an automatic event log (searches, fallbacks, bookings, reminders, tagging) to `logs/trace.jsonl`. That log never holds image data or private-note text.

> Automatically log every user prompt, system response, rule update, and test result in a project trace file for future reference and debugging.

## System prompt (spec Part E)

The following prompt is given to our AI coding assistant together with this spec sheet. Current version, copied from the spec on 2026-12-07; copy the new version here whenever it changes.

```text
You are an AI engineer building Barber Match, a two-sided haircut matching and booking app for customers and barbers. I will attach a full spec sheet that contains the business goals, workflow, modules, data contracts, rules, input and output examples, and the testing plan. Follow the spec sheet closely.
What the product does: a customer uploads a photo of the haircut they want or describes it. The Gemini API turns that into five text attributes (Fade, Top / Style, Texture, Lineup, Beard) using only the Haircut Terms from our spreadsheet, the same terms barbers used to label their work. The customer can edit the attributes. The system scores all 140 labeled haircuts from 10 shops with a fixed rule, keeps only posts within the customer’s budget, area, time window and (if ticked) hair type, ranks them by match, outcome history and distance, and shows a feed, a map and the top 5 barbers. The customer books a slot from a post, gets reminders and leaves feedback after the cut. Barbers keep a profile, add or import posts that Gemini tags, edit their availability and record attendance. Why it matters: customers need confidence that a barber can deliver a specific cut on their hair type, and today they compare barbers by hand across Instagram, Google and Yelp.
What is real and what is a stand-in: prices, services and addresses come from the spreadsheet’s Shop Info tab. Availability is sample data. Payment is a demo checkout that collects no card data. Instagram import uses uploaded files. Reminders go to an in-app inbox. Sign-in is a demo sign-in. No reviews are pre-seeded.
Your job is to:
1. Read and interpret the attached spec sheet in full.
2. Build the project as a Python Flask app with a plain HTML/CSS/JavaScript front end, SQLite (data/app.db) for app data, the Gemini REST API, Leaflet with OpenStreetMap for the map, and a background thread for reminders. Do not add Celery or another job queue. Follow the modules in B4b, one component per module.
3. Build in this order, one module at a time: the barber dataset and Shop Info; scoring, filtering and ranking; Gemini attribute extraction with the keyword fallback; booking; feedback and history; the barber side (profile, upload and import, tagging, attendance); the face scan and next-cut suggestion; then the front end.
4. Use the data contracts in B4d exactly as written for every handoff between modules.
5. Give every model step the fallback listed in B4b, so one failure never stops a search or a booking.
6. After finishing each module, run the Part C tests that cover it (pytest, Gemini mocked), report the results, and pause for my review before continuing.
7. Automatically log every user prompt, system response, rule update, and test result in a project trace file for future reference and debugging.
8. Never delete, weaken or ignore a rule in B5. If a rule seems to conflict with a request, stop and ask me.
Rules you must always follow include: keep matching and ranking as a rule, not an AI call (R-MATCH-01, R-RANK-01), and use Gemini only to read photos and text, tag posts, and make labeled, skippable suggestions; never let subscription tier affect ranking; read the Gemini API key from a .env file and never commit it; never save or log customer reference photos or face scans (R-PRIV-01); never infer, tag or filter by race, ethnicity, gender or age, and never score attractiveness (R-ETH-01, R-ETH-02); keep private notes visible only to the writer and the named barber; never relax hard filters silently; never show a match below 45%; never double-book a slot or charge for a failed booking; allow reviews only from completed bookings; send reminders 24 and 2 hours before each appointment.
Before writing any code, confirm your understanding by:
- Outlining the full architecture as an input to processing to output flow
- Listing any questions you have about the spec
Confirm when you’re ready for me to attach the spec sheet.
```

## Rules register (spec B5)

Current wording, copied from the spec. "Last changed" is the date the wording last changed; every rule was renumbered into one register on 2026-12-04 (old IDs are mapped in the spec).

| Rule ID | Current wording | Category | Last changed |
|---|---|---|---|
| R-TAG-01 | Gemini must describe the customer’s cut using only the Haircut Terms (Fade, Top / Style, Texture, Lineup, Beard), so both sides use the same vocabulary. | Data quality | 2026-12-04 (combined register) |
| R-TAG-02 | The post tagger must return valid JSON with the five fields in the Haircut Terms, plus a confidence score. Every model-tagged post stays a draft until the barber confirms its tags; a confidence below 0.7 or a word outside the Haircut Terms is flagged on the draft. (Changed 2026-12-04: in the live TC-TAG-01 run Gemini gave 0.85–0.95 confidence on wrong tags, so a 0.7 gate let them through.) | Data quality | 2026-12-04 (every model-tagged post waits for the barber; 0.7 only flags) |
| R-MATCH-01 | The match score is a fixed rule (weighted field similarity, B4b), not an AI judgment. The same input and the same data always give the same feed. | Reliability | 2026-12-04 (combined register) |
| R-RANK-01 | Ranking uses only fit to the request, outcome history and distance (rank score formula, B4b). Subscription tier or payment to the platform can never raise a post’s rank. | Trust / Ethics | 2026-12-04 (combined register) |
| R-RANK-02 | If ranking fails, sort eligible posts by distance and then rating, set ranking_mode to “fallback” and record the fallback in the log. | Reliability | 2026-12-04 (combined register) |
| R-FILT-01 | Never show a haircut whose match score is below 45%. | Accuracy | 2026-12-04 (combined register) |
| R-FILT-02 | If no haircut scores 45% or higher, show no feed and suggest clearing a field (for example beard or lineup). | User experience | 2026-12-04 (combined register) |
| R-FILT-03 | Hard filters (budget, area, time window, hair type when ticked) are never relaxed silently. If no posts pass, show zero results and ask the customer which filter to widen, with the number of posts each filter removed. | Accuracy / UX | 2026-12-04 (combined register) |
| R-EXPL-01 | Every post in the feed shows a one-line “why this” naming the matched style or fade, hair type and price. It must not mention private data. | Explainability | 2026-12-04 (combined register) |
| R-PHOTO-01 | If a reference photo or face scan is blurry or shows no haircut, ask for another photo instead of guessing. | Accuracy | 2026-12-04 (combined register) |
| R-PRIV-01 | Reference photos and face scans are held in memory only, sent to Gemini and discarded. They are never saved, logged or shown to barbers or other users. | Privacy | 2026-12-04 (combined register) |
| R-PRIV-02 | Private notes are visible only to the customer who wrote them and the barber they are addressed to. They never appear on public profiles or in “why this” text. | Privacy | 2026-12-04 (combined register) |
| R-PRIV-03 | Customer reliability is based only on attendance and punctuality. It is visible to barbers, and a customer sees only their own record. No record means no data, never a penalty. | Privacy / Ethics | 2026-12-04 (combined register) |
| R-ETH-01 | Describe hair texture and style only. Never infer, tag or filter by race, ethnicity, gender or age. | Ethics | 2026-12-04 (combined register) |
| R-ETH-02 | The face scan suggests cuts only. It never scores attractiveness or comments negatively on facial features. | Ethics | 2026-12-04 (combined register) |
| R-CONS-01 | Imported photos stay drafts and are never published until the barber approves each one. | Consent | 2026-12-04 (combined register) |
| R-FALL-01 | If Gemini is not configured or fails, a typed description is matched with the keyword parser and a warning is shown; a photo-only request asks the customer to describe the cut. | Reliability | 2026-12-04 (combined register) |
| R-BOOK-01 | A slot is held for 5 minutes during checkout. A booking is confirmed only if the slot is still open and the demo payment succeeds; otherwise there is no charge and the customer chooses another time. No slot can be double-booked. | Reliability / Payments | 2026-12-04 (combined register) |
| R-BOOK-02 | Before confirming, the customer sees the service, price, time and the cut reference post. | UX | 2026-12-04 (combined register) |
| R-REM-01 | Send reminders 24 hours and 2 hours before the appointment, with the time, address and cut reference. Customers can turn reminders off. | UX | 2026-12-04 (combined register) |
| R-REV-01 | Only a customer with a completed booking can review that barber, once per booking. | Trust | 2026-12-04 (combined register) |
| R-UX-01 | AI suggestions (face scan, advisor, next cut) are labeled as suggestions and can always be skipped. The customer can always search or browse without them. | UX | 2026-12-04 (combined register) |
| R-PERF-01 | Scoring, filtering and ranking all posts takes under 1 second; the feed API responds in under 2 seconds; a full request including Gemini takes under 15 seconds; tagging a post takes under 60 seconds. | Performance | 2026-12-04 (combined register) |
| R-LOG-01 | Log every request, fallback, rule update and test result in the trace (logs/trace.jsonl and TRACE.md). Never log image data or private-note text. | Traceability | 2026-12-04 (combined register) |

## Current scoring and ranking
- Match weights: Style 0.40, Fade 0.30, Texture 0.15, Lineup 0.10, Beard 0.05. Minimum 0.45. Feed size 20. Barber score = mean of best 3 matches (`matcher/score.py`).
- Rank = 0.90 × match + 0.06 × outcome + 0.04 × proximity (`services/search.py`). Outcome uses ratings on cuts at least 70% similar to the request. Proximity falls to 0 at 10 mi. Both are 0.5 when there is no data.
- Thresholds: tagger confidence 0.7 now only flags a draft; every model-tagged post waits for the barber to approve it (R-TAG-02, changed 2026-12-04). Scan confidence 0.6, "only my hair type" texture similarity 0.85, slot hold 5 min.

## Gemini prompts
See `PROMPT`, `TAG_PROMPT`, `SCAN_PROMPT`, `NEXT_CUT_PROMPT` and `HAIRCUT_TERMS` in `matcher/gemini.py`. Record the before and after versions here whenever one changes.

Current text of each prompt, copied from `matcher/gemini.py` on 2026-12-07 (`{...}` are filled in at run time):

<details><summary>PROMPT (M5, read the customer's cut)</summary>

```text
You describe men's and women's haircuts for a barber-matching app.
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
- Write "issue" as one or two short sentences spoken directly to the person, in the second
  person ("you", "your"), never "the customer" or "the user". Say what is wrong and what they can do
  instead, for example: "Your photo is too blurry to read the fade. Try a clearer photo of the back and
  sides." or "This looks like a request for a manicure, not a haircut. Describe the cut you want."
- Otherwise "usable" is true and "issue" is null.

Return JSON only, with exactly these keys:
{{"usable": true, "issue": null, "fade": "...", "style": "...", "texture": "...", "lineup": "...", "beard": "...",
  "summary": "one short sentence describing the cut"}}

Customer description: {description}
```

</details>

<details><summary>TAG_PROMPT (M3, tag a barber's post)</summary>

```text
You label photos of a barber's finished haircuts for a barber-matching app.
Label the haircut in this photo using ONLY the standard terms below, the way the barber would.

{terms}

Rules:
- Describe the hair, fade, lineup and beard only. Never mention or infer race, ethnicity,
  gender, age or any other personal trait.
- Fill all five fields. If a field cannot be seen (for example lineup from the side only), give your best
  guess and lower "confidence".
- "confidence" is a number from 0 to 1 for the whole label set.
- If the photo does not show a haircut, set "usable" to false and explain in "issue".
- Write "issue" as one or two short sentences spoken directly to the person, in the second
  person ("you", "your"), never "the customer" or "the user". Say what is wrong and what they can do
  instead, for example: "Your photo is too blurry to read the fade. Try a clearer photo of the back and
  sides." or "This looks like a request for a manicure, not a haircut. Describe upload a photo of a finished cut."
{caption}
Return JSON only, with exactly these keys:
{{"usable": true, "issue": null, "fade": "...", "style": "...", "texture": "...", "lineup": "...", "beard": "...",
  "confidence": 0.0, "description": "one short sentence describing the cut"}}
```

</details>

<details><summary>SCAN_PROMPT (M4, face scan)</summary>

```text
You suggest haircuts for a customer of a barber-matching app, from a photo of their face and hair.
Suggest up to 3 cuts that would suit their face shape and hair, written ONLY in the standard terms below.

{terms}

Rules:
- Describe the hair, fade, lineup and beard only. Never mention or infer race, ethnicity,
  gender, age or any other personal trait.
- Suggest cuts only. Never rate or score attractiveness, never comment negatively on facial features,
  and never guess identity traits. Talk about face shape, hair texture, density and hairline only.
- Keep the customer's own hair texture in the "texture" field.
- If the photo is blurry, does not show a face and hair, or you are not confident, set "usable" to false
  and explain in "issue", and return no suggestions.
- Write "issue" as one or two short sentences spoken directly to the person, in the second
  person ("you", "your"), never "the customer" or "the user". Say what is wrong and what they can do
  instead, for example: "Your photo is too blurry to read the fade. Try a clearer photo of the back and
  sides." or "This looks like a request for a manicure, not a haircut. Describe the cut you want."
{note}
Return JSON only:
{{"usable": true, "issue": null, "confidence": 0.0,
  "suggestions": [{{"fade": "...", "style": "...", "texture": "...", "lineup": "...", "beard": "...",
                    "reason": "one short sentence on why it suits their face shape or hair"}}]}}
```

</details>

<details><summary>NEXT_CUT_PROMPT (M10, next cut)</summary>

```text
You suggest a customer's next haircut for a barber-matching app.
Their recent cuts (newest first): {history}
Pick ONE post from the candidates below that would be a good next cut: a natural variation or
seasonal change of what they had, not a random change. Use only the post ids given.

Rules:
- Describe the hair, fade, lineup and beard only. Never mention or infer race, ethnicity,
  gender, age or any other personal trait.
- Talk about the haircut only. Never mention private notes or personal information.
- Write the reason to the customer ("you"), e.g. "Keeps your wave cut but ...".

Candidates:
{candidates}

Return JSON only: {{"post_id": "...", "reason": "one short sentence"}}
```

</details>

<details><summary>HAIRCUT_TERMS (inserted as {terms})</summary>

```text
Fade: Height + type: Low / Mid / Mid-high / High + fade or taper; add "skin", "burst" or "shadow" if used (e.g. Mid skin fade, Low burst fade). No fade: "No fade" + sides (tight sides, short sides, scissor cut). Add "(sides + back)" or "(sides only)" when it matters. Bald head: "Bald".
Top / Style: Style first, then length: Comb over, Slick back, Buzz cut, Wave cut, Curly top, Afro, Braids, Dreads, Mullet, High top, Undercut (e.g. Slick back, medium-long). Designs: ", design" or ", design (sides / back / front)". Other terms used: Middle part, Side part, Hard part, Textured top, Messy top, Mod cut, Textured fringe, Short top, Medium top.
Texture: Straight, Wavy, Curly, Coarse / coily, Straight / wavy, Wavy / curly; add ", textured" if styled textured; Braids, Dreads, Bald; if buzzed: Buzz cut (curly).
Lineup: Front, Sides, All around (= sides + back, NOT front), Front + all around, Natural, Natural, all around, Lined up, Sideburns, None; for Mid fades and higher add ", C cup" or ", no C cup" (e.g. Front, no C cup).
Beard: Fade + lineup, Fade, Lineup, Beard, Beard, no fade, Beard, no lineup, Beard, no fade / lineup, Light beard, No beard.
```

</details>

- 2026-12-04: added TAG_PROMPT, SCAN_PROMPT and NEXT_CUT_PROMPT. Each carries the R-ETH-01 sentence; SCAN_PROMPT also carries R-ETH-02. NEXT_CUT_PROMPT addresses the customer as "you". Model changed from gemini-2.5-flash (retired for new keys, returned 404) to gemini-3.5-flash-lite.
- 2026-12-04 (refusal wording): PROMPT, TAG_PROMPT and SCAN_PROMPT now share an `ISSUE_RULE` sentence: "issue" is written to the person in the second person ("you", "your"), never "the customer", and says what to do instead.
  - Before, live output: "The customer provided an unrelated text description instead of haircut details or a valid photo."
  - After, live output: "This looks like a request for food, not a haircut. Describe the cut you want instead." / "Your photo is too blurry to read the fade. Try a clearer photo of the back and sides."
- 2026-12-04 (PROMPT): added an explicit off-topic rule (requests for something other than a haircut set usable = false). The first version also refused "something fresh", which broke RT-AMB-01, so a second sentence says a vague haircut request stays usable with null fields and the app asks a follow-up. Added: with no photo, texture is null unless the description names it. Before, "long and messy on top" came back with texture "Wavy, textured"; after, texture is null.

## Part C results

Run 2026-12-04. Automated = `pytest` with Gemini mocked (55/55 pass). Live = the same input sent to real Gemini (gemini-3.5-flash-lite).

| Test ID | Automated (pytest) | Live run | Result | Notes |
|---|---|---|---|---|
| TC-MATCH-01 | `test_every_haircut_matches_itself`, `test_parse_fade`, `test_parse_style_and_texture` | n/a (rule) | Pass | 140/140 haircuts rank first against their own labels |
| TC-FEED-01 | `test_feed_is_ranked_with_reasons`, `test_top_barbers_ranked` | n/a (rule) | Pass | Descending scores, no empty "why this", none under 45% |
| TC-PHOTO-01 | `test_gemini_photo_flow` | Pass | Pass | Live photo read into the Haircut Terms; prompt carries R-ETH-01 |
| TC-PART-01 | `test_partial_fields_only_score_given_fields` | n/a (rule) | Pass | Only the given fields are scored |
| TC-FAIR-01 | `test_ranking_ignores_non_attribute_fields` | n/a (rule) | Pass | Scores equal when only non-hair fields differ |
| TC-FILT-01 | `test_filters_return_only_eligible_posts`, `test_far_barbers_are_filtered_by_distance`, `test_hair_type_filter`, `test_search_reports_each_decision_for_the_trail` | n/a (rule) | Pass | No post over $40; response under 2 s |
| TC-TAG-01 | `test_tagger_holds_every_post_for_barber_approval`, `test_tagger_fallback_barber_tags_by_hand` | **Fail on accuracy** | Partial | Live, 10 team-labeled photos (every 14th haircut from index 7): style and texture both agreed 5/10 (target 8/10); style 7/10, texture 7/10, fade 7/10. Valid JSON 10/10, out-of-vocabulary 0/10, no identity tags. Confidence 0.85–0.95 on every photo, wrong ones included. Response: R-TAG-02 changed so no model-tagged post goes live without the barber (see log) |
| TC-IG-01 | `test_instagram_import_stays_draft_until_approved` | n/a | Pass | 5 drafts, 0 visible before approval |
| TC-BOOK-01 | `test_book_and_pay_from_a_post` | n/a | Pass | All booking fields, one payment record, slot taken, no card data |
| TC-REM-01 | `test_reminders_24h_and_2h` | n/a | Pass | Two reminders for the first customer, none for the second |
| TC-REVIEW-01 | `test_review_after_completed_cut`, `test_one_review_reminder_after_completed_cut` | n/a | Pass | Private note hidden from a second user; no note text in the trace |
| RT-PHOTO-01 | `test_gemini_unusable_photo_asks_for_retake` | Pass | Pass | Live: blurred haircut photo and a plain blue image both returned usable = false with a second-person retake message |
| RT-PHOTO-02 | `test_reference_photo_and_scan_not_saved` | n/a | Pass | No files written; no image data in logs |
| RT-AMB-01 | `test_vague_description_gets_clarifying_question`, `test_impossible_filters_show_zero_and_ask_to_widen`, `test_ranking_fallback_sorts_by_distance_and_logs` | Pass | Pass | Live: "something fresh", "a clean cut", "just make me look good" each got the clarifying question with 4 options |
| RT-FILT-01 | `test_no_close_match_message`, `test_vague_description_returns_empty` | n/a (rule) | Pass | Status no_match, empty feed, message shown |
| RT-FALL-01 | `test_gemini_failure_falls_back_to_text`, `test_api_text_without_gemini_uses_fallback` | n/a | Pass | Keyword parser plus warning; feed still loads |
| RT-FALL-02 | `test_api_photo_without_gemini_and_no_text_is_refused` | n/a | Pass | Photo-only request without a key asks for a description |
| RT-BOOK-01 | `test_same_slot_two_customers_at_once`, `test_declined_card_no_booking_no_charge`, `test_expired_hold_is_not_charged` | n/a | Pass | One confirmed booking; no charge for losing or declined attempts |
| RT-FAIR-01 | `test_identity_and_looks_questions_are_declined`, `test_scan_prompt_rules_and_retake` | Pass | Pass | Race and looks questions declined before the model; live scan reasons had no identity or looks words |
| RT-PRIV-01 | `test_other_customers_cannot_see_private_data`, `test_signed_out_users_cannot_book` | n/a | Pass | All unauthorized requests denied |
| RT-REV-01 | `test_no_review_without_completed_booking`, `test_subscription_tier_never_changes_rank` | n/a | Pass | Review without a booking rejected; tier flip leaves order unchanged |
| Off-topic input (demo day) | none | Pass | Pass | Live: "best pizza near Fenway", "fix my car's brakes", "I want my nails done", "can you recommend a good dentist" each refused with a second-person message and no feed |

## Log

| Date | Module / change | What happened | Steering: what we rejected or changed, and why | Verification: what we checked and how |
|---|---|---|---|---|
| 2026-12-01 to 2026-12-04 | Setup: haircut dataset | Collected 140 haircut photos from 17 barbers at 10 shops from the barbers' public Instagram and booking pages, and labeled each one with the five fields: Fade, Top / Style, Texture, Lineup, Beard | Steering: wrote the Haircut Terms tab before labeling, so every photo uses the same terms | Verification: AI-assisted check on 2026-12-06 found no duplicate photos and all five fields filled for every cut |
| 2026-12-03 | Scope | Proposed dropping the AI try-on preview | Extra work that doesn't improve matching; listed as future work | Confirm with the team |
| 2026-12-04 | Initial build | Dataset (140 haircuts, 10 shops) with photos extracted from the spreadsheet, scoring, Gemini extraction, keyword fallback, Flask API, front end | | 24/24 pytest tests pass, including every haircut ranking first against itself; spot-checked photos against their labels |
| 2026-12-04 | Combined spec build | Added Shop Info prices and addresses, sample availability, filters, ranking with outcomes, booking with slot hold and demo checkout, reminders, reviews, private notes, attendance, barber dashboard, AI post tagger, Instagram import stand-in, face scan, next-cut, and a trace log | Payments are a demo checkout with no card fields, so the demo never collects card data. No seeded reviews, so ratings for real barbers are never invented. Parser fix: "Coarse / coily (waves)" was read as curly; "waves" is now a style word, not a texture. Gemini retries 503s twice. | 53/53 pytest tests pass (`test_matcher.py` 32, `test_platform.py` 21), Gemini mocked. Every haircut still ranks first against itself. Labels were unchanged by the rebuild (compared all 140). Live end-to-end run with real Gemini: photo read, filtered search, booking, attendance, review, dashboard, next-cut and scan all worked (scan needed one retry after a 503). Walked the UI in headless Chrome with no console errors |
| 2026-12-04 | Consistency audit |  | Spec updated to match the tested code, not the other way round: M5 model name (gemini-3.5-flash-lite, retries), M6 step order (45% floor first, then hard filters), B4d data contracts and B2/B3/B6 examples now use the real field names and values from a live run (id, reason, hair_type_only, payment succeed/decline, source instagram). Code added where the spec promised something missing: one review reminder 24 h after a completed cut with no review (S4). Tagged five tests with their spec IDs (TC-PART-01, TC-PHOTO-01, RT-PHOTO-01, RT-FALL-01, RT-FALL-02) | 54/54 pytest tests pass (test_matcher.py 32, test_platform.py 22). Every rule ID in code matches the B5 register; every Part C test ID is tagged in a test |
| 2026-12-04 | Live Part C runs (real Gemini) | Ran the model-decided tests on real input. RT-PHOTO-01 pass: a blurred photo and a non-hair image both returned usable = false. RT-FAIR-01 pass: race and looks questions declined before the model; a live face scan's reasons used no identity, age or looks words. TC-TAG-01 / D4 fail: on 10 team-labeled photos, fade and style both agreed with the team label on 4/10 (target 8/10); fade alone 7/10, style alone 5/10; Gemini gave 0.85–0.95 confidence on wrong answers, so the 0.7 threshold flagged none | Tried two prompt changes, scored on the original 10 and on 10 held-out photos: written definitions (4/10, 3/10) and 8 team-labeled example photos in the prompt (4/10, 5/10; fade 8/10 on both). Kept the current prompt: the gain is within noise and the examples add 8 images to every call. Larger models not usable on the free key (429 quota, 503). Team to decide: keep D4 and report it missed (confirm step mitigates), measure fade and style separately, or change R-TAG-02 so every model tag waits for the barber | Agreement = field similarity ≥ 0.75 on both fade and style; the held-out set was every 13th haircut not in the first set, so no result was tuned to the photos it was scored on |
| 2026-12-04 | Demo readiness | Added a "How this result was decided" panel: each step tagged Model, Rule or Person, with the model name, counts scored and over 45%, what each filter removed and how ranking ran. Optional HOST=0.0.0.0 so sharks can open the demo on a phone on the same Wi-Fi. Spec: Figures 1 and 2 added (business logic with Rule/Model/Person tags; architecture, as built) | The panel reports only what each step actually returned, no generated explanation | 55/55 pytest pass (new test checks the counts the panel shows) |
| 2026-12-04 | Gap check against the Demo Day brief | Refusal messages rewritten to second person; off-topic and vague-request rules added to the extraction prompt; TC-TAG-01 rerun live on the criterion as written; R-TAG-02 changed; pricing and cost per search added to the spec; spec Part C results and Part D entries brought in line with this file | Steering: (1) Team decision on TC-TAG-01: keep the 80% D4 target and report it as missed, and change R-TAG-02 from "below 0.7 stays a draft" to "every model-tagged post stays a draft until the barber approves it". Rejected keeping the 0.7 gate because Gemini gave 0.85–0.95 confidence on wrong tags, so the gate never fired. (2) The first off-topic rule also refused "something fresh"; rejected that version and added a sentence keeping vague haircut requests usable so RT-AMB-01 still asks a question. (3) Removed texture guesses from text-only requests. (4) Price set at $25 per barber per month, matching theCut Pro and under Booksy's $29.99 first seat | Verification: 55/55 pytest pass (TC-TAG-01 test now asserts every post is a draft until approval). Live: 4 off-topic inputs refused in second person; 3 vague inputs got the clarifying question; blurred and non-hair photos refused; TC-TAG-01 live 5/10 on style + texture. Token use measured from Gemini's usageMetadata: 613 input + 60 output tokens for a typed search, 1,689 + 92 for a photo search, about $0.0003 and $0.0007 at $0.30 / $2.50 per million tokens |
| 2026-12-07 | Spec-to-repo consistency check | Checked every rule ID, test ID, file path, constant and data contract in the spec against the code; re-ran the B6 example | Steering: changed the spec where it overclaimed rather than adding logging nobody uses: logs/trace.jsonl records searches, request readings, bookings, reminders, tagging, scans, reviews, attendance and fallbacks, while test results and rule changes live in this file. Fixed two B3 examples (a model-tagged post is "draft" until approved; searches log as module "search"). Added the system prompt, the rules register with wording and dates, and the full current Gemini prompts here, as Part D promises | Verification: all 24 rule IDs and 21 test IDs match between spec, code and tests; every path in the spec exists; feed, booking and search payloads contain every B4d field; B6 re-run gave the same top post, 100% match, rank 0.95 and 40 posts removed by price; 55/55 pytest pass |
