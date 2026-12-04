"""Compare a customer's attributes to every barber haircut and rank them.

Scoring is a rule, not an AI call: each field gets a 0-1 similarity, and the
match score is the weighted average over the fields the customer specified.
"""
from collections import defaultdict

from .features import FIELDS, parse_all

WEIGHTS = {"style": 0.40, "fade": 0.30, "texture": 0.15, "lineup": 0.10, "beard": 0.05}
MIN_SCORE = 0.45      # posts below this are not shown (R-FILT-01)
FEED_SIZE = 20
TOP_BARBERS = 5
POSTS_PER_BARBER = 3  # barber score = mean of their best 3 posts


def _closeness(a, b, spread):
    """1 when equal, falling to 0 at `spread` apart. Both unknown = equal; one unknown = partial."""
    if a is None and b is None:
        return 1.0
    if a is None or b is None:
        return 0.6
    return max(0.0, 1 - abs(a - b) / spread)


def _jaccard(a, b):
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def sim_fade(c, p):
    if c["kind"] in ("none", "bald") or p["kind"] in ("none", "bald"):
        if c["kind"] == p["kind"]:
            return 1.0
        # a very low taper is close to no fade
        if {c["kind"], p["kind"]} == {"none", "taper"}:
            h = c["height"] if c["kind"] == "taper" else p["height"]
            return 0.4 if (h is not None and h <= 1.0) else 0.2
        return 0.0
    kind = 1.0 if c["kind"] == p["kind"] else 0.5
    height = _closeness(c["height"], p["height"], 2)
    mods = _jaccard(c["mods"], p["mods"])
    return 0.25 * kind + 0.5 * height + 0.25 * mods


def sim_style(c, p):
    core = _jaccard(c["core"], p["core"])
    details = _jaccard(c["details"], p["details"])
    length = _closeness(c["length"], p["length"], 2)
    return 0.65 * core + 0.10 * details + 0.25 * length


def sim_texture(c, p):
    if c["special"] or p["special"]:
        if c["special"] == p["special"]:
            return 1.0
        # braids / dreads are usually done on coily or curly hair
        other = p if c["special"] else c
        if (c["special"] or p["special"]) in ("braids", "dreads") and other["scale"] is not None:
            return 0.5 if other["scale"] >= 2 else 0.1
        return 0.0
    base = _closeness(c["scale"], p["scale"], 2)
    bonus = 1.0 if c["textured"] == p["textured"] else 0.85
    return base * bonus


def sim_lineup(c, p):
    tokens = _jaccard(c["tokens"], p["tokens"]) if (c["tokens"] or p["tokens"]) else 1.0
    if c["c_cup"] == p["c_cup"]:
        cup = 1.0
    elif c["c_cup"] is None or p["c_cup"] is None:
        cup = 0.6
    else:
        cup = 0.0
    return 0.7 * tokens + 0.3 * cup


def sim_beard(c, p):
    if c["beard"] != p["beard"]:
        return 0.0
    if not c["beard"]:
        return 1.0
    parts = [c["fade"] == p["fade"], c["lineup"] == p["lineup"], c["light"] == p["light"]]
    return 0.4 + 0.6 * sum(parts) / len(parts)


SIMS = {"fade": sim_fade, "style": sim_style, "texture": sim_texture,
        "lineup": sim_lineup, "beard": sim_beard}

LABELS = {"fade": "fade", "style": "style", "texture": "hair texture",
          "lineup": "lineup", "beard": "beard work"}


def score_haircut(customer_feats, haircut_feats):
    """Return (score 0-1, {field: similarity}) over the fields the customer gave."""
    sims = {}
    total_w = 0.0
    total = 0.0
    for f in FIELDS:
        c, p = customer_feats.get(f), haircut_feats.get(f)
        if c is None:
            continue
        s = SIMS[f](c, p) if p is not None else 0.0
        sims[f] = round(s, 3)
        total += WEIGHTS[f] * s
        total_w += WEIGHTS[f]
    if total_w == 0:
        return 0.0, sims
    return total / total_w, sims


def reason(customer, haircut, sims):
    """One plain sentence explaining the match (R-EXPL-01)."""
    strong = [f for f in ("style", "fade", "texture", "lineup", "beard") if sims.get(f, 0) >= 0.85]
    close = [f for f in ("style", "fade", "texture") if 0.6 <= sims.get(f, 0) < 0.85]
    parts = []
    if strong:
        bits = [f"{LABELS[f]} ({haircut[f].lower()})" for f in strong[:2]]
        parts.append("Same " + " and ".join(bits))
    if close:
        f = close[0]
        parts.append(f"similar {LABELS[f]} ({haircut[f].lower()})")
    if not parts:
        return "Partial match on your requested cut."
    sentence = ", ".join(parts)
    return sentence[0].upper() + sentence[1:] + "."


class Matcher:
    def __init__(self, haircuts):
        self.haircuts = haircuts
        self.features = [parse_all(h) for h in haircuts]

    def match(self, attributes, feed_size=FEED_SIZE, min_score=MIN_SCORE):
        attributes = {f: (attributes.get(f) or "").strip() for f in FIELDS}
        customer = parse_all(attributes)
        if all(customer[f] is None for f in FIELDS):
            return {"status": "empty", "message": "Describe the cut you want or upload a photo first.",
                    "feed": [], "top_barbers": []}

        scored = []
        for h, feats in zip(self.haircuts, self.features):
            s, sims = score_haircut(customer, feats)
            scored.append((s, sims, h))
        scored.sort(key=lambda x: (-x[0], x[2]["id"]))

        # barber / shop ranking: mean of each barber's best posts
        by_barber = defaultdict(list)
        for s, _, h in scored:
            by_barber[(h["shop"], h["barber"])].append(s)
        barber_scores = {}
        for key, scores in by_barber.items():
            best = sorted(scores, reverse=True)[:POSTS_PER_BARBER]
            barber_scores[key] = sum(best) / len(best)
        ranked_barbers = sorted(barber_scores.items(), key=lambda kv: -kv[1])
        barber_rank = {key: i + 1 for i, (key, _) in enumerate(ranked_barbers)}

        feed = []
        for s, sims, h in scored:
            if s < min_score or len(feed) >= feed_size:
                break
            feed.append({
                **h,
                "score": round(s, 3),
                "match_pct": round(s * 100),
                "field_scores": sims,
                "barber_rank": barber_rank[(h["shop"], h["barber"])],
                "reason": reason(attributes, h, sims),
            })

        top = []
        for (shop, barber), s in ranked_barbers[:TOP_BARBERS]:
            best_post = next(h for _, _, h in scored if h["shop"] == shop and h["barber"] == barber)
            top.append({"shop": shop, "barber": barber, "score": round(s, 3),
                        "match_pct": round(s * 100), "best_post_id": best_post["id"],
                        "posts": len(by_barber[(shop, barber)])})

        if not feed:
            return {"status": "no_match", "feed": [], "top_barbers": top,
                    "message": "No close matches. Try leaving a field blank (for example beard or lineup) "
                               "or loosening the fade or length."}
        return {"status": "ok", "customer_attributes": attributes, "feed": feed, "top_barbers": top}
