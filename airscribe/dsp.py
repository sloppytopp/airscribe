"""Shared signal processing, all of it block by block."""
import numpy as np
from scipy import signal as sps


class Decimator:
    """Low-pass filter and keep every Nth sample, with no seams between blocks."""

    def __init__(self, factor, rate, cutoff, dtype=np.complex64, sharp=False):
        self.d = factor
        width = max(rate / factor - 2 * cutoff, 0.25 * cutoff, rate / 4000)
        if sharp:     # the stage that picks the channel must shut neighbours out
            width = min(width, max(0.4 * cutoff, rate / 4000))
        k = max(2, int(np.ceil(3.3 * rate / width / factor)))
        self.taps = sps.firwin(k * factor + 1, min(cutoff, 0.49 * rate), fs=rate).astype(np.float32)
        self.hist = np.zeros(len(self.taps) - 1, dtype)

    def __call__(self, x):
        buf = np.concatenate((self.hist, x))
        n_out = (len(buf) - len(self.taps) + 1 + self.d - 1) // self.d
        if n_out <= 0:
            self.hist = buf
            return buf[:0]
        used = buf[: (n_out - 1) * self.d + len(self.taps)]
        if len(self.taps) > 24 * self.d:      # long filters are quicker through the FFT
            y = sps.oaconvolve(used, self.taps, "valid")[:: self.d][:n_out]
        else:
            first = (len(self.taps) - 1) // self.d
            y = sps.upfirdn(self.taps, used, 1, self.d)[first: first + n_out]
        self.hist = buf[n_out * self.d:]
        return y.astype(buf.dtype)


class Resampler:
    """Linear-interpolation rate change for already band-limited data."""

    def __init__(self, rate_in, rate_out):
        self.step = rate_in / rate_out
        self.pos = 0.0
        self.tail = None

    def __call__(self, x):
        if self.tail is not None:
            x = np.concatenate((self.tail, x))
        if len(x) < 2:
            self.tail = x
            return x[:0]
        count = max(0, int(np.floor((len(x) - 1 - self.pos) / self.step)) + 1)
        t = self.pos + self.step * np.arange(count)
        i = np.minimum(t.astype(np.int64), len(x) - 2)
        frac = (t - i).astype(np.float32)
        y = x[i] * (1 - frac) + x[i + 1] * frac
        keep = len(x) - 1
        self.pos = self.pos + self.step * count - keep
        self.tail = x[keep:]
        return y


def channel(rec, offset_hz, bandwidth_hz, min_rate, start=0, count=None, block=1 << 18):
    """Cut one channel out of a recording. Returns (rate, iterator of blocks)."""
    factor = max(1, int(rec.sample_rate // max(min_rate, bandwidth_hz * 1.25)))
    stages = []
    remaining = factor
    for step in (8, 5, 4, 3, 2):
        while remaining % step == 0 and remaining > step:
            stages.append(step)
            remaining //= step
    stages.append(remaining)
    rate = rec.sample_rate
    filters = []
    for i, d in enumerate(stages):
        last = i == len(stages) - 1
        cut = bandwidth_hz / 2 if last else max(bandwidth_hz / 2, 0.35 * rate / d)
        filters.append(Decimator(d, rate, cut, sharp=last))
        rate /= d

    def blocks():
        n = 0
        w = -2 * np.pi * offset_hz / rec.sample_rate
        # one table of rotations, turned to the right starting angle for each block
        table = np.exp(1j * np.mod(w * np.arange(block, dtype=np.float64), 2 * np.pi)).astype(np.complex64)
        for x in rec.chunks(block, start, count):
            if offset_hz:
                turn = np.complex64(np.exp(1j * np.mod(w * n, 2 * np.pi)))
                x = x * table[: len(x)] * turn
            n += len(x)
            for f in filters:
                x = f(x)
            if len(x):
                yield x

    return rate, blocks()


def fm_demod(blocks):
    """Phase step between samples, in radians, block by block."""
    last = np.complex64(1)
    for x in blocks:
        prev = np.concatenate(([last], x[:-1]))
        last = x[-1]
        yield np.angle(x * np.conj(prev)).astype(np.float32)
