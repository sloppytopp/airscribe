"""Waterfall picture and automatic signal finding."""
from dataclasses import dataclass, asdict

import numpy as np
from scipy import ndimage

from .dsp import channel

MAX_ROWS = 600
AVERAGE = 8           # spectra averaged before looking for bursts
THRESHOLD_DB = 8.5
MAX_SIGNALS = 24


@dataclass
class Signal:
    id: int
    offset: float
    low: float
    high: float
    width: float
    snr_db: float
    t_start: float
    t_end: float
    duty: float
    kind: str = "Unknown signal"
    mode: str = "nfm"

    def as_dict(self):
        return asdict(self)


@dataclass
class Analysis:
    signals: list
    image: np.ndarray      # rows x columns x 3, uint8
    floor_db: float


def spectra(rec, progress=None):
    """Returns (mean power rows, peak power rows, FFT size, seconds per row)."""
    nfft = 1024
    while nfft > 64 and rec.n_samples < nfft * AVERAGE:
        nfft //= 2
    frames = rec.n_samples // nfft
    if frames < 1:
        return None
    per_row = max(AVERAGE, int(np.ceil(frames / MAX_ROWS / AVERAGE)) * AVERAGE)
    if frames < 120 * AVERAGE:
        per_row = AVERAGE if frames >= AVERAGE else frames
    rows = max(1, frames // per_row)
    avg = min(AVERAGE, per_row)
    window = np.hanning(nfft).astype(np.float32)
    mean = np.zeros((rows, nfft), np.float32)
    peak = np.zeros((rows, nfft), np.float32)
    # work through the file a few groups of spectra at a time, whatever its size
    per_group = nfft * avg
    groups_per_row = per_row // avg
    total = rows * groups_per_row
    step = max(1, (1 << 19) // per_group)
    for g in range(0, total, step):
        count = min(step, total - g)
        x = rec.read(g * per_group, count * per_group)
        x = x[: count * per_group].reshape(count, avg, nfft)
        p = np.abs(np.fft.fft(x * window, axis=2)) ** 2
        groups = np.fft.fftshift(p.astype(np.float32).mean(axis=1), axes=1)
        row = np.arange(g, g + count) // groups_per_row
        np.add.at(mean, row, groups)
        np.maximum.at(peak, row, groups)
        if progress:
            progress((g + count) / total)
    mean /= groups_per_row
    return mean, peak, nfft, per_row * nfft / rec.sample_rate


def _colour(db, floor):
    stops = np.array([0.0, 0.25, 0.5, 0.75, 1.0])
    colours = np.array([[6, 10, 26], [24, 50, 120], [0, 150, 170], [250, 190, 50], [255, 250, 235]])
    v = np.clip((db - floor + 4) / 48, 0, 1)
    return np.stack([np.interp(v, stops, colours[:, c]) for c in range(3)], axis=2).astype(np.uint8)


def find_signals(rec, peak, nfft, row_s):
    db = 10 * np.log10(peak + 1e-20)
    floor = float(np.percentile(db, 40))
    hot = db > floor + THRESHOLD_DB
    gap = max(1, int(round(3000 / (rec.sample_rate / nfft))))
    joined = ndimage.binary_closing(np.pad(hot, ((1, 1), (gap, gap))),
                                    structure=np.ones((3, 2 * gap + 1)))[1:-1, gap:-gap] | hot
    labels, count = ndimage.label(joined, structure=np.ones((3, 3)))
    boxes = []
    for i, sl in enumerate(ndimage.find_objects(labels), 1):
        mine = (labels[sl] == i) & hot[sl]
        cells = int(mine.sum())
        if cells == 0:
            continue
        top = float(db[sl][mine].max()) - floor
        if cells < 3 and top < THRESHOLD_DB + 5:
            continue
        cols = np.flatnonzero(mine.any(axis=0)) + sl[1].start
        rows = np.flatnonzero(mine.any(axis=1)) + sl[0].start
        boxes.append({"lo": cols[0], "hi": cols[-1], "rows": set(rows.tolist()), "snr": top})
    # the same channel heard at different times is one signal
    boxes.sort(key=lambda b: b["lo"])
    merged = []
    for b in boxes:
        m = merged[-1] if merged else None
        if m and b["lo"] <= m["hi"] + gap:
            m["hi"] = max(m["hi"], b["hi"])
            m["rows"] |= b["rows"]
            m["snr"] = max(m["snr"], b["snr"])
        else:
            merged.append(b)
    hz = rec.sample_rate / nfft
    centre_bin = nfft // 2
    out = []
    for b in merged:
        lo, hi = b["lo"], b["hi"]
        if hi - lo <= 4 and abs((lo + hi) / 2 - centre_bin) <= 2:
            continue      # the receiver's own spike in the middle of the band
        rows = sorted(b["rows"])
        power = peak[np.ix_(rows, range(lo, hi + 1))].max(axis=0).astype(np.float64)
        power = np.maximum(power - 10 ** (floor / 10), 0)
        strong = np.where(power > power.max() * 0.02, power, 0)
        mid = lo + float(np.dot(strong, np.arange(len(strong))) / max(strong.sum(), 1e-20))
        low = (lo - centre_bin - 0.5) * hz
        high = (hi - centre_bin + 0.5) * hz
        out.append(Signal(0, (mid - centre_bin) * hz, low, high, high - low, round(b["snr"], 1),
                          rows[0] * row_s, min(rec.duration, (rows[-1] + 1) * row_s),
                          len(rows) / peak.shape[0]))
    out.sort(key=lambda s: -s.snr_db)
    out = sorted(out[:MAX_SIGNALS], key=lambda s: s.offset)
    for i, s in enumerate(out, 1):
        s.id = i
    return out, floor


def _bare_carrier(x, rate, width):
    """True for a single steady frequency with nothing riding on it, even a weak one."""
    spec = np.abs(np.fft.fft(x * np.hanning(len(x)))) ** 2
    freqs = np.fft.fftfreq(len(x), 1 / rate)
    inside = np.abs(freqs) < width / 2
    noise = np.median(spec[inside]) / np.log(2)
    top = freqs[inside][np.argmax(spec[inside])]
    near = np.abs(freqs - top) <= 30
    if spec[near].max() < 50 * noise:
        return False
    riding = np.maximum(spec[inside & ~near] - 9 * noise, 0).sum()
    return riding < 0.03 * spec[near].sum()


def classify(rec, s):
    """A best guess at what a signal is, and how to listen to it."""
    freq = None if rec.center_freq is None else rec.center_freq + s.offset
    mhz = None if freq is None else freq / 1e6
    burst = s.duty < 0.35
    if mhz is not None:
        if 1089 <= mhz <= 1091:
            return "Aircraft transponder (guess)", "none"
        if any(abs(mhz - f) < 0.008 for f in (144.39, 144.8, 145.825, 145.175)):
            return "APRS packet radio (guess)", "nfm"
        if 87.5 <= mhz <= 108 and s.width > 60000:
            return "FM broadcast (guess)", "wfm"
        if 87.5 <= mhz <= 108 and s.width < 6000:
            return "Narrow whistle, probably interference (guess)", "none"
        if burst and any(a <= mhz <= b for a, b in
                         ((314, 316), (344, 346), (433, 435), (863, 870), (902, 928))):
            return "Sensor or remote burst (guess)", "none"
    half = rec.sample_rate / 2
    if s.width > 15000 and (s.low <= -0.96 * half) != (s.high >= 0.96 * half):
        return "Cut off at the edge of the recording (guess)", "none"
    if s.width > 100000:
        return "Wideband signal, perhaps broadcast FM (guess)", "wfm"
    start = int(s.t_start * rec.sample_rate)
    count = int(min(s.t_end - s.t_start, 1.0) * rec.sample_rate)
    width = max(s.width * 1.2, 3000)
    rate, blocks = channel(rec, s.offset, width, width * 2, start, max(count, 4096))
    got = list(blocks)
    if not got:
        return "Unknown signal", "nfm"
    x = np.concatenate(got)
    env = np.abs(x)
    on = env > 0.4 * np.percentile(env, 95)
    if on.sum() < 64:
        return "Brief signal", "nfm"
    steady = float(env[on].std() / (env[on].mean() + 1e-12))
    spec = np.abs(np.fft.fft(x * np.hanning(len(x)))) ** 2
    top = int(np.argmax(spec))
    line = spec.take(range(top - 3, top + 4), mode="wrap").sum() / spec.sum()
    airband = mhz is not None and 108 <= mhz <= 137
    if not airband and s.width < 6000 and _bare_carrier(x, rate, width):
        return "Plain carrier (guess)", "none"
    if airband or (line > 0.45 and 0.12 < steady < 0.7):
        return "AM voice (guess)", "am"
    if s.width < 4500 and steady >= 0.25:
        mode = "lsb" if mhz is not None and mhz < 10 else "usb"
        return "Sideband voice or tones (guess)", mode
    if burst and steady >= 0.2:
        return "Short data burst (guess)", "none"
    if steady < 0.3:
        if line > 0.9 and s.width < 4000:
            return "Plain carrier (guess)", "none"
        return "Narrowband FM voice or data (guess)", "nfm"
    return "Unknown signal", "nfm"


def analyze(rec, progress=None):
    got = spectra(rec, progress)
    if got is None:
        return Analysis([], np.zeros((1, 64, 3), np.uint8), -120.0)
    mean, peak, nfft, row_s = got
    signals, floor = find_signals(rec, peak, nfft, row_s) if nfft >= 64 and rec.n_samples >= 4096 else ([], -120.0)
    for s in signals:
        s.kind, s.mode = classify(rec, s)
    db = 10 * np.log10(0.5 * mean + 0.5 * peak + 1e-20)
    image = _colour(db, float(np.percentile(db, 40)))
    return Analysis(signals, image, floor)
