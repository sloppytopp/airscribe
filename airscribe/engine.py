"""Run the ticked decoders over a recording and write everything out."""
import json
import math
import os
import time

from PIL import Image

from .analyze import Signal
from .decoders import REGISTRY
from .decoders.base import Context
from .report import write_report

MANUAL_MODES = ("wfm", "nfm", "am", "usb", "lsb")


def manual_signals(rec, boxes, notes):
    out = []
    for i, box in enumerate(boxes or []):
        try:
            offset, width, mode = float(box["offset"]), float(box["width"]), box["mode"]
            ok = (abs(offset) <= rec.sample_rate / 2 and 0 < width <= rec.sample_rate
                  and mode in MANUAL_MODES)
        except (KeyError, TypeError, ValueError):
            ok = False
        if not ok or not (math.isfinite(offset) and math.isfinite(width)):
            notes.append(f"Hand-drawn box {i + 1} was not usable and was left out.")
            continue
        out.append(Signal(101 + i, offset, offset - width / 2, offset + width / 2, width, 99.0,
                          0.0, rec.duration, 1.0, "Boxed by you", mode))
    return out


def recording_info(rec):
    return {"name": os.path.basename(rec.name), "path": rec.name, "format": rec.fmt,
            "sample_rate": rec.sample_rate, "center_freq": rec.center_freq, "duration": rec.duration,
            "samples": rec.n_samples, "sources": rec.sources, "notes": rec.notes}


def run(rec, analysis, outdir, enabled, options, progress=None, registry=None):
    os.makedirs(outdir, exist_ok=True)
    progress = progress or (lambda stage, fraction: None)
    registry = REGISTRY if registry is None else registry
    notes = []
    boxed = manual_signals(rec, options.get("manual"), notes)
    signals = boxed + ([] if options.get("manual_only") else analysis.signals)
    results, tried = [], []
    for decoder in registry:
        entry = {"key": decoder.key, "label": decoder.label, "state": "not ticked", "detail": "", "found": 0}
        tried.append(entry)
        if decoder.key not in enabled:
            continue
        try:
            reason = decoder.check(rec)
            if reason:
                entry.update(state="skipped", detail=reason)
                continue
            progress(decoder.label, 0.0)
            ctx = Context(rec, signals, outdir, options, notes,
                          lambda f, d=decoder: progress(d.label, min(1.0, f)))
            found = decoder.run(ctx)
            results += found
            entry.update(state="ran", found=len(found))
        except Exception as e:     # one decoder failing must not stop the others
            entry.update(state="failed", detail=f"{type(e).__name__}: {e}")
    session = {"created": time.strftime("%Y-%m-%d %H:%M:%S"), "recording": recording_info(rec),
               "signals": [s.as_dict() for s in signals], "results": [r.as_dict() for r in results],
               "tried": tried, "notes": notes, "folder": os.path.abspath(outdir)}
    Image.fromarray(analysis.image).save(os.path.join(outdir, "waterfall.png"))
    with open(os.path.join(outdir, "results.json"), "w", encoding="utf-8") as f:
        json.dump(session, f, indent=1, default=str)
    write_report(session, outdir)
    return session
