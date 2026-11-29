"""APRS: 1200 baud AX.25 packets sent as two audio tones over narrow FM."""
import re

import numpy as np
from scipy import signal as sps

from ..dsp import channel, fm_demod, Resampler
from .base import Decoder, Result, frequency, on_aircraft_band

RATE = 26400          # 22 samples per bit
SPB = RATE // 1200
KNOWN = (144.39e6, 144.8e6, 145.825e6, 145.175e6)
MAX_SIGNALS = 10


def _crc_ok(frame):
    crc = 0xFFFF
    for byte in frame[:-2]:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
    return (crc ^ 0xFFFF) == frame[-2] | (frame[-1] << 8)


def _frames(bits):
    """Cut a bit stream at its flags, remove stuffed bits, keep intact frames."""
    if len(bits) < 16:
        return
    flag = np.array([-1, 1, 1, 1, 1, 1, 1, -1], np.int8)
    score = np.correlate(bits.astype(np.int8) * 2 - 1, flag, "valid")
    flags = np.flatnonzero(score == 8)
    for a, b in zip(flags[:-1], flags[1:]):
        body = bits[a + 8: b]
        if not 136 <= len(body) <= 3400:
            continue
        out, ones = [], 0
        for bit in body.tolist():
            if ones == 5:
                ones = 0
                if bit:
                    out = None
                    break
                continue
            out.append(bit)
            ones = ones + 1 if bit else 0
        if out is None or len(out) % 8 or len(out) < 136:
            continue
        frame = np.packbits(np.array(out, np.uint8), bitorder="little").tobytes()
        if _crc_ok(frame):
            yield int(a), frame


def demodulate(audio):
    """Intact frames in a stretch of audio at RATE. Returns [(sample, bytes)]."""
    t = np.arange(len(audio)) / RATE
    window = np.ones(SPB)
    mark, space = (np.abs(sps.fftconvolve(audio * np.exp(-2j * np.pi * f * t), window, "same"))
                   for f in (1200, 2200))
    found = {}
    for gain in (0.55, 1.0, 1.8):         # radios boost one tone more than the other
        level = mark > gain * space
        changes = np.flatnonzero(level[1:] != level[:-1])
        if len(changes) < 20:
            continue
        runs = np.rint(np.diff(changes) / SPB).astype(np.int64)
        keep = runs > 0
        runs, ends = np.minimum(runs[keep], 16), changes[1:][keep]
        if not len(runs):
            continue
        # a change of tone is a 0, staying on a tone is a 1
        last = np.cumsum(runs) - 1
        bits = np.ones(last[-1] + 1, np.uint8)
        bits[last] = 0
        for at, frame in _frames(bits):
            sample = int(ends[min(np.searchsorted(last, at), len(ends) - 1)])
            if all(abs(sample - s) > RATE // 2 for s in found.get(frame, [])):
                found.setdefault(frame, []).append(sample)
    return sorted((s, f) for f, samples in found.items() for s in samples)


def _call(field):
    name = "".join(chr(b >> 1) for b in field[:6]).rstrip()
    if not re.fullmatch(r"[A-Z0-9]{1,6}", name):
        return None
    ssid = (field[6] >> 1) & 15
    return f"{name}-{ssid}" if ssid else name


def parse(frame):
    body = frame[:-2]
    calls, i = [], 0
    while i + 7 <= len(body) and len(calls) < 10:
        calls.append(_call(body[i: i + 7]))
        i += 7
        if body[i - 1] & 1:
            break
    if len(calls) < 2 or None in calls or body[i: i + 2] != b"\x03\xf0":
        return None
    text = "".join(c if c.isprintable() else "\N{REPLACEMENT CHARACTER}"
                   for c in body[i + 2:].decode("latin-1").rstrip("\r\n"))
    out = {"from": calls[1], "to": calls[0], "via": ",".join(calls[2:]), "text": text,
           "type": "other", "latitude": "", "longitude": ""}
    if text[:1] == ":" and text[10:11] == ":":
        out["type"] = "message to " + text[1:10].strip()
    elif text[:1] == ">":
        out["type"] = "status"
    elif text[:1] in "!=/@":
        pos = text[8 if text[0] in "/@" else 1:]
        m = re.match(r"(\d{2})(\d{2}\.\d{2})([NS]).(\d{3})(\d{2}\.\d{2})([EW])", pos)
        if m:
            lat = int(m[1]) + float(m[2]) / 60
            lon = int(m[4]) + float(m[5]) / 60
            out.update(type="position", latitude=round(-lat if m[3] == "S" else lat, 4),
                       longitude=round(-lon if m[6] == "W" else lon, 4))
        elif len(pos) >= 9 and pos[0] in "/\\" and all(33 <= ord(c) <= 123 for c in pos[1:9]):
            y = x = 0
            for c in pos[1:5]:
                y = y * 91 + ord(c) - 33
            for c in pos[5:9]:
                x = x * 91 + ord(c) - 33
            out.update(type="position", latitude=round(90 - y / 380926, 4),
                       longitude=round(-180 + x / 190463, 4))
    return out


class AprsDecoder(Decoder):
    key = "aprs"
    label = "APRS packets"
    hint = "Amateur radio positions and messages (1200 baud)"

    def check(self, rec):
        if rec.sample_rate < 24000:
            return "Needs a sample rate of 24,000 per second or more."
        return on_aircraft_band(rec)

    def targets(self, ctx):
        rec = ctx.rec
        picks = [(s.offset, s.kind) for s in sorted(ctx.signals, key=lambda s: -s.snr_db)
                 if s.width < 40000 or s.kind == "Boxed by you"]
        if rec.center_freq is not None:
            picks = [(f - rec.center_freq, "known") for f in KNOWN
                     if abs(f - rec.center_freq) < rec.sample_rate / 2 - 8000] + picks
        chosen = []
        for offset, _ in picks:
            if all(abs(offset - o) > 6000 for o in chosen):
                chosen.append(offset)
        if len(chosen) > MAX_SIGNALS:
            ctx.notes.append(f"APRS: only the first {MAX_SIGNALS} of {len(chosen)} narrow signals were tried.")
        return chosen[:MAX_SIGNALS]

    def run(self, ctx):
        rows, seen, targets = [], [], self.targets(ctx)
        for n, offset in enumerate(targets):
            rate, blocks = channel(ctx.rec, offset, 15000, 48000)
            resample = Resampler(rate, RATE)
            held, base = [], 0

            def flush(final):
                nonlocal held, base
                audio = np.concatenate(held) if held else np.zeros(0)
                for at, frame in demodulate(audio) if len(audio) > SPB * 40 else []:
                    t = (base + at) / RATE
                    info = parse(frame)
                    if info and not any(f == frame and abs(t - u) < 1 for u, f in seen):
                        seen.append((t, frame))
                        rows.append((t, frequency(ctx.rec, offset), info))
                if not final:
                    keep = audio[-4 * RATE:]      # a packet may straddle the join
                    base += len(audio) - len(keep)
                    held = [keep]

            size = 0
            for y in fm_demod(blocks):
                y = resample(y)
                held.append(y)
                size += len(y)
                if size > 30 * RATE:
                    flush(False)
                    size = 0
            flush(True)
            ctx.progress((n + 1) / len(targets))
        if not rows:
            return []
        rows.sort(key=lambda r: r[0])
        columns = ["seconds", "from", "to", "via", "type", "latitude", "longitude", "text"]
        table = [[round(t, 2)] + [info[c] for c in columns[1:]] for t, _, info in rows]
        return [Result(self.key, f"APRS packets: {len(rows)}", "decoded", rows[0][1], rows[0][0],
                       "Each packet passed its checksum.", {"columns": columns, "rows": table})]
