"""Open any supported IQ recording and read it in pieces."""
import json
import os
import re
import struct
import tarfile
from dataclasses import dataclass, field

import numpy as np

DEFAULT_RATE = 2_048_000.0
BYTES = {"cu8": 2, "cs8": 2, "cs16": 4, "cf32": 8}
DTYPE = {"cu8": np.uint8, "cs8": np.int8, "cs16": np.dtype("<i2"), "cf32": np.dtype("<f4")}
EXTENSIONS = {".cu8": "cu8", ".cs8": "cs8", ".cs16": "cs16", ".cf32": "cf32", ".cfile": "cf32", ".fc32": "cf32"}
UNNAMED = (".bin", ".raw", ".dat", ".iq")
SIGMF_TYPES = {"cu8": "cu8", "ci8": "cs8", "ci16_le": "cs16", "cf32_le": "cf32"}
ALL_EXTENSIONS = tuple(EXTENSIONS) + UNNAMED + (".wav", ".sigmf", ".sigmf-meta", ".sigmf-data")


class RecordingError(Exception):
    """A problem the person can act on, written in plain words."""


@dataclass
class Recording:
    path: str            # file that holds the samples
    name: str            # file the person opened
    fmt: str
    sample_rate: float
    center_freq: float | None
    n_samples: int
    data_offset: int = 0
    sources: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    @property
    def duration(self):
        return self.n_samples / self.sample_rate

    def read(self, start, count):
        count = max(0, min(count, self.n_samples - start))
        if count <= 0:
            return np.zeros(0, np.complex64)
        raw = np.fromfile(self.path, dtype=DTYPE[self.fmt], count=2 * count,
                          offset=self.data_offset + start * BYTES[self.fmt])
        x = raw.astype(np.float32)
        if self.fmt == "cu8":
            x = (x - 127.5) / 127.5
        elif self.fmt == "cs8":
            x /= 127.0
        elif self.fmt == "cs16":
            x /= 32767.0
        else:
            x = np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0)
        return x[: 2 * (len(x) // 2)].view(np.complex64)

    def chunks(self, size=1 << 18, start=0, count=None):
        end = self.n_samples if count is None else min(self.n_samples, start + count)
        while start < end:
            block = self.read(start, min(size, end - start))
            if not len(block):
                return
            yield block
            start += len(block)


def _number(text, unit):
    return float(text) * {"": 1, "k": 1e3, "m": 1e6, "g": 1e9}[unit.lower()]


def parse_name(name):
    """Settings that common programs put into file names."""
    base = os.path.basename(name)
    out = {}
    m = re.match(r"gqrx_\d{8}_\d{6}_(\d+)_(\d+)_fc\.", base, re.I)
    if m:
        return {"center_freq": float(m[1]), "sample_rate": float(m[2]), "fmt": "cf32"}
    num = r"(?<![\d.])(\d+(?:\.\d+)?)"
    end = r"(?![a-z0-9])"
    # a bare "40m" in a file name is a radio band, so only "k" counts without "sps"
    m = re.search(num + r"\s*([kmg]?)sps" + end, base, re.I) or re.search(num + r"(k)" + end, base)
    if m:
        out["sample_rate"] = _number(m[1], m[2])
    m = re.search(num + r"\s*([kmg]?)hz" + end, base, re.I) or re.search(num + r"(M)" + end, base)
    if m:
        out["center_freq"] = _number(m[1], m[2])
    return out


def guess_format(path):
    """Work out the sample type from the bytes. Returns a format name."""
    size = os.path.getsize(path)
    take = min(size, 1 << 18) & ~7
    with open(path, "rb") as f:
        f.seek(((size - take) // 2) & ~7)
        raw = f.read(take)
    if len(raw) < 8:
        return "cu8"
    floats = np.abs(np.frombuffer(raw, "<f4"))
    sane = np.isfinite(floats) & ((floats == 0) | ((floats > 1e-8) & (floats <= 8)))
    if sane.mean() > 0.995 and np.any(floats > 0):
        return "cf32"
    b = np.frombuffer(raw, np.uint8)
    extreme = (b < 48) | (b >= 208)
    low, high = extreme[0::2].mean(), extreme[1::2].mean()
    if high > 0.9 and low < 0.75:
        return "cs16"
    return "cs8" if extreme.mean() > 0.5 else "cu8"


def _wav(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] not in (b"RIFF", b"RF64") or head[8:] != b"WAVE":
            raise RecordingError("This is not a readable WAV file.")
        fmt = data = center = None
        while True:
            h = f.read(8)
            if len(h) < 8:
                break
            tag, length = h[:4], struct.unpack("<I", h[4:])[0]
            if tag == b"data":
                start = f.tell()
                if length == 0 or length == 0xFFFFFFFF or start + length > size:
                    length = size - start
                data = (start, length)
                f.seek(length + (length & 1), 1)
                continue
            body = f.read(min(length, 4096))
            f.seek(length - len(body) + (length & 1), 1)
            if tag == b"fmt " and len(body) >= 16:
                fmt = struct.unpack("<HHIIHH", body[:16])
                if fmt[0] == 0xFFFE and len(body) >= 26:
                    fmt = (struct.unpack("<H", body[24:26])[0],) + fmt[1:]
            elif tag == b"auxi" and len(body) >= 36:
                center = struct.unpack("<I", body[32:36])[0] or None
    if not fmt or not data:
        raise RecordingError("This WAV file is missing its sound description or its samples.")
    tag, channels, rate, _, _, bits = fmt
    if channels != 2:
        raise RecordingError(f"This WAV has {channels} channel(s). An IQ recording needs 2; "
                             "it is probably ordinary audio.")
    kind = {(1, 8): "cu8", (1, 16): "cs16", (3, 32): "cf32"}.get((tag, bits))
    if not kind:
        raise RecordingError(f"WAV samples of {bits} bits (type {tag}) are not supported.")
    return kind, float(rate), center, data[0], data[1]


def _sigmf_settings(text):
    try:
        meta = json.loads(text)
        g = meta["global"]
        datatype = str(g["core:datatype"])
        captures = meta.get("captures") or []
        first = captures[0] if captures else {}
        rate = g.get("core:sample_rate")
        freq = first.get("core:frequency")
        out = {
            "datatype": datatype,
            "rate": float(rate) if rate else None,
            "freq": float(freq) if freq is not None else None,
            "header": max(0, int(first.get("core:header_bytes", 0))),
            "trailing": max(0, int(g.get("core:trailing_bytes", 0))),
            "channels": int(g.get("core:num_channels", 1)),
            "dataset": g.get("core:dataset"),
            "retunes": len({c.get("core:frequency") for c in captures if "core:frequency" in c}) > 1,
        }
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
        raise RecordingError(f"The SigMF description file could not be understood ({type(e).__name__}: {e}).")
    if datatype not in SIGMF_TYPES:
        raise RecordingError(f"SigMF data type {datatype} is not supported. Supported: {', '.join(SIGMF_TYPES)}.")
    if out["channels"] != 1:
        raise RecordingError("SigMF recordings with more than one channel are not supported.")
    return out


def _sigmf(path):
    """Returns (settings, data path, data offset, data length)."""
    if path.endswith(".sigmf"):
        try:
            with tarfile.open(path, "r:") as tar:
                members = [m for m in tar.getmembers() if m.isfile()]
                meta = next(m for m in members if m.name.endswith(".sigmf-meta"))
                stem = meta.name[: -len("-meta")]
                data = next(m for m in members if m.name == stem + "-data")
                if meta.size > 16_000_000:
                    raise RecordingError("The description inside this archive is unreasonably large.")
                s = _sigmf_settings(tar.extractfile(meta).read().decode("utf-8", "replace"))
        except (tarfile.TarError, StopIteration, OSError) as e:
            raise RecordingError("This .sigmf archive is damaged, compressed, or lacks its data file.") from e
        length = min(data.size, os.path.getsize(path) - data.offset_data)
        return s, path, data.offset_data, length
    stem = path.rsplit(".sigmf-", 1)[0]
    meta_path = stem + ".sigmf-meta"
    if not os.path.isfile(meta_path):
        raise RecordingError(f"The description file {os.path.basename(meta_path)} is missing.")
    if os.path.getsize(meta_path) > 16_000_000:
        raise RecordingError("The SigMF description file is unreasonably large.")
    with open(meta_path, encoding="utf-8", errors="replace") as f:
        s = _sigmf_settings(f.read())
    data_path = stem + ".sigmf-data"
    if s["dataset"]:
        data_path = os.path.join(os.path.dirname(meta_path), os.path.basename(str(s["dataset"])))
    if not os.path.isfile(data_path):
        raise RecordingError(f"The sample file {os.path.basename(data_path)} is missing.")
    return s, data_path, s["header"], os.path.getsize(data_path) - s["header"] - s["trailing"]


def open_recording(path, overrides=None):
    over = {k: v for k, v in (overrides or {}).items() if v not in (None, "")}
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise RecordingError(f"File not found: {path}")
    lower = path.lower()
    named = parse_name(path)
    found, sources, notes = {}, {}, []

    def put(key, value, source):
        if value is not None and key not in found:
            found[key], sources[key] = value, source

    for key in ("fmt", "sample_rate", "center_freq"):
        if key in over:
            put(key, over[key] if key == "fmt" else float(over[key]), "you")
    data_path, offset = path, 0
    try:
        if lower.endswith((".sigmf", ".sigmf-meta", ".sigmf-data")):
            s, data_path, offset, length = _sigmf(path)
            put("fmt", SIGMF_TYPES[s["datatype"]], "sigmf")
            put("sample_rate", s["rate"], "sigmf")
            put("center_freq", s["freq"], "sigmf")
            if s["retunes"]:
                notes.append("The receiver changed frequency during this recording; "
                             "frequencies are given for the first part.")
        elif lower.endswith(".wav"):
            kind, rate, center, offset, length = _wav(path)
            put("fmt", kind, "wav header")
            put("sample_rate", rate or None, "wav header")
            put("center_freq", center, "wav header")
        else:
            length = os.path.getsize(path)
            ext = os.path.splitext(lower)[1]
            put("fmt", named.get("fmt"), "file name")
            put("fmt", EXTENSIONS.get(ext), "extension")
            if "fmt" not in found:
                put("fmt", guess_format(path), "guess")
    except OSError as e:
        raise RecordingError(f"The file could not be read: {e.strerror or e}") from e
    put("sample_rate", named.get("sample_rate"), "file name")
    put("center_freq", named.get("center_freq"), "file name")
    put("sample_rate", DEFAULT_RATE, "guess")
    fmt = found["fmt"]
    if fmt not in BYTES:
        raise RecordingError(f"Unknown sample format: {fmt}")
    rate = found["sample_rate"]
    if not np.isfinite(rate) or not 1000 <= rate <= 100e6:
        raise RecordingError(f"A sample rate of {rate:g} samples per second is not usable.")
    center = found.get("center_freq")
    if center is not None and not np.isfinite(center):
        raise RecordingError("The centre frequency is not a number.")
    n = max(0, length) // BYTES[fmt]
    if n == 0:
        raise RecordingError("This recording contains no samples.")
    if length % BYTES[fmt]:
        notes.append("The file ends with an incomplete sample, which was ignored.")
    return Recording(data_path, path, fmt, rate, center, n, offset, sources, notes)
