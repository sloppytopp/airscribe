"""Test-signal generators. Everything here builds IQ with known content."""
import json
import struct
import tarfile
import numpy as np

from airscribe.synth import (tone, noise, encode, write_raw, audio_tone, fm, am, adsb, nexus_sensor, ax25_frame, afsk)      # noqa: F401


def write_wav(path, iq, rate, kind, center=None):
    fmt = {"u8": "cu8", "s16": "cs16", "f32": "cf32"}[kind]
    data = encode(iq, fmt)
    bits = {"u8": 8, "s16": 16, "f32": 32}[kind]
    tag = 3 if kind == "f32" else 1
    block = 2 * bits // 8
    chunks = b"fmt " + struct.pack("<IHHIIHH", 16, tag, 2, int(rate), int(rate) * block, block, bits)
    if center:
        auxi = b"\0" * 32 + struct.pack("<I", int(center)) + b"\0" * 32
        chunks += b"auxi" + struct.pack("<I", len(auxi)) + auxi
    chunks += b"data" + struct.pack("<I", len(data)) + data
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks)
    return str(path)


def sigmf_meta(datatype, rate, freq):
    return json.dumps({
        "global": {"core:datatype": datatype, "core:sample_rate": rate, "core:version": "1.0.0"},
        "captures": [{"core:sample_start": 0, "core:frequency": freq}],
        "annotations": [],
    })


def write_sigmf(base, iq, datatype, rate, freq):
    fmt = {"cu8": "cu8", "ci8": "cs8", "ci16_le": "cs16", "cf32_le": "cf32"}[datatype]
    write_raw(base + ".sigmf-data", iq, fmt)
    with open(base + ".sigmf-meta", "w") as f:
        f.write(sigmf_meta(datatype, rate, freq))
    return base + ".sigmf-meta"


def write_sigmf_archive(base, iq, datatype, rate, freq):
    write_sigmf(base, iq, datatype, rate, freq)
    with tarfile.open(base + ".sigmf", "w") as t:
        for ext in (".sigmf-meta", ".sigmf-data"):
            t.add(base + ext, arcname="rec/rec" + ext)
    return base + ".sigmf"


def test_picture():
    y, x = np.mgrid[0:256, 0:320]
    img = np.stack([x * 255 // 319, y, ((x // 40 + y // 32) % 2) * 200 + 25], axis=2)
    return img.astype(np.uint8)


def sstv_tones(image, mode):
    """The (frequency, seconds) steps of a Martin M1 or Scottie S1 transmission."""
    code = {"M1": 44, "S1": 60}[mode]
    bits = [(code >> i) & 1 for i in range(7)]
    bits.append(sum(bits) % 2)
    steps = [(1900, .3), (1200, .01), (1900, .3), (1200, .03)]
    steps += [(1100 if b else 1300, .03) for b in bits]
    steps.append((1200, .03))

    def scan(row, colour, seconds):
        steps.extend((1500 + 800 * v / 255, seconds / 320) for v in image[row, :, colour])

    if mode == "S1":
        steps.append((1200, .009))
    for row in range(256):
        if mode == "M1":
            steps += [(1200, .004862), (1500, .000572)]
            for colour in (1, 2, 0):
                scan(row, colour, .146432)
                steps.append((1500, .000572))
        else:
            for colour in (1, 2):
                steps.append((1500, .0015))
                scan(row, colour, .13824)
            steps += [(1200, .009), (1500, .0015)]
            scan(row, 0, .13824)
    return steps


def sample_tones(steps, rate, lead=0.3):
    """Instantaneous frequency of each sample, with exact long-term timing."""
    freqs = np.array([1900.0] + [f for f, _ in steps])
    ends = np.cumsum([lead] + [d for _, d in steps])
    t = np.arange(int(ends[-1] * rate)) / rate
    f = freqs[np.searchsorted(ends, t, side="right").clip(0, len(freqs) - 1)]
    return f, t < lead


def same_alert(message, rate=48000):
    """US emergency alert header as audio: 520.83 baud, sent three times, then the end marker."""
    out = [np.zeros(rate)]
    for text in (message,) * 3 + ("NNNN",) * 3:
        data = b"\xab" * 16 + text.encode("ascii")
        bits = [(byte >> i) & 1 for byte in data for i in range(8)]
        n = int(len(bits) * rate * 3 / 1562.5)
        freq = np.where(np.array(bits)[(np.arange(n) * 1562.5 / 3 / rate).astype(int)], 6250 / 3, 1562.5)
        out += [0.8 * np.sin(2 * np.pi * np.cumsum(freq) / rate), np.zeros(rate)]
    return np.concatenate(out)
