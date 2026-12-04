"""Keyword fallback (R-FALL-01): turns a typed description into the five attributes
when Gemini is not configured or fails. Photos need Gemini; text does not.
"""
import re

FADE_RE = re.compile(
    r"\b(very low|mid-low|mid-high|mid high|low|mid|high|light)?\s*(skin |burst |shadow |drop )?(fade|taper)\b")
STYLE_WORDS = ["comb over", "combover", "slick back", "slicked back", "buzz", "wave", "waves", "curly top",
               "afro", "braid", "dread", "locs", "mullet", "high top", "undercut", "mod cut", "fringe",
               "crop", "ponytail", "man bun", "middle part", "side part", "hard part", "textured", "messy",
               "design", "short", "medium-short", "medium-long", "medium", "long", "top"]
TEXTURE_WORDS = {"straight": "Straight", "wavy": "Wavy", "curly": "Curly", "coily": "Coarse / coily",
                 "coarse": "Coarse / coily", "kinky": "Coarse / coily", "4c": "Coarse / coily"}


def extract_from_text(description):
    t = (description or "").lower().replace("mid high", "mid-high").replace("combover", "comb over")
    out = {"fade": None, "style": None, "texture": None, "lineup": None, "beard": None}
    if not t.strip():
        return out

    if "bald" in t:
        out.update(fade="Bald", style="Bald", texture="Bald")
        return out
    if "no fade" in t or "scissor" in t:
        out["fade"] = "No fade, scissor cut" if "scissor" in t else "No fade"
    else:
        m = FADE_RE.search(t)
        if m:
            height, mod, kind = m.group(1), (m.group(2) or "").strip(), m.group(3)
            mod = "" if mod == "drop" else mod
            out["fade"] = " ".join(w for w in [height, mod, kind] if w).capitalize()

    # style text = description minus the fade, texture, lineup and beard phrases
    style_text = FADE_RE.sub(" ", t.replace("no fade", " ")).replace("medium long", "medium-long").replace("medium short", "medium-short")
    style_text = re.sub(r"\b(straight|wavy|curly|coily|coarse|kinky|4c)\s+hair\b", " ", style_text)
    style_text = re.sub(r"\bbeard\b[^,.;]*|\bno c[ -]cup\b|\bc[ -]cup\b|\b(line|edge|shape) ?up\b", " ", style_text)
    style_text = re.sub(r"\b(i|i'd|want|would|like|to|get|a|an|the|my|with|and|on|please|some|kind of|hair)\b",
                        " ", style_text)
    style_text = re.sub(r"\s+", " ", style_text).strip(" ,.;")
    style_text = re.sub(r"\s+,", ",", style_text)
    style_text = style_text[:1].upper() + style_text[1:]
    style_bits = [w for w in STYLE_WORDS if re.search(r"\b" + re.escape(w), style_text)]
    if style_bits:
        out["style"] = style_text  # the feature parser picks out the known style terms

    textures = [v for k, v in TEXTURE_WORDS.items() if k in t]
    if "braid" in t:
        textures = ["Braids"]
    elif "dread" in t or "locs" in t:
        textures = ["Dreads"]
    if textures:
        out["texture"] = " / ".join(dict.fromkeys(textures))
        if "textured" in t and textures[0] not in ("Braids", "Dreads"):
            out["texture"] += ", textured"

    lineup_bits = []
    if "c cup" in t or "c-cup" in t:
        lineup_bits.append("no C cup" if re.search(r"no c[ -]cup", t) else "C cup")
    if "line up" in t or "lineup" in t or "edge up" in t or "shape up" in t:
        if "beard" not in t.split("line")[0][-15:]:
            lineup_bits.insert(0, "Front, all around" if "all around" in t else "Front")
    if lineup_bits:
        out["lineup"] = ", ".join(lineup_bits)

    if "no beard" in t or "clean shaven" in t or "clean-shaven" in t:
        out["beard"] = "No beard"
    elif "beard" in t:
        bits = []
        if re.search(r"beard (fade|faded)|fade(d)? (the |my )?beard", t):
            bits.append("Fade")
        if re.search(r"beard (line ?up|lined)|line ?up (the |my )?beard", t):
            bits.append("lineup")
        out["beard"] = " + ".join(bits).capitalize() if bits else ("Light beard" if "light beard" in t else "Beard")
    return out
