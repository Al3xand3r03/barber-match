"""Look up map coordinates for each address on the spreadsheet's Shop Info tab.

Writes data/shop_locations.json ({address: {"lat": .., "lng": ..}}), which
build_dataset.py reads. Run it again only when an address changes; it uses
OpenStreetMap's Nominatim service (one request per second, per its usage policy).

Usage:
    python scripts/geocode_shops.py [path/to/spreadsheet.xlsx]
"""
import json
import sys
import time
from pathlib import Path

import openpyxl
import requests

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_XLSX = ROOT / "data" / "Data_for_MKTG_Barber_App.xlsx"
OUT = ROOT / "data" / "shop_locations.json"
URL = "https://nominatim.openstreetmap.org/search"


def addresses(path):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb["Shop Info"]
    rows = [r for r in ws.iter_rows(values_only=True) if any(c not in (None, "") for c in r)]
    start = next(i for i, r in enumerate(rows) if "Address" in [str(c).strip() for c in r if c])
    header = [str(c).strip() if c else "" for c in rows[start]]
    col = header.index("Address")
    return sorted({str(r[col]).strip() for r in rows[start + 1:] if len(r) > col and r[col]})


def geocode(address):
    r = requests.get(URL, params={"q": address, "format": "json", "limit": 1, "countrycodes": "us"},
                     headers={"User-Agent": "barber-match-class-demo/1.0"}, timeout=20)
    r.raise_for_status()
    hits = r.json()
    if not hits:
        return None
    return {"lat": round(float(hits[0]["lat"]), 5), "lng": round(float(hits[0]["lon"]), 5)}


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_XLSX
    known = json.loads(OUT.read_text()) if OUT.exists() else {}
    for address in addresses(path):
        if address in known:
            continue
        loc = geocode(address)
        # Nominatim sometimes misses a unit or ZIP; retry with the street and town only
        if loc is None and "," in address:
            loc = geocode(", ".join(address.split(",")[:2]))
        print(f"{address}: {loc}")
        if loc:
            known[address] = loc
        time.sleep(1.1)
    OUT.write_text(json.dumps(known, indent=2, sort_keys=True))
    print(f"Wrote {len(known)} locations to {OUT}")


if __name__ == "__main__":
    main()
