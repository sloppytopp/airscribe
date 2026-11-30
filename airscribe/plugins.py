"""Decoders added as folders. Each plugin describes an outside program in plugin.json:
what to feed it, how to start it and how to read what it says. See docs/plugins.md.
"""
import fnmatch
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np

from .decoders.base import Decoder, Result, frequency, where
from .dsp import channel, fm_demod, Resampler

BUILT_IN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shipped_plugins")
TAKEN = {"audio", "sensors", "adsb", "aprs", "sstv"}
# decoders built by hand for AirScribe live here, outside the system folders
EXTRA_PATH = os.path.expanduser("~/airscribe-decoders/prefix/bin")
MAX_TEXT = 2_000_000          # characters of program output that are read
MAX_OUTPUT = 50_000_000       # bytes a program may write before it is stopped
MAX_CLIPS = 50
MAX_SIGNALS = 6


class PluginError(ValueError):
    """Why a plugin was left out."""


def _need(condition, why):
    if not condition:
        raise PluginError(why)


def find_program(name):
    return shutil.which(name) or shutil.which(name, path=EXTRA_PATH)


def tuning_error(rec, offset, width, min_rate):
    """How far, in Hz, the signal really sits from where we are about to listen.

    Comparing each sample with the one before, weighted by strength, lets the
    transmissions decide and leaves the quiet noise between them with little say.
    """
    rate, blocks = channel(rec, offset, width, min_rate)
    total, last = 0j, None
    for x in blocks:
        if last is not None:
            total += x[0] * np.conj(last)
        total += np.vdot(x[:-1], x[1:])
        last = x[-1]
    error = float(np.angle(total)) * rate / (2 * np.pi) if total else 0.0
    return error if abs(error) <= width / 3 else 0.0


def keep_audible(source, target):
    """Copy a decoder's sound, turning up quiet 16-bit WAV files. Anything else is copied as it is."""
    try:
        with wave.open(source) as w:
            shape = w.getparams()
            x = np.frombuffer(w.readframes(shape.nframes), "<i2").astype(np.float32)
        loud = float(np.percentile(np.abs(x), 99.9)) if shape.sampwidth == 2 and len(x) else 0.0
    except (wave.Error, EOFError, ValueError):
        loud = 0.0
    if not 0 < loud < 24000:
        shutil.copyfile(source, target)
        return
    gain = min(26000 / loud, 30.0)        # capped, so hiss in a silent file is not blown up
    with wave.open(target, "wb") as w:
        w.setnchannels(shape.nchannels)
        w.setsampwidth(2)
        w.setframerate(shape.framerate)
        w.writeframes(np.clip(x * gain, -32767, 32767).astype("<i2").tobytes())


class PluginDecoder(Decoder):
    def __init__(self, spec):
        try:
            self.key, self.label = str(spec["key"]), str(spec["label"])
            self.program, self.input = spec["program"], spec["input"]
            self.rate, self.command = spec["rate"], spec["command"]
            output = spec["output"]
        except (KeyError, TypeError) as e:
            raise PluginError(f"a required setting is missing: {e}") from e
        _need(re.fullmatch(r"[a-z0-9_]{2,40}", self.key) and self.key not in TAKEN, "its key cannot be used")
        _need(isinstance(self.program, str) and self.program, "program must be a name")
        _need(self.input in ("fm-audio", "iq-cu8"), "input must be fm-audio or iq-cu8")
        _need(isinstance(self.rate, int) and 8000 <= self.rate <= 3_200_000, "rate is out of range")
        _need(isinstance(self.command, list) and all(isinstance(a, str) for a in self.command),
              "command must be a list of words")
        self.format = spec.get("format", "raw")
        _need(self.format in ("raw", "wav"), "format must be raw or wav")
        try:
            self.width = float(spec.get("channel_width", 12500))
            self.timeout = None if spec.get("timeout") is None else float(spec["timeout"])
            self.frequencies = [(float(a), float(b)) for a, b in spec.get("frequencies", [])]
            self.patterns = [re.compile(item["match"]) for item in output.get("lines", [])]
            self.encrypted = re.compile(output["encrypted"]) if output.get("encrypted") else None
            self.audio = output.get("audio")
        except (re.error, KeyError, TypeError, ValueError, AttributeError) as e:
            raise PluginError(f"a setting cannot be read: {e}") from e
        _need(self.audio is None or (isinstance(self.audio, str) and "/" not in self.audio and ".." not in self.audio),
              "audio must be a plain file pattern")
        self.install = str(spec.get("install", ""))
        self.hint = f"{spec.get('hint', '')} (uses {self.program})".strip()

    def check(self, rec):
        if not find_program(self.program):
            how = f" To install it: {self.install}" if self.install else ""
            return f"The program {self.program} is not installed.{how}"
        if rec.sample_rate < (self.width if self.input == "fm-audio" else min(self.width, 200000)):
            return "The sample rate of this recording is too low for this plugin."
        if rec.center_freq is not None and self.frequencies:
            low, high = rec.center_freq - rec.sample_rate / 2, rec.center_freq + rec.sample_rate / 2
            if not any(a <= high and b >= low for a, b in self.frequencies):
                spans = ", ".join(f"{a / 1e6:g} to {b / 1e6:g} MHz" for a, b in self.frequencies)
                return f"Nothing for this plugin in these frequencies (it listens on {spans})."
        return None

    def targets(self, ctx):
        rec, out = ctx.rec, []
        for s in sorted(ctx.signals, key=lambda s: (s.kind != "Boxed by you", -s.snr_db)):
            boxed = s.kind == "Boxed by you"
            freq = frequency(rec, s.offset)
            slack = self.width / 2          # measured frequencies are a little off
            inside = freq is None or not self.frequencies \
                or any(a - slack <= freq <= b + slack for a, b in self.frequencies)
            if boxed or (inside and s.width < max(40000, 2 * self.width)):
                if all(abs(s.offset - o) > self.width / 2 for o in out):
                    out.append(s.offset)
        if len(out) > MAX_SIGNALS:
            ctx.notes.append(f"{self.label}: only the {MAX_SIGNALS} strongest of {len(out)} signals were tried.")
        return out[:MAX_SIGNALS]

    def feed(self, rec, offset, path):
        """Write the channel in the form the program wants."""
        if self.input == "iq-cu8":
            rate, blocks = channel(rec, offset, min(self.width, self.rate), self.rate)
            resample = Resampler(rate, self.rate)
            with open(path, "wb") as f:
                for x in blocks:
                    y = resample(x).astype(np.complex64).view(np.float32)
                    f.write(np.clip(np.round(y * 127.5 + 127.5), 0, 255).astype(np.uint8).tobytes())
            return
        offset += tuning_error(rec, offset, self.width, max(self.rate, 48000))
        rate, blocks = channel(rec, offset, self.width, max(self.rate, 48000))
        resample = Resampler(rate, self.rate)
        scale = np.float32(0.7 * rate / (2 * np.pi * 5000))        # 5 kHz deviation fills 70 %
        with (wave.open(path, "wb") if self.format == "wav" else open(path, "wb")) as f:
            if self.format == "wav":
                f.setnchannels(1)
                f.setsampwidth(2)
                f.setframerate(self.rate)
            for d in fm_demod(blocks):
                y = np.clip(resample(d * scale), -1, 1)
                data = (y * 32767).astype("<i2").tobytes()
                (f.writeframes if self.format == "wav" else f.write)(data)

    def start(self, work, source, seconds):
        """Run the program on one channel. Returns everything it printed."""
        out = os.path.join(work, "out")
        words = [find_program(self.program)] + [a.replace("{input}", source).replace("{outdir}", out)
                                                 for a in self.command]
        if shutil.which("setpriv"):       # if AirScribe is killed, the program goes too
            words = ["setpriv", "--pdeathsig", "KILL", "--"] + words
        limit = self.timeout or 60 + 3 * seconds
        log = os.path.join(work, "log.txt")
        stopped = ""
        with open(log, "wb") as f:
            p = subprocess.Popen(words, cwd=out, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                                 start_new_session=True)
            began = time.monotonic()
            try:
                while True:
                    finished = p.poll() is not None
                    written = os.path.getsize(log) + sum(e.stat(follow_symlinks=False).st_size
                                                         for e in os.scandir(out))
                    if written > MAX_OUTPUT:
                        stopped = f"{self.program} produced too much output and was stopped."
                        break
                    if finished:
                        break
                    if time.monotonic() - began > limit:
                        stopped = f"{self.program} took too long and was stopped."
                        break
                    time.sleep(0.1)
            finally:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                p.wait()
        if stopped:
            raise RuntimeError(stopped)
        with open(log, "rb") as f:
            text = f.read(MAX_TEXT).decode("utf-8", "replace")
        if p.returncode != 0 and not self.parse(text):
            tail = " / ".join(text.strip().splitlines()[-3:])[:300]
            raise RuntimeError(f"{self.program} failed (code {p.returncode}): {tail}")
        return text

    def parse(self, text):
        rows = []
        for line in text.splitlines():
            for pattern in self.patterns:
                m = pattern.search(line)
                if m:
                    row = {k: "".join(c for c in (v or "") if c.isprintable())
                           for k, v in (m.groupdict() or {"line": m[0]}).items()}
                    if row not in rows:             # headers are often sent several times
                        rows.append(row)
                    break
        return rows[:500]

    def sounds(self, folder):
        found = [e for e in sorted(os.scandir(folder), key=lambda e: e.name)
                 if self.audio and fnmatch.fnmatch(e.name, self.audio) and e.is_file(follow_symlinks=False)
                 and 0 < e.stat(follow_symlinks=False).st_size <= MAX_OUTPUT]
        return [e.path for e in found[:MAX_CLIPS]]

    def run(self, ctx):
        results, targets = [], self.targets(ctx)
        for n, offset in enumerate(targets):
            with tempfile.TemporaryDirectory(prefix="airscribe-plugin-") as work:
                os.mkdir(os.path.join(work, "out"))
                source = os.path.join(work, "input." + ("cu8" if self.input == "iq-cu8" else self.format))
                self.feed(ctx.rec, offset, source)
                text = self.start(work, source, ctx.rec.duration)
                rows = self.parse(text)
                locked = bool(self.encrypted and self.encrypted.search(text))
                files = []
                if not locked:
                    for i, path in enumerate(self.sounds(os.path.join(work, "out")), 1):
                        name = f"{self.key}_{n + 1}_{i}.wav"
                        keep_audible(path, os.path.join(ctx.outdir, name))
                        files.append({"kind": "audio", "name": name})
            if rows or files or locked:
                columns = []
                for row in rows:
                    columns += [c for c in row if c not in columns]
                table = {"columns": columns, "rows": [[r.get(c, "") for c in columns] for r in rows]} if rows else None
                note = "Encrypted: not played." if locked else f"Reported by {self.program}."
                results.append(Result(self.key, f"{self.label}, {where(ctx.rec, offset)}",
                                      "decoded" if rows or locked else "audio", frequency(ctx.rec, offset), None,
                                      note, table, files))
            ctx.progress((n + 1) / len(targets))
        return results


def folders():
    extra = os.environ.get("AIRSCRIBE_PLUGINS", "").split(os.pathsep)
    return [BUILT_IN, os.path.expanduser("~/.airscribe/plugins")] + [e for e in extra if e]


def load(where_to_look):
    """Returns (plugins, problems). Plugins come only from these folders, never from a recording."""
    found, problems = [], []
    for folder in where_to_look:
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name, "plugin.json")
            if not os.path.isfile(path):
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    plugin = PluginDecoder(json.load(f))
                _need(plugin.key not in {p.key for p in found}, "another plugin already uses its key")
            except (OSError, ValueError) as e:
                problems.append(f"Plugin {path} was left out: {e}")
                continue
            found.append(plugin)
    return found, problems


from .decoders import REGISTRY      # noqa: E402  (last, because the decoders import this module)

_found, PROBLEMS = load(folders())
REGISTRY.extend(p for p in _found if p.key not in {d.key for d in REGISTRY})
for _problem in PROBLEMS:
    print(_problem, file=sys.stderr)
