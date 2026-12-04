"""R-LOG-01: append-only trace of requests, fallbacks and decisions (logs/trace.jsonl).

Never write image data or private-note text here (R-PRIV-01, R-PRIV-02).
"""
import json
import logging
import threading
from pathlib import Path

from . import clock

log = logging.getLogger("barber-match")
_lock = threading.Lock()
PATH = Path(__file__).resolve().parent.parent / "logs" / "trace.jsonl"


def set_path(path):
    global PATH
    PATH = Path(path)


def event(module, **fields):
    entry = {"ts": clock.iso(clock.now()), "module": module, **fields}
    line = json.dumps(entry, default=str, ensure_ascii=False)
    log.info("trace %s", line)
    with _lock:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        with PATH.open("a") as f:
            f.write(line + "\n")
