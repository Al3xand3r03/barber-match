# Trace (spec sheet Part D)

A running log of the system prompt, rules, test results and team decisions. Add an entry after every work session.

## Current rules
R-TAG-01, R-MATCH-01, R-FILT-01 (45% minimum), R-FILT-02, R-EXPL-01, R-PHOTO-01, R-PRIV-02, R-ETH-01, R-FAIR-01, R-FALL-01, R-PERF-01. See spec section B5.

## Current scoring
Weights: Style 0.40, Fade 0.30, Texture 0.15, Lineup 0.10, Beard 0.05. Minimum score 0.45. Feed size 20. Barber score = mean of best 3 haircuts. (`matcher/score.py`)

## Gemini extraction prompt
See `PROMPT` and `HAIRCUT_TERMS` in `matcher/gemini.py`. Record the before and after versions here whenever either changes.

## Log

| Date | Module / change | What happened | Steering: what we rejected or changed, and why | Verification: what we checked and how |
|---|---|---|---|---|
| 2026-12-03 | Scope | Proposed dropping the AI try-on preview | Extra work that doesn't improve matching; listed as future work | Confirm with the team |
| 2026-12-04 | Initial build | Dataset (140 haircuts, 10 shops) with photos extracted from the spreadsheet, scoring, Gemini extraction, keyword fallback, Flask API, front end | | 24/24 pytest tests pass, including every haircut ranking first against itself; spot-checked photos against their labels |
| | | | | |
