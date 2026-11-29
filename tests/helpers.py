import os
import tempfile
import wave

import numpy as np

from airscribe.analyze import Signal
from airscribe.decoders.base import Context
from airscribe.iqsource import open_recording
from tests import synth


def make_rec(case, iq, rate, freq=None, fmt="cs16", name="t"):
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    path = synth.write_raw(os.path.join(tmp.name, f"{name}.{fmt}"), iq, fmt)
    over = {"sample_rate": rate}
    if freq:
        over["center_freq"] = freq
    return open_recording(path, over), tmp.name


def signal(offset, width, mode="nfm", kind="test", low=None, high=None, duty=1.0):
    low = offset - width / 2 if low is None else low
    high = offset + width / 2 if high is None else high
    return Signal(1, offset, low, high, width, 30.0, 0.0, 1e9, duty, kind, mode)


def context(rec, outdir, signals=(), options=None):
    return Context(rec, list(signals), outdir, options or {}, [], lambda f: None)


def wav_peak(path):
    with wave.open(path) as w:
        rate, n = w.getframerate(), w.getnframes()
        x = np.frombuffer(w.readframes(n), "<i2").astype(float)
    mid = x[len(x) // 4:len(x) // 4 + (1 << 15)]
    spec = np.abs(np.fft.rfft(mid * np.hanning(len(mid))))
    return rate, n / rate, np.fft.rfftfreq(len(mid), 1 / rate)[np.argmax(spec)], mid
