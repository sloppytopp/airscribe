"""Slow-scan television: still pictures sent as a sweeping audio tone."""
import numpy as np
from scipy import signal as sps
from PIL import Image

from ..dsp import channel, fm_demod, Resampler
from .base import Decoder, Result, frequency, where, on_aircraft_band

RATE = 16000
MAX_SECONDS = 1800
MAX_SIGNALS = 6
MODES = {
    # all times in milliseconds, measured from the start of a line
    44: {"name": "Martin M1", "period": 446.446, "sync": 0.0, "width": 4.862, "scan": 146.432,
         "colours": {1: 5.434, 2: 152.438, 0: 299.442}, "lead": 0.0},
    60: {"name": "Scottie S1", "period": 428.22, "sync": 279.48, "width": 9.0, "scan": 138.24,
         "colours": {1: 1.5, 2: 141.24, 0: 289.98}, "lead": 9.0},
}


def ms(value):
    return value * RATE / 1000


def find_headers(f):
    """Locate each transmission's header. Returns [(first line sample, mode code, tuning error)]."""
    block = int(ms(25))
    if len(f) < int(ms(700)):
        return []
    step = int(ms(1))
    total = np.concatenate(([0.0], np.cumsum(f, dtype=np.float64)))
    mean = (total[block:] - total[:-block]) / block          # average of the next 25 ms
    starts = np.arange(int(ms(260)), len(f) - int(ms(310)), step)
    lead = np.stack([mean[starts - int(ms(255 - 28 * k))] for k in range(9)])
    level = np.median(lead, axis=0)
    drop = level - mean[starts + int(ms(2.5))]
    fits = (np.abs(lead - level).max(axis=0) < 60) & (np.abs(drop - 700) < 90)
    out, skip = [], -1
    candidates = starts[fits]
    errors = np.abs(drop[fits] - 700)
    for t in candidates:
        if t <= skip:
            continue
        near = (candidates >= t) & (candidates < t + ms(15))
        offset = float(np.median(level[fits][near])) - 1900
        # line the start bit up exactly: first moment the tone falls halfway
        window = f[t - int(ms(15)): t + int(ms(20))] - offset
        smooth = np.convolve(window, np.ones(9) / 9, "same")
        below = np.flatnonzero((smooth[4:-4] < 1550)) + 4
        if not len(below):
            continue
        edge = t - int(ms(15)) + int(below[0])
        values = [np.median(f[int(edge + ms(30 * k + 5)): int(edge + ms(30 * k + 25))]) - offset
                  for k in range(10)]
        data = values[1:9]
        if abs(values[0] - 1200) > 80 or abs(values[9] - 1200) > 80 \
                or any(min(abs(v - 1100), abs(v - 1300)) > 80 for v in data):
            continue
        bits = [1 if v < 1200 else 0 for v in data]
        code = sum(b << i for i, b in enumerate(bits[:7]))
        if sum(bits) % 2 or code not in MODES:
            continue
        out.append((edge + int(ms(300)), code, offset))
        skip = edge + int(ms(1000))
    return out


def picture(f, begin, code, offset):
    """Returns (image, complete lines, share of lines whose sync pulse was found)."""
    m = MODES[code]
    f = f - offset
    low = np.concatenate(([0], np.cumsum(f < 1350)))
    width = int(round(ms(m["width"])))
    total = np.concatenate(([0.0], np.cumsum(f, dtype=np.float64)))
    origin = begin + ms(m["lead"])
    length = max(m["colours"].values()) + m["scan"]
    spare = len(f) - origin - ms(length) + ms(15)      # filters trim a few ms off the end
    lines = int(min(256, max(0, np.floor(spare / ms(m["period"])) + 1)))
    if lines < 1:
        return None, 0, 0.0
    found, drift = [], 0.0
    reach = int(ms(6))
    for i in range(lines):
        expect = origin + ms(i * m["period"] + m["sync"]) + drift
        a = int(expect) - reach
        if a < 0:
            a = 0
        b = min(int(expect) + reach, len(low) - width - 1)
        if b <= a:
            continue
        score = (low[a + width: b + width] - low[a:b]) / width
        best = score.max()
        if best > 0.7:
            at = a + float(np.mean(np.flatnonzero(score >= best - 1e-9)))
            found.append((i, at - origin - ms(i * m["period"] + m["sync"])))
            drift = 0.7 * drift + 0.3 * found[-1][1]
    share = len(found) / lines
    slope = shift = 0.0
    if len(found) >= 6:
        x, y = np.array(found).T
        good = np.ones(len(x), bool)
        for _ in range(3):
            slope, shift = np.polyfit(x[good], y[good], 1)
            err = np.abs(y - slope * x - shift)
            good = err < max(ms(0.5), 2.5 * np.median(err))
            if good.sum() < 4:
                good[:] = True
    image = np.zeros((256, 320, 3), np.uint8)
    pixel = ms(m["scan"]) / 320
    for i in range(lines):
        start = origin + ms(i * m["period"]) + shift + slope * i
        for colour, at in m["colours"].items():
            edges = np.rint(start + ms(at) + pixel * np.arange(321)).astype(np.int64)
            edges = np.clip(edges, 0, len(f))
            value = (total[edges[1:]] - total[edges[:-1]]) / np.maximum(edges[1:] - edges[:-1], 1)
            image[i, :, colour] = np.clip((value - 1500) * 255 / 800, 0, 255)
    return image, lines, share


def track(rec, offset, width, method):
    """Tone frequency over time (Hz, at RATE) as heard by one kind of receiver."""
    count = int(min(rec.duration, MAX_SECONDS) * rec.sample_rate)
    if method == "fm":
        rate, blocks = channel(rec, offset, 15000, 48000, 0, count)
        taps = sps.firwin(int(rate // 500) | 1, 1100, fs=rate)
        taps = taps * np.exp(2j * np.pi * 1850 / rate * np.arange(len(taps)))
        held = np.zeros(len(taps) - 1, np.float32)

        def tones():
            nonlocal held
            for audio in fm_demod(blocks):
                buf = np.concatenate((held, audio))
                held = buf[len(audio):]
                yield sps.oaconvolve(buf, taps, "valid").astype(np.complex64)
        source, scale, sign = tones(), 1.0, 1
    else:
        rate, source = channel(rec, offset, max(width * 1.2, 2000) + 600, 16000, 0, count)
        sign = 1 if method == "usb" else -1
    resample = Resampler(rate, RATE)
    parts = []
    for d in fm_demod(source):
        parts.append(resample(sign * d * np.float32(rate / (2 * np.pi))))
    return np.concatenate(parts) if parts else np.zeros(0, np.float32)


class SstvDecoder(Decoder):
    key = "sstv"
    label = "SSTV pictures"
    hint = "Still pictures: Martin M1 and Scottie S1"

    def check(self, rec):
        if rec.sample_rate < 8000:
            return "Needs a sample rate of 8,000 per second or more."
        if rec.duration < 10:
            return "A picture takes about two minutes; this recording is under 10 seconds."
        return on_aircraft_band(rec)

    def run(self, ctx):
        # a picture is a long, narrow transmission; skip anything that comes and goes quickly
        picks = sorted((s for s in ctx.signals if s.kind == "Boxed by you"
                        or (s.width < 40000 and min(s.t_end, ctx.rec.duration) - s.t_start >= 8
                            and s.duty * ctx.rec.duration >= 6)),
                       key=lambda s: (s.kind != "Boxed by you", -s.snr_db))
        if len(picks) > MAX_SIGNALS:
            ctx.notes.append(f"SSTV: only the {MAX_SIGNALS} strongest narrow signals were tried.")
        out, taken = [], []
        for n, s in enumerate(picks[:MAX_SIGNALS]):
            if any(abs(s.offset - o) < 8000 for o in taken):
                continue
            if s.kind == "Boxed by you":
                methods = ["fm", "usb", "lsb"]
            else:      # sideband pictures are narrow, FM ones are wide
                methods = ["usb", "lsb"] if s.width < 4500 else ["fm"]
            for method in methods:
                f = track(ctx.rec, s.offset, min(s.width, 4000), method)
                got = []
                for begin, code, error in find_headers(f):
                    image, lines, share = picture(f, begin, code, error)
                    if lines >= 8 and share >= 0.3:
                        got.append((begin, code, image, lines, share))
                for begin, code, image, lines, share in got:
                    name = f"picture_{len(out) + 1}.png"
                    Image.fromarray(image).save(f"{ctx.outdir}/{name}")
                    status = "decoded" if lines == 256 and share >= 0.6 else "partial"
                    how = {"fm": "FM", "usb": "upper sideband", "lsb": "lower sideband"}[method]
                    out.append(Result(
                        self.key, f"SSTV picture, {MODES[code]['name']}, {where(ctx.rec, s.offset)}", status,
                        frequency(ctx.rec, s.offset), begin / RATE,
                        f"{lines} of 256 lines, received as {how}; line timing found on {share:.0%} of lines.",
                        None, [{"kind": "image", "name": name}]))
                if got:
                    taken.append(s.offset)
                    break
            ctx.progress((n + 1) / min(len(picks), MAX_SIGNALS))
        return out
