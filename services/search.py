"""M6 Filter service and M7 Ranking service.

1. Score every live post against the customer's five attributes (fixed rule, R-MATCH-01).
2. Drop posts under 45% (R-FILT-01); if none are left, suggest clearing a field (R-FILT-02).
3. Apply the customer's hard filters: budget, distance, an open slot in their time window,
   and optionally their own hair type. Never relax them silently (R-FILT-03).
4. Rank: 0.90 x match + 0.06 x outcome + 0.04 x proximity (R-RANK-01). Outcome is the barber's
   average rating on reviewed cuts similar to this request; proximity falls from 1 at the
   customer's location to 0 at 10 miles. Both are a neutral 0.5 when there is no data.
   If ranking fails, sort by distance then rating and log it (R-RANK-02).
"""
import json
from collections import defaultdict
from datetime import timedelta

from matcher import FIELDS, parse_all
from matcher.score import FEED_SIZE, MIN_SCORE, POSTS_PER_BARBER, TOP_BARBERS, reason, score_haircut, sim_texture

from . import clock, db, geo, trace

W_MATCH, W_OUTCOME, W_PROXIMITY = 0.90, 0.06, 0.04
SIMILAR_CUT = 0.70        # a reviewed cut counts as "similar" at 70% match or more
PROXIMITY_RANGE_MI = 10
HAIR_TYPE_MATCH = 0.85    # "only my hair type": texture similarity needed
DEFAULT_DAYS_AHEAD = 7
NEUTRAL = 0.5

_index = {"version": None, "posts": [], "feats": [], "by_id": {}}


def get_index(conn):
    """Live posts joined with their barber profile, plus parsed features. Rebuilt when posts change."""
    if _index["version"] != db.posts_version():
        rows = conn.execute(
            "SELECT p.*, b.shop, b.barber, b.price, b.service, b.minutes, b.neighborhood, b.address,"
            " b.lat, b.lng FROM posts p JOIN barbers b ON b.id = p.barber_id"
            " WHERE p.status = 'live' ORDER BY p.sort, p.created, p.id").fetchall()
        posts = [dict(r) for r in rows]
        _index.update(version=db.posts_version(), posts=posts,
                      feats=[parse_all(p) for p in posts], by_id={p["id"]: i for i, p in enumerate(posts)})
    return _index


def features_of(post_id):
    i = _index["by_id"].get(post_id)
    return _index["feats"][i] if i is not None else None


# ---------- filters ----------
def parse_filters(raw):
    raw = raw or {}
    f = {"max_price": None, "origin": None, "radius_mi": None, "window": None, "hair_type_only": False}
    try:
        if raw.get("max_price") not in (None, ""):
            f["max_price"] = float(raw["max_price"])
        if raw.get("radius_mi") not in (None, ""):
            f["radius_mi"] = float(raw["radius_mi"])
    except (TypeError, ValueError):
        raise ValueError("Budget and distance must be numbers.")
    origin = raw.get("origin")
    if isinstance(origin, dict) and origin.get("lat") is not None and origin.get("lng") is not None:
        f["origin"] = {"lat": float(origin["lat"]), "lng": float(origin["lng"]),
                       "label": str(origin.get("label") or "your location")[:60]}
    if f["radius_mi"] is not None and f["origin"] is None:
        f["origin"] = dict(geo.DEFAULT_ORIGIN)
    w = raw.get("window") or {}
    day = (w.get("day") or "any").strip()
    after, before = (w.get("after") or "").strip() or None, (w.get("before") or "").strip() or None
    if day != "any" or after or before:
        f["window"] = {"day": day, "after": after, "before": before}
    f["hair_type_only"] = bool(raw.get("hair_type_only"))
    return f


def _days(window, now):
    today = now.replace(hour=0, minute=0)
    day = (window or {}).get("day", "any")
    if day == "today":
        return [today]
    if day == "tomorrow":
        return [today + timedelta(days=1)]
    if day == "weekend":
        return [today + timedelta(days=d) for d in range(DEFAULT_DAYS_AHEAD) if (today + timedelta(days=d)).weekday() >= 5]
    if day not in ("any", None):
        try:
            return [clock.parse(day + "T00:00")]
        except ValueError:
            raise ValueError("Pick a valid day.")
    return [today + timedelta(days=d) for d in range(DEFAULT_DAYS_AHEAD)]


def in_window(start, window, days):
    """True if a slot start (datetime) falls on one of `days` and between after / before."""
    if start.replace(hour=0, minute=0) not in days:
        return False
    hm = start.strftime("%H:%M")
    if window and window.get("after") and hm < window["after"]:
        return False
    if window and window.get("before") and hm >= window["before"]:
        return False
    return True


def open_slots_by_barber(conn, now, until):
    """Open (or expired-hold) future slots, earliest first, per barber."""
    rows = conn.execute(
        "SELECT barber_id, start FROM slots WHERE start > ? AND start < ?"
        " AND (status = 'open' OR (status = 'held' AND hold_expires < ?)) ORDER BY start",
        (clock.iso(now), clock.iso(until), clock.iso(now))).fetchall()
    out = defaultdict(list)
    for r in rows:
        out[r["barber_id"]].append(clock.parse(r["start"]))
    return out


# ---------- outcomes ----------
def barber_ratings(conn):
    """Overall average rating per barber (used by the fallback order)."""
    return {r["barber_id"]: (r["avg"], r["n"]) for r in conn.execute(
        "SELECT barber_id, AVG(rating) AS avg, COUNT(*) AS n FROM reviews GROUP BY barber_id")}


def similar_outcomes(conn, customer_feats):
    """Per barber: average rating and count over reviewed cuts at least 70% similar to this request."""
    acc = defaultdict(list)
    for r in conn.execute("SELECT barber_id, post_id, rating FROM reviews"):
        feats = features_of(r["post_id"])
        if feats is None:
            continue
        s, _ = score_haircut(customer_feats, feats)
        if s >= SIMILAR_CUT:
            acc[r["barber_id"]].append(r["rating"])
    return {b: (sum(v) / len(v), len(v)) for b, v in acc.items()}


def rank(items):
    """R-RANK-01: fit, outcome history and distance only. Never subscription or payment."""
    for it in items:
        avg = it["rating_similar"]
        outcome = (avg - 1) / 4 if avg is not None else NEUTRAL
        d = it["distance_mi"]
        proximity = max(0.0, 1 - d / PROXIMITY_RANGE_MI) if d is not None else NEUTRAL
        it["rank_score"] = round(W_MATCH * it["score"] + W_OUTCOME * outcome + W_PROXIMITY * proximity, 4)
    return sorted(items, key=lambda it: (-it["rank_score"], it["id"]))


def fallback_order(items, ratings):
    """R-RANK-02: distance, then the barber's overall rating."""
    for it in items:
        it["rank_score"] = None
    return sorted(items, key=lambda it: (
        it["distance_mi"] if it["distance_mi"] is not None else float("inf"),
        -(ratings.get(it["barber_id"], (0, 0))[0] or 0), -it["score"], it["id"]))


# ---------- explanation ----------
def _when(dt):
    return dt.strftime("%a %b %-d, %-I:%M %p")


def why_this(attributes, it, sims):
    """R-EXPL-01: one line naming the matched style / fade, hair type and price. No private data."""
    base = reason(attributes, it, sims).rstrip(".")
    hair = f"{it['texture'].lower()} hair" if it.get("texture") and "hair texture" not in base else None
    bits = [base, hair,
            f"${it['price']:.0f}" if it.get("price") is not None else None]
    if it.get("distance_mi") is not None:
        bits.append(f"{it['distance_mi']:.1f} mi")
    if it.get("next_slot"):
        bits.append("open " + _when(clock.parse(it["next_slot"])))
    if it.get("rating_similar") is not None:
        n = it["rating_count"]
        bits.append(f"rated {it['rating_similar']:.1f} on {n} similar cut{'s' if n != 1 else ''}")
    return " · ".join(b for b in bits if b)


# ---------- main entry ----------
def run(conn, attributes, raw_filters=None, customer_id=None, rank_fn=None, min_score=MIN_SCORE,
        feed_size=FEED_SIZE, save=True):
    rank_fn = rank_fn or rank
    attributes = {f: (str(attributes.get(f) or "")).strip()[:120] for f in FIELDS}
    filters = parse_filters(raw_filters)
    customer = parse_all(attributes)
    result = {"status": "ok", "customer_attributes": attributes, "feed": [], "top_barbers": [],
              "ranking_mode": "rule", "filters": _public_filters(filters), "removed": {}, "message": None}

    if all(customer[f] is None for f in FIELDS):
        result.update(status="empty", message="Describe the cut you want or upload a photo first.")
        return _finish(conn, result, customer_id, save)
    if filters["hair_type_only"] and customer["texture"] is None:
        raise ValueError("Pick your hair texture to show only work on your hair type.")

    idx = get_index(conn)
    now = clock.now()
    days = _days(filters["window"], now)
    slots = open_slots_by_barber(conn, now, max(days) + timedelta(days=1))
    outcomes = similar_outcomes(conn, customer)

    matched = []
    for post, feats in zip(idx["posts"], idx["feats"]):
        s, sims = score_haircut(customer, feats)
        if s >= min_score:
            matched.append((s, sims, post, feats))
    result.update(scored=len(idx["posts"]), matched=len(matched), min_score=min_score)
    if not matched:
        result.update(status="no_match", message=(
            "No close matches. Try leaving a field blank (for example beard or lineup) "
            "or loosening the fade or length."))
        return _finish(conn, result, customer_id, save)

    removed = {"price": 0, "distance": 0, "time": 0, "hair_type": 0}
    eligible = []
    for s, sims, post, feats in matched:
        origin = filters["origin"]
        dist = (round(geo.miles(origin["lat"], origin["lng"], post["lat"], post["lng"]), 1)
                if origin and post["lat"] is not None else None)
        barber_slots = slots.get(post["barber_id"], [])
        in_win = [t for t in barber_slots if in_window(t, filters["window"], days)]
        ok = True
        if filters["max_price"] is not None and (post["price"] is None or post["price"] > filters["max_price"]):
            removed["price"] += 1
            ok = False
        if filters["radius_mi"] is not None and (dist is None or dist > filters["radius_mi"]):
            removed["distance"] += 1
            ok = False
        if filters["window"] and not in_win:
            removed["time"] += 1
            ok = False
        if filters["hair_type_only"] and (feats["texture"] is None
                                          or sim_texture(customer["texture"], feats["texture"]) < HAIR_TYPE_MATCH):
            removed["hair_type"] += 1
            ok = False
        if not ok:
            continue
        avg, n = outcomes.get(post["barber_id"], (None, 0))
        eligible.append({
            **{k: post[k] for k in ("id", "barber_id", "shop", "barber", "photo_url", "price", "service",
                                    "minutes", "neighborhood", "address", "lat", "lng", *FIELDS)},
            "score": round(s, 3), "match_pct": round(s * 100), "field_scores": sims,
            "distance_mi": dist, "next_slot": clock.iso(in_win[0]) if in_win else None,
            "rating_similar": round(avg, 2) if avg is not None else None, "rating_count": n,
            "_sims": sims,
        })
    result["removed"] = {k: v for k, v in removed.items() if v}

    if not eligible:
        result.update(status="filtered_out", message=_widen_message(len(matched), result["removed"], filters))
        return _finish(conn, result, customer_id, save)

    try:
        ranked = rank_fn(eligible)
    except Exception as e:  # R-RANK-02
        trace.event("ranking", fallback_used=True, error=str(e)[:200])
        ranked = fallback_order(eligible, barber_ratings(conn))
        result["ranking_mode"] = "fallback"

    # top barbers: mean of each barber's best 3 match scores among eligible posts
    by_barber = defaultdict(list)
    for it in ranked:
        by_barber[it["barber_id"]].append(it)
    barber_scores = []
    for bid, its in by_barber.items():
        best = sorted((i["score"] for i in its), reverse=True)[:POSTS_PER_BARBER]
        first = its[0]
        barber_scores.append({
            "barber_id": bid, "shop": first["shop"], "barber": first["barber"],
            "score": round(sum(best) / len(best), 3), "match_pct": round(100 * sum(best) / len(best)),
            "posts": len(its), "best_post_id": max(its, key=lambda i: i["score"])["id"],
            "price": first["price"], "distance_mi": first["distance_mi"], "neighborhood": first["neighborhood"],
            "rating_similar": first["rating_similar"], "rating_count": first["rating_count"]})
    barber_scores.sort(key=lambda b: (-b["score"], b["barber_id"]))
    rank_of = {b["barber_id"]: i + 1 for i, b in enumerate(barber_scores)}

    feed = []
    for it in ranked[:feed_size]:
        sims = it.pop("_sims")
        it["reason"] = why_this(attributes, it, sims)
        it["barber_rank"] = rank_of[it["barber_id"]]
        feed.append(it)
    for it in ranked[feed_size:]:
        it.pop("_sims", None)
    result.update(feed=feed, top_barbers=barber_scores[:TOP_BARBERS], eligible=len(ranked))
    if result["ranking_mode"] == "fallback":
        result["message"] = "Sorted by distance and rating while the ranking service is unavailable."
    return _finish(conn, result, customer_id, save)


FILTER_WORDS = {"price": "over your budget", "distance": "too far away",
                "time": "with no open slot in your time window", "hair_type": "not on your hair type"}


def _widen_message(n_matched, removed, filters):
    parts = [f"{n} {FILTER_WORDS[k]}" for k, n in removed.items()]
    return (f"{n_matched} haircuts match your cut, but none pass all your filters: "
            + "; ".join(parts) + ". Which filter would you like to widen?")


def _public_filters(f):
    return {"max_price": f["max_price"], "radius_mi": f["radius_mi"], "origin": f["origin"],
            "window": f["window"], "hair_type_only": f["hair_type_only"]}


def _finish(conn, result, customer_id, save):
    if save:
        conn.execute("INSERT INTO searches (customer_id, attributes, filters, status, results, created)"
                     " VALUES (?,?,?,?,?,?)",
                     (customer_id, json.dumps(result["customer_attributes"]), json.dumps(result["filters"]),
                      result["status"], len(result["feed"]), clock.iso(clock.now())))
    trace.event("search", status=result["status"], ranking_mode=result["ranking_mode"],
                results=len(result["feed"]), removed=result["removed"], attributes=result["customer_attributes"],
                filters=result["filters"])
    return result
