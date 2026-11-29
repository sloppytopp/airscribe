"""Turn signals into sound: broadcast FM, narrow FM, AM, upper and lower sideband."""
import os
import wave

import numpy as np
from scipy import signal as sps

from ..dsp import channel, fm_demod, Decimator, Resampler
from .base import Decoder, Result, frequency, where

OUT = 48000
MODES = {"wfm": "broadcast FM", "nfm": "narrow FM", "am": "AM", "usb": "upper sideband", "lsb": "lower sideband"}
MAX_CLIPS = 8


def carrier(sig, mode):
    """Where a sideband signal's missing carrier probably sits."""
    margin = 0 if sig.kind == "Boxed by you" else 300
    return sig.low - margin if mode == "usb" else sig.high + margin


def _baseband(rec, sig, mode, deemphasis_us):
    """Returns (rate, iterator of (audio block, channel power block))."""
    if mode in ("usb", "lsb"):
        sign = 1 if mode == "usb" else -1
        shift = sign * 1600.0
        rate, blocks = channel(rec, carrier(sig, mode) + shift, 3100, 16000)

        def gen():
            n = 0
            for x in blocks:
                t = (n + np.arange(len(x))) / rate
                n += len(x)
                y = np.real(x * np.exp(2j * np.pi * shift * t)).astype(np.float32)
                yield y, np.abs(x) ** 2
        return rate, gen()
    if mode == "wfm":
        rate, blocks = channel(rec, sig.offset, 180000, 200000)
        deviation, cut = 75000, 15000
    elif mode == "am":
        rate, blocks = channel(rec, sig.offset, 10000, 32000)
        deviation, cut = None, 5000
    else:
        rate, blocks = channel(rec, sig.offset, float(np.clip(sig.width * 1.3, 12500, 20000)), 48000)
        deviation, cut = 5000, 4000
    factor = max(1, int(rate // 40000))
    low = Decimator(factor, rate, min(cut, 0.45 * rate / factor), np.float32)

    def gen():
        spare = np.zeros(0, np.float32)

        def tee():
            nonlocal spare
            for x in blocks:
                spare = np.concatenate((spare, (np.abs(x) ** 2).astype(np.float32)))
                yield x

        if mode == "am":
            source = (np.abs(x).astype(np.float32) for x in tee())
            b, a = sps.butter(1, 60, "highpass", fs=rate / factor)
        else:
            source = (d * np.float32(rate / (2 * np.pi * deviation)) for d in fm_demod(tee()))
            if mode == "wfm":
                alpha = np.exp(-1e6 / (rate / factor * deemphasis_us))
                b, a = [1 - alpha], [1, -alpha]
            else:
                b, a = sps.butter(1, 200, "highpass", fs=rate / factor)
        zi = None
        for y in source:
            y = low(y)
            if not len(y):
                continue
            if zi is None:
                zi = sps.lfilter_zi(b, a) * (y[0] if mode == "am" else 0)
            y, zi = sps.lfilter(b, a, y, zi=zi)
            power = spare[::factor][: len(y)]
            spare = spare[len(power) * factor:]
            yield y.astype(np.float32), power

    return rate / factor, gen()


def demodulate(rec, sig, mode, path, deemphasis_us=75, squelch=True):
    """Write one 48 kHz mono WAV. Returns its length in seconds."""
    rate, blocks = _baseband(rec, sig, mode, deemphasis_us)
    audio_rs, power_rs = Resampler(rate, OUT), Resampler(rate, OUT)
    temp, ptemp = path + ".audio.tmp", path + ".power.tmp"
    total = 0
    try:
        with open(temp, "wb") as fa, open(ptemp, "wb") as fp:
            for y, p in blocks:
                y = audio_rs(y).astype(np.float32)
                p = power_rs(p).astype(np.float32)
                fa.write(y.tobytes())
                fp.write(p.tobytes())
                total += len(y)
        if total == 0:
            return 0.0
        audio = np.memmap(temp, np.float32, "r")
        peak = float(np.percentile(np.abs(audio[:: max(1, total // 400000)]), 99.9))
        gain = 0.9 / max(peak, 1e-9)
        gate = None
        if squelch and mode == "nfm" and os.path.getsize(ptemp):
            power = np.memmap(ptemp, np.float32, "r")
            step = OUT // 50
            frames = len(power) // step
            if frames > 4:
                level = np.add.reduceat(power[: frames * step], np.arange(0, frames * step, step)) / step
                quiet, loud = np.percentile(level, [5, 95])
                if loud > 6 * max(quiet, 1e-20):     # the signal comes and goes
                    open_ = level > np.sqrt(loud * max(quiet, 1e-20))
                    open_ = np.convolve(open_, np.ones(5), "same") > 0
                    gate = np.repeat(open_, step)
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(OUT)
            for i in range(0, total, 1 << 18):
                y = np.clip(audio[i: i + (1 << 18)] * gain, -1, 1)
                if gate is not None:
                    g = gate[i: i + len(y)]
                    y[: len(g)] *= g
                    y[len(g):] *= gate[-1]
                w.writeframes((y * 32767).astype("<i2").tobytes())
        return total / OUT
    finally:
        for p in (temp, ptemp):
            if os.path.exists(p):
                os.remove(p)


class AudioDecoder(Decoder):
    key = "audio"
    label = "Voice and music"
    hint = "FM broadcast, narrow FM, AM and sideband"

    def run(self, ctx):
        forced = ctx.options.get("audio_mode", "auto")
        picks = []
        for s in ctx.signals:
            mode = s.mode if forced == "auto" or s.kind == "Boxed by you" else forced
            if mode in MODES:
                picks.append((s, mode))
        picks.sort(key=lambda p: (p[0].kind != "Boxed by you", -p[0].snr_db))
        if len(picks) > MAX_CLIPS:
            ctx.notes.append(f"Audio: {len(picks)} signals could be played; the {MAX_CLIPS} strongest were done.")
            picks = picks[:MAX_CLIPS]
        out = []
        for i, (s, mode) in enumerate(picks):
            name = f"audio_{i + 1}_{mode}.wav"
            seconds = demodulate(ctx.rec, s, mode, os.path.join(ctx.outdir, name),
                                 float(ctx.options.get("deemphasis", 75)))
            if seconds:
                tuned = " Tuning is estimated; box the signal by hand to adjust." \
                    if mode in ("usb", "lsb") and s.kind != "Boxed by you" else ""
                out.append(Result(self.key, f"Audio, {MODES[mode]}, {where(ctx.rec, s.offset)}", "audio",
                                  frequency(ctx.rec, s.offset), None,
                                  f"{seconds:.1f} seconds.{tuned}", None, [{"kind": "audio", "name": name}]))
            ctx.progress((i + 1) / len(picks))
        return out
