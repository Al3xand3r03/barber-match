"""Turn the five text attributes (Fade, Top / Style, Texture, Lineup, Beard) into
structured features that can be compared.

The same parser runs on barber haircuts and on customer attributes from Gemini,
so both sides are compared in the same terms (see data/Haircut Terms tab).
"""
import re

FIELDS = ["fade", "style", "texture", "lineup", "beard"]

# ---------- Fade ----------
HEIGHTS = [  # order matters: longest phrases first
    ("very low", 0.5), ("mid-low", 1.5), ("mid-high", 2.5),
    ("light", 1.0), ("low", 1.0), ("mid", 2.0), ("high", 3.0),
]


def parse_fade(text):
    t = (text or "").lower().strip()
    if not t:
        return None
    if "bald" in t:
        return {"kind": "bald", "height": None, "mods": set()}
    if "no fade" in t or "scissor" in t or ("fade" not in t and "taper" not in t):
        return {"kind": "none", "height": None, "mods": set()}
    kind = "fade" if "fade" in t else "taper"
    # "Tight sides, taper back" / "Mid shadow fade, taper back": use the first type named
    if "fade" in t and "taper" in t:
        kind = "fade" if t.index("fade") < t.index("taper") else "taper"
    height = None
    for word, value in HEIGHTS:
        if re.search(r"\b" + re.escape(word) + r"\b", t):
            height = value
            break
    mods = set()
    if "skin" in t and "no skin" not in t:
        mods.add("skin")
    for m in ("burst", "shadow"):
        if m in t:
            mods.add(m)
    return {"kind": kind, "height": height, "mods": mods}


# ---------- Top / Style ----------
CORE_STYLES = [
    ("comb over", "comb over"), ("slick back", "slick back"), ("slicked back", "slick back"),
    ("buzz", "buzz cut"), ("wave", "wave cut"), ("curly top", "curly top"),
    ("curly mullet", "mullet"), ("afro", "afro"), ("braid", "braids"), ("dread", "dreads"),
    ("loc", "dreads"), ("mullet", "mullet"), ("high top", "high top"), ("undercut", "undercut"),
    ("mod cut", "mod cut"), ("fringe", "fringe"), ("crop", "fringe"), ("ponytail", "ponytail"),
    ("man bun", "ponytail"), ("bun", "ponytail"), ("bald", "bald"), ("flip", "flip"),
]
DETAILS = [
    ("messy", "messy"), ("textured", "textured"), ("design", "design"), ("hard part", "hard part"),
    ("middle part", "middle part"), ("side part", "side part"), ("70/30", "side part"),
    ("parted", "side part"), ("bulk", "bulk"), ("dyed", "dyed"),
]
LENGTHS = [("medium-short", 1.5), ("medium-long", 2.5), ("short", 1.0), ("medium", 2.0), ("long", 3.0)]


def parse_style(text):
    t = (text or "").lower().strip()
    if not t:
        return None
    core = {name for key, name in CORE_STYLES if key in t}
    if "middle part" in t and not core:
        core.add("middle part")
    if not core:
        core.add("classic top")  # e.g. "Medium top", "Short top"
    details = {name for key, name in DETAILS if key in t}
    length = None
    if "buzz" in core or "buzz" in t:
        length = 0.5
    if "bald" in core:
        length = 0.0
    if length is None:
        for word, value in LENGTHS:
            if re.search(r"\b" + re.escape(word) + r"\b", t):
                length = value
                break
    return {"core": core, "details": details, "length": length}


# ---------- Texture ----------
SPECIAL_TEXTURES = ("braids", "dreads", "bald")


def parse_texture(text):
    t = (text or "").lower().strip()
    if not t:
        return None
    textured = "textured" in t
    for s in SPECIAL_TEXTURES:
        if s.rstrip("s") in t:
            return {"special": s, "scale": None, "textured": textured}
    scale = []
    if "straight" in t:
        scale.append(0.0)
    if re.search(r"\bwavy\b", t):  # "Coarse / coily (waves)" is coily hair styled in waves, not wavy hair
        scale.append(1.0)
    if "curl" in t:
        scale.append(2.0)
    if "coil" in t or "coarse" in t or "kink" in t:
        scale.append(3.0)
    value = sum(scale) / len(scale) if scale else None
    return {"special": None, "scale": value, "textured": textured}


# ---------- Lineup ----------
LINEUP_TOKENS = [
    ("front + all around", ["front", "all around"]), ("all around", ["all around"]),
    ("front", ["front"]), ("sides", ["sides"]), ("natural", ["natural"]), ("lined up", ["lined up"]),
    ("sideburn", ["sideburns"]), ("back", ["back"]),
]


def parse_lineup(text):
    t = (text or "").lower().strip()
    if not t:
        return None
    tokens = set()
    rest = t
    for key, toks in LINEUP_TOKENS:
        if key in rest:
            tokens.update(toks)
            rest = rest.replace(key, " ")
    if t in ("none", "no lineup", "no line up"):
        tokens = {"none"}
    c_cup = None
    if "no c cup" in t:
        c_cup = False
    elif "c cup" in t:
        c_cup = True
    if not tokens and c_cup is None:
        tokens = {"none"}
    return {"tokens": tokens, "c_cup": c_cup}


# ---------- Beard ----------
def parse_beard(text):
    t = (text or "").lower().strip()
    if not t:
        return None
    if "no beard" in t or t == "none":
        return {"beard": False, "light": False, "fade": False, "lineup": False}
    no_fade = "no fade" in t
    no_lineup = "no lineup" in t or "/ lineup" in t and "no fade" in t
    return {
        "beard": True,
        "light": "light" in t,
        "fade": "fade" in t and not no_fade,
        "lineup": "lineup" in t and not no_lineup,
    }


PARSERS = {
    "fade": parse_fade,
    "style": parse_style,
    "texture": parse_texture,
    "lineup": parse_lineup,
    "beard": parse_beard,
}


def parse_all(attrs):
    """attrs: dict with any of the five text fields. Returns {field: features or None}."""
    return {f: PARSERS[f](attrs.get(f)) for f in FIELDS}
