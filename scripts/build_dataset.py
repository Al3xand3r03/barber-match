"""Convert the barber spreadsheet into data/haircuts.json and static/photos/*.jpg.

Each shop is a sheet. Rows whose first cell is blank and second cell has text are
the shop title (first one) or a barber name. Every block of five rows
(Fade, Top / Style, Texture, Lineup, Beard) describes up to five photos, one per
column. Each photo is embedded above its column, so a photo belongs to the first
block below it in the same column.

Usage:
    python scripts/build_dataset.py [path/to/spreadsheet.xlsx]
"""
import io
import json
import posixpath
import re
import sys
import zipfile
from pathlib import Path

import openpyxl
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_XLSX = ROOT / "data" / "Data_for_MKTG_Barber_App.xlsx"
OUT = ROOT / "data" / "haircuts.json"
PHOTO_DIR = ROOT / "static" / "photos"
PHOTO_MAX_PX = 640

FIELDS = {"Fade": "fade", "Top / Style": "style", "Texture": "texture", "Lineup": "lineup", "Beard": "beard"}
SKIP_SHEETS = {"Haircut Terms"}


def slug(text):
    s = "".join(c.lower() if c.isalnum() else "-" for c in text)
    return re.sub(r"-+", "-", s).strip("-")


def parse_sheet(ws):
    """Return haircuts with their sheet position (0-based fade row and column)."""
    shop = barber = None
    block, block_row = {}, None
    haircuts, photo_count = [], {}

    def flush():
        nonlocal block_row
        if not block:
            return
        width = max(len(v) for v in block.values())
        for col in range(width):
            values = {key: (str(block.get(key, [None] * width)[col] or "")).strip() for key in FIELDS.values()}
            if not any(values.values()):
                continue
            owner = barber or shop
            photo_count[owner] = photo_count.get(owner, 0) + 1
            haircuts.append({
                "id": f"{slug(shop)}-{slug(barber) + '-' if barber else ''}{photo_count[owner]}",
                "shop": shop, "barber": barber, "photo_number": photo_count[owner], "photo_url": None,
                **values,
                "_pos": (block_row, col + 1),
            })
        block.clear()
        block_row = None

    for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
        label = row[0] if row else None
        rest = list(row[1:])
        if label is None:
            text = rest[0] if rest else None
            if not text or str(text).startswith("Fill in"):
                continue
            flush()
            if shop is None:
                shop = str(text).strip()
            else:
                barber = str(text).strip()
            continue
        key = FIELDS.get(str(label).strip())
        if key is None:
            continue
        if key == "fade":
            flush()
            block_row = r_idx
        block[key] = rest
    flush()
    return haircuts


def sheet_images(z):
    """Yield (sheet_name, row, col, image_bytes) for every embedded picture."""
    rels_ns = r'Id="([^"]+)"[^>]*Target="([^"]+)"|Target="([^"]+)"[^>]*Id="([^"]+)"'

    def rels(path):
        base = posixpath.dirname(path)
        rel_path = posixpath.join(base, "_rels", posixpath.basename(path) + ".rels")
        if rel_path not in z.namelist():
            return {}
        out = {}
        for m in re.finditer(rels_ns, z.read(rel_path).decode()):
            rid, target = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
            out[rid] = posixpath.normpath(posixpath.join(base, target))
        return out

    wb = z.read("xl/workbook.xml").decode()
    wb_rels = rels("xl/workbook.xml")
    for m in re.finditer(r'<sheet [^>]*?name="([^"]+)"[^>]*?r:id="([^"]+)"', wb):
        name = m.group(1).replace("&amp;", "&").replace("&apos;", "'")
        sheet_path = wb_rels[m.group(2)]
        for drawing in rels(sheet_path).values():
            if "drawings/" not in drawing:
                continue
            d_rels = rels(drawing)
            xml = z.read(drawing).decode()
            for a in re.finditer(r"<xdr:(?:one|two)CellAnchor.*?</xdr:(?:one|two)CellAnchor>", xml, re.S):
                frm = re.search(r"<xdr:from><xdr:col>(\d+)</xdr:col>.*?<xdr:row>(\d+)</xdr:row>", a.group(0), re.S)
                emb = re.search(r'r:embed="([^"]+)"', a.group(0))
                if frm and emb:
                    yield name, int(frm.group(2)), int(frm.group(1)), z.read(d_rels[emb.group(1)])


def save_photo(data, path):
    img = Image.open(io.BytesIO(data)).convert("RGB")
    img.thumbnail((PHOTO_MAX_PX, PHOTO_MAX_PX))
    img.save(path, "JPEG", quality=82, optimize=True)


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_XLSX
    wb = openpyxl.load_workbook(path)
    by_sheet, haircuts = {}, []
    for ws in wb.worksheets:
        if ws.title in SKIP_SHEETS:
            continue
        cuts = parse_sheet(ws)
        by_sheet[ws.title] = cuts
        haircuts.extend(cuts)

    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    for old in PHOTO_DIR.glob("*.jpg"):
        old.unlink()
    matched = unmatched = 0
    with zipfile.ZipFile(path) as z:
        for sheet, row, col, data in sheet_images(z):
            # the photo's haircut: same column, first block starting at or below the photo
            candidates = [h for h in by_sheet.get(sheet, []) if h["_pos"][1] == col and h["_pos"][0] >= row]
            if not candidates:
                unmatched += 1
                continue
            h = min(candidates, key=lambda c: c["_pos"][0])
            if h["photo_url"]:
                unmatched += 1
                continue
            save_photo(data, PHOTO_DIR / f"{h['id']}.jpg")
            h["photo_url"] = f"/photos/{h['id']}.jpg"
            matched += 1

    for h in haircuts:
        h.pop("_pos")
    OUT.write_text(json.dumps(haircuts, indent=2, ensure_ascii=False))
    shops = {h["shop"] for h in haircuts}
    barbers = {(h["shop"], h["barber"]) for h in haircuts if h["barber"]}
    print(f"Wrote {len(haircuts)} haircuts from {len(shops)} shops and {len(barbers)} named barbers to {OUT}")
    print(f"Photos: {matched} matched, {unmatched} unmatched, "
          f"{sum(1 for h in haircuts if not h['photo_url'])} haircuts without a photo")


if __name__ == "__main__":
    main()
