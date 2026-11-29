"""Test-signal generators. Everything here builds IQ with known content."""
import json
import struct
import tarfile
import numpy as np


def tone(n, rate, freq, amp=0.5):
    t = np.arange(n) / rate
    return (amp * np.exp(2j * np.pi * freq * t)).astype(np.complex64)


def noise(n, level=0.01, seed=1):
    rng = np.random.default_rng(seed)
    return (level * (rng.standard_normal(n) + 1j * rng.standard_normal(n)) / np.sqrt(2)).astype(np.complex64)


def encode(iq, fmt):
    inter = np.empty(2 * len(iq), dtype=np.float32)
    inter[0::2], inter[1::2] = iq.real, iq.imag
    if fmt == "cu8":
        return np.clip(np.round(inter * 127.5 + 127.5), 0, 255).astype(np.uint8).tobytes()
    if fmt == "cs8":
        return np.clip(np.round(inter * 127), -128, 127).astype(np.int8).tobytes()
    if fmt == "cs16":
        return np.clip(np.round(inter * 32767), -32768, 32767).astype("<i2").tobytes()
    if fmt == "cf32":
        return inter.astype("<f4").tobytes()
    raise ValueError(fmt)


def write_raw(path, iq, fmt):
    with open(path, "wb") as f:
        f.write(encode(iq, fmt))
    return str(path)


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


def audio_tone(n, rate, freq=1000.0, amp=0.8):
    return amp * np.sin(2 * np.pi * freq * np.arange(n) / rate)


def fm(audio, rate, offset, deviation, amp=0.5):
    phase = 2 * np.pi * np.cumsum(offset + deviation * audio) / rate
    return (amp * np.exp(1j * phase)).astype(np.complex64)


def am(audio, rate, offset, amp=0.35):
    t = np.arange(len(audio)) / rate
    return (amp * (1 + 0.7 * audio) * np.exp(2j * np.pi * offset * t)).astype(np.complex64)


def adsb(messages, rate, spacing=0.01, amp=0.6):
    """Pulse-position modulate Mode S hex messages, one every `spacing` seconds."""
    fine = 48_000_000
    n_fine = int((len(messages) + 1) * spacing * fine)
    env = np.zeros(n_fine, np.float32)
    half = int(0.5e-6 * fine)
    for k, msg in enumerate(messages):
        base = int((k + 0.5) * spacing * fine) + 7 * k
        for us in (0, 1.0, 3.5, 4.5):
            i = base + int(us * 1e-6 * fine)
            env[i:i + half] = 1
        bits = bin(int(msg, 16))[2:].zfill(len(msg) * 4)
        for b, bit in enumerate(bits):
            i = base + int((8 + b + (0 if bit == "1" else 0.5)) * 1e-6 * fine)
            env[i:i + half] = 1
    edges = (np.arange(int(n_fine * rate / fine)) * fine / rate).astype(np.int64)
    low = np.add.reduceat(env, edges) / np.diff(np.append(edges, n_fine))
    return (amp * low).astype(np.complex64) * np.exp(0.7j) + noise(len(low), 0.02, 3)


def nexus_sensor(rate, offset=60000, temp_c=23.1, humidity=48, ident=0x5A):
    """OOK packet of a Nexus-TH weather sensor, repeated as the real one does."""
    word = (ident << 28) | (0b1000 << 24) | ((int(round(temp_c * 10)) & 0xFFF) << 12) | (0xF << 8) | humidity
    bits = bin(word)[2:].zfill(36)
    parts = [np.zeros(int(0.1 * rate))]

    def add(level, us):
        parts.append(np.full(int(us * 1e-6 * rate), level))

    for _ in range(10):
        for bit in bits:
            add(1, 500)
            add(0, 2000 if bit == "1" else 1000)
        add(1, 500)
        add(0, 4000)
    parts.append(np.zeros(int(0.1 * rate)))
    env = np.concatenate(parts)
    t = np.arange(len(env)) / rate
    return (0.6 * env * np.exp(2j * np.pi * offset * t)).astype(np.complex64) + noise(len(env), 0.01, 4)


def ax25_frame(source, dest, info, path=("WIDE1-1",), corrupt=False):
    def address(call, last):
        name, _, ssid = call.partition("-")
        return bytes(ord(c) << 1 for c in name.ljust(6)) + bytes([0x60 | (int(ssid or 0) << 1) | last])

    calls = [dest, source, *path]
    body = b"".join(address(c, i == len(calls) - 1) for i, c in enumerate(calls))
    body += b"\x03\xf0" + info.encode("latin-1")
    crc = 0xFFFF
    for byte in body:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
    crc ^= 0xFFFF
    if corrupt:
        crc ^= 1
    return body + bytes([crc & 255, crc >> 8])


def afsk(frames, rate=48000, gap=0.2):
    """Bell 202 audio carrying AX.25 frames."""
    out = [np.zeros(int(gap * rate))]
    for frame in frames:
        flag = [0, 1, 1, 1, 1, 1, 1, 0]
        data, ones = [], 0
        for byte in frame:
            for i in range(8):
                bit = (byte >> i) & 1
                data.append(bit)
                ones = ones + 1 if bit else 0
                if ones == 5:
                    data.append(0)
                    ones = 0
        bits = flag * 30 + data + flag * 3
        tone_now, tones = 1200, []
        for bit in bits:
            if not bit:
                tone_now = 3400 - tone_now
            tones.append(tone_now)
        n = int(len(bits) * rate / 1200)
        freq = np.array(tones)[(np.arange(n) * 1200 / rate).astype(int)]
        out += [0.8 * np.sin(2 * np.pi * np.cumsum(freq) / rate), np.zeros(int(gap * rate))]
    return np.concatenate(out)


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
