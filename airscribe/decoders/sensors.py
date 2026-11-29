"""Wireless sensors, remotes, tyre monitors: handed to rtl_433."""
import contextlib
import json
import os
import shutil
import subprocess
import tempfile

import numpy as np

from ..analyze import spectra
from ..dsp import channel
from .base import Decoder, Result, frequency

IGNORE = {"time", "model", "id", "rssi", "snr", "noise", "mod", "freq", "freq1", "freq2", "protocol", "mic"}


def _pcm(x):
    inter = np.empty(2 * len(x), np.float32)
    inter[0::2], inter[1::2] = x.real, x.imag
    return np.clip(inter * 32767, -32768, 32767).astype("<i2").tobytes()


def burst_offsets(rec, limit=6, apart=30000):
    """Frequencies where something switches on and off, strongest first."""
    got = spectra(rec)
    if got is None or len(got[1]) < 3:
        return []
    _, peak, nfft, _ = got
    db = 10 * np.log10(peak + 1e-20)
    top = db.max(axis=0)
    bursty = np.flatnonzero(top - np.percentile(db, 5, axis=0) > 15)
    chosen = []
    for b in bursty[np.argsort(-top[bursty])]:
        offset = (b - nfft // 2) * rec.sample_rate / nfft
        if all(abs(offset - o) >= apart for o in chosen):
            chosen.append(float(offset))
            if len(chosen) == limit:
                break
    return chosen


def _occasions(times):
    """How often something was heard; moments within 0.2 s are the same transmission."""
    known = sorted(t for t in times if t is not None)
    return max(1, sum(1 for i, t in enumerate(known) if i == 0 or t - known[i - 1] > 0.2))


class SensorDecoder(Decoder):
    key = "sensors"
    label = "Sensors and remotes"
    hint = "Weather stations, tyre monitors, remotes and hundreds more (rtl_433)"

    def __init__(self, program="rtl_433"):
        self.program = program

    def check(self, rec):
        if not shutil.which(self.program):
            return "The program rtl_433 is not installed."
        if rec.sample_rate < 200000:
            return "Needs a sample rate of 200,000 per second or more."
        if rec.center_freq is not None and rec.center_freq > 1e9:
            return "Sensors transmit below 1000 MHz; this was recorded above that."
        return None

    def _feed(self, blocks, rate, freq):
        """Run rtl_433 over samples given on its input; returns its readings."""
        # -c: ignore personal settings files, which could send readings elsewhere
        command = [self.program, "-c", os.devnull, "-r", "cs16:-", "-s", str(int(rate)), "-F", "json", "-M", "time:rel"]
        if freq:
            command += ["-f", str(int(freq))]
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=out, stderr=err)
            try:
                for x in blocks:
                    p.stdin.write(_pcm(x))
                p.stdin.write(bytes(4 * int(rate // 4)))    # quiet tail flushes the last packet
                p.stdin.close()
                p.wait(timeout=600)
            except BrokenPipeError:
                p.wait(timeout=60)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
                with contextlib.suppress(OSError):
                    p.stdin.close()
            out.seek(0)
            readings = []
            for line in out.read().decode("utf-8", "replace").splitlines():
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict) and "model" in item:
                    readings.append(item)
            if p.returncode != 0 and not readings:
                err.seek(0)
                tail = err.read().decode("utf-8", "replace").strip().splitlines()[-3:]
                raise RuntimeError("rtl_433 failed: " + " / ".join(tail))
        return readings

    def run(self, ctx):
        rec = ctx.rec
        found = [(r, rec.center_freq) for r in self._feed(rec.chunks(), rec.sample_rate, rec.center_freq)]
        ctx.progress(0.5)
        # a second, narrow look at each on-and-off frequency, away from louder neighbours
        offsets = burst_offsets(rec)
        for i, offset in enumerate(offsets):
            rate, blocks = channel(rec, offset, 50000, 250000)
            centre = frequency(rec, offset)
            found += [(r, centre) for r in self._feed(blocks, rate, centre)]
            ctx.progress(0.5 + 0.5 * (i + 1) / len(offsets))
        devices = {}
        for r, centre in found:
            who = (str(r["model"]), str(r.get("id", r.get("address", ""))), str(r.get("channel", "")))
            values = {k: v for k, v in r.items() if k not in IGNORE}
            try:
                at = float(str(r.get("time", "")).lstrip("@").rstrip("s"))
            except ValueError:
                at = None
            d = devices.setdefault(who, {"readings": {}, "first": at})
            key = json.dumps(values, sort_keys=True, default=str)
            seen = d["readings"].setdefault(key, {"values": values, "at": at, "times": set()})
            seen["times"].add(at)
        out = []
        for (model, ident, _), d in devices.items():
            readings = sorted(d["readings"].values(), key=lambda v: v["at"] or 0)
            columns = []
            for item in readings:
                columns += [k for k in item["values"] if k not in columns]
            rows = [[("" if item["at"] is None else round(item["at"], 2))]
                    + [item["values"].get(c, "") for c in columns] + [_occasions(item["times"])] for item in readings]
            latest = readings[-1]["values"]
            text = ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in latest.items())
            out.append(Result(self.key, f"{model}" + (f" (id {ident})" if ident else ""), "decoded",
                              None, d["first"], text,
                              {"columns": ["seconds"] + columns + ["times heard"], "rows": rows}))
        return out
