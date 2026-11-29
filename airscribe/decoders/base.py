"""The one interface every decoder follows."""
from dataclasses import dataclass, field, asdict


@dataclass
class Result:
    decoder: str
    title: str
    status: str                      # "decoded", "partial" or "audio"
    freq: float | None = None
    time: float | None = None        # seconds from the start of the recording
    text: str = ""
    table: dict | None = None        # {"columns": [...], "rows": [[...]]}
    files: list = field(default_factory=list)   # [{"kind": "audio"|"image", "name": ...}]

    def as_dict(self):
        return asdict(self)


@dataclass
class Context:
    rec: object
    signals: list
    outdir: str
    options: dict
    notes: list
    progress: object


class Decoder:
    key = ""
    label = ""
    hint = ""

    def check(self, rec):
        """None if this decoder can work on the recording, else why not."""
        return None

    def run(self, ctx):
        raise NotImplementedError


def frequency(rec, offset):
    return None if rec.center_freq is None else rec.center_freq + offset


def on_aircraft_band(rec):
    """A reason to skip voice-band data decoders, or None."""
    if rec.center_freq is not None and abs(rec.center_freq - 1090e6) < 5e6:
        return "Recorded on the aircraft frequency, where this is not sent."
    return None


def where(rec, offset):
    f = frequency(rec, offset)
    if f is None:
        return f"{offset / 1000:+.1f} kHz from centre"
    return f"{f / 1e6:.4f} MHz"
