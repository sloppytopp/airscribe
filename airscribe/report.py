"""One self-contained HTML report. Everything from the air is escaped."""
import base64
import io
import os
import wave
from html import escape

import numpy as np
from scipy import signal as sps

CLIP_SECONDS = 60

CSS = """
:root{--ink:#17171b;--dim:#62636e;--line:#dcdde3;--bg:#fff;--card:#f6f6f8;--accent:#c00f24}
body{font:15px/1.5 system-ui,sans-serif;color:var(--ink);background:var(--bg);max-width:980px;margin:0 auto;padding:24px 16px}
.brand{display:flex;gap:16px;align-items:center;background:#0b0b0d;border-radius:12px;padding:16px 20px;margin-bottom:8px}
.brand img{height:64px}h1{margin:0;font-size:30px;font-weight:900;color:#e9ebf0;font-family:Lato,system-ui,sans-serif}
.brand p{margin:0;color:#ff4650;font-weight:700;font-size:12px;letter-spacing:4px;text-transform:uppercase}h2{font-size:18px;margin:32px 0 10px;border-bottom:2px solid var(--accent);padding-bottom:4px}
h3{margin:0 0 6px;font-size:16px}.dim{color:var(--dim)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin:12px 0}
.badge{display:inline-block;font-size:11px;font-weight:700;border-radius:99px;padding:1px 9px;margin-left:8px;text-transform:uppercase}
.decoded{background:#d6f5df;color:#136330}.partial{background:#ffedc2;color:#7a5200}.audio{background:#e6e7ec;color:#3a3c47}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border-bottom:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
.fall{position:relative;border-radius:8px;overflow:hidden;background:#08070a}.fall img{width:100%;height:300px;display:block}
.box{position:absolute;top:0;bottom:0;border:1px solid #d5d9e3;box-sizing:border-box;min-width:3px}
.box span{position:absolute;top:2px;left:2px;background:#d5d9e3;color:#111;font-size:11px;padding:0 4px;border-radius:3px}
audio{width:100%}.picture{max-width:640px;width:100%;image-rendering:pixelated;border-radius:6px}
.printonly{display:none}
@media print{body{max-width:none;padding:0}.card,tr{break-inside:avoid}audio{display:none}.printonly{display:block}
*{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def _data(mime, raw):
    return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


def logo():
    with open(os.path.join(os.path.dirname(__file__), "web", "logo.svg"), "rb") as f:
        return _data("image/svg+xml", f.read())


def _clip(path):
    """A small 16 kHz copy of the start of a recording of sound."""
    with wave.open(path) as w:
        rate, total = w.getframerate(), w.getnframes()
        wave_rate = rate
        x = np.frombuffer(w.readframes(min(total, rate * CLIP_SECONDS)), "<i2").astype(np.float32)
    if rate == 48000:
        x = sps.resample_poly(x, 1, 3)
        rate = 16000
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.clip(x, -32768, 32767).astype("<i2").tobytes())
    return out.getvalue(), total / max(wave_rate, 1)


def table_html(columns, rows):
    head = "".join(f"<th>{escape(str(c))}</th>" for c in columns)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><tr>{head}</tr>{body}</table></div>'


def _freq(rec, offset):
    if rec["center_freq"] is None:
        return f"{offset / 1000:+.1f} kHz"
    return f"{(rec['center_freq'] + offset) / 1e6:.4f} MHz"


def write_report(session, outdir):
    rec = session["recording"]
    p = ["<!doctype html><html lang='en'><head><meta charset='utf-8'>",
         "<meta name='viewport' content='width=device-width,initial-scale=1'>",
         "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; "
         "img-src data:; media-src data:\">",
         f"<title>AirScribe report: {escape(rec['name'])}</title><style>{CSS}</style></head><body>",
         f"<div class='brand'><img src='{logo()}' alt=''><div><h1>AirScribe report</h1>"
         "<p>RTL-SDR Decoder</p></div></div>",
         f"<div class='dim'>{escape(rec['name'])} &middot; made {escape(session['created'])}</div>"]
    centre = "not known" if rec["center_freq"] is None else f"{rec['center_freq'] / 1e6:.4f} MHz"
    rows = [["Centre frequency", centre, rec["sources"].get("center_freq", "")],
            ["Sample rate", f"{rec['sample_rate'] / 1e6:g} million per second", rec["sources"].get("sample_rate", "")],
            ["Sample format", rec["format"], rec["sources"].get("fmt", "")],
            ["Length", f"{rec['duration']:.1f} seconds", ""]]
    p += ["<h2>Recording</h2>", table_html(["Setting", "Value", "Taken from"], rows)]
    if rec["sources"].get("sample_rate") == "guess":
        p.append("<p><b>The sample rate is a guess.</b> If results look wrong, set it and decode again.</p>")
    for note in rec["notes"] + session["notes"]:
        p.append(f"<p class='dim'>{escape(note)}</p>")
    with open(os.path.join(outdir, "waterfall.png"), "rb") as f:
        image = _data("image/png", f.read())
    boxes = ""
    for s in session["signals"]:
        left = (s["low"] / rec["sample_rate"] + 0.5) * 100
        wide = s["width"] / rec["sample_rate"] * 100
        boxes += f"<div class='box' style='left:{left:.2f}%;width:{wide:.2f}%'><span>{s['id']}</span></div>"
    p += ["<h2>What was on the air</h2>",
          f"<div class='fall'><img src='{image}' alt='Waterfall: frequency across, time downwards'>{boxes}</div>",
          "<p class='dim'>Frequency runs left to right, time runs downwards.</p>"]
    if session["signals"]:
        sig_rows = [[s["id"], _freq(rec, s["offset"]), f"{s['width'] / 1000:.1f} kHz", f"{s['snr_db']:g} dB"
                     if s["kind"] != "Boxed by you" else "", f"{s['t_start']:.1f} to {s['t_end']:.1f} s", s["kind"]]
                    for s in session["signals"]]
        p.append(table_html(["#", "Frequency", "Width", "Strength", "Heard", "Likely type"], sig_rows))
    else:
        p.append("<p>No signals stood out from the noise.</p>")
    p.append("<h2>Results</h2>")
    if not session["results"]:
        p.append("<p>Nothing was decoded. The list at the end shows what was tried.</p>")
    for r in session["results"]:
        p.append(f"<div class='card'><h3>{escape(r['title'])}<span class='badge {escape(r['status'])}'>"
                 f"{escape(r['status'])}</span></h3><div>{escape(r['text'])}</div>")
        for item in r["files"]:
            path = os.path.join(outdir, item["name"])
            if item["kind"] == "image":
                with open(path, "rb") as f:
                    p.append(f"<img class='picture' src='{_data('image/png', f.read())}' alt='Received picture'>")
            elif item["kind"] == "audio":
                clip, seconds = _clip(path)
                p.append(f"<audio controls preload='none' src='{_data('audio/wav', clip)}'></audio>")
                if seconds > CLIP_SECONDS:
                    p.append(f"<div class='dim'>This report holds the first {CLIP_SECONDS} seconds.</div>")
                p.append(f"<div class='dim'>Full sound file: {escape(item['name'])}</div>"
                         "<div class='printonly dim'>Sound plays in the HTML version of this report.</div>")
        if r["table"]:
            p.append(table_html(r["table"]["columns"], r["table"]["rows"]))
        p.append("</div>")
    p.append("<h2>What was tried</h2>")
    p.append(table_html(["Decoder", "Outcome", "Found", "Why"],
                        [[t["label"], t["state"], t["found"] if t["state"] == "ran" else "", t["detail"]]
                         for t in session["tried"]]))
    p.append("<p class='dim'><b>decoded</b> means the content passed that signal's own check; <b>partial</b> "
             "means some of it is missing or weak; <b>audio</b> is sound as received, unverified. Signal types "
             "are guesses. Laws on receiving and sharing radio messages differ between countries.</p></body></html>")
    path = os.path.join(outdir, "report.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(p))
    return path
