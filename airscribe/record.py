"""Record from the dongle with rtl_sdr and save it as SigMF."""
import json
import math
import os
import shutil
import subprocess
import tempfile
import time

PRESETS = [
    {"name": "FM broadcast (98.0 MHz)", "freq": 98.0e6, "rate": 1_024_000, "seconds": 15, "offset": True},
    {"name": "Sensors and remotes, 433.92 MHz", "freq": 433.92e6, "rate": 1_024_000, "seconds": 60, "offset": True},
    {"name": "Sensors and remotes, 915 MHz", "freq": 915.0e6, "rate": 1_024_000, "seconds": 60, "offset": True},
    {"name": "Aircraft, 1090 MHz", "freq": 1090.0e6, "rate": 2_400_000, "seconds": 20, "offset": False},
    {"name": "APRS Americas, 144.39 MHz", "freq": 144.39e6, "rate": 1_024_000, "seconds": 120, "offset": True},
    {"name": "APRS Europe, 144.80 MHz", "freq": 144.80e6, "rate": 1_024_000, "seconds": 120, "offset": True},
    {"name": "Space station, 145.80 MHz", "freq": 145.80e6, "rate": 1_024_000, "seconds": 300, "offset": True},
    {"name": "Weather radio, 162.4 to 162.55 MHz", "freq": 162.475e6, "rate": 1_024_000, "seconds": 60, "offset": True},
    {"name": "Air band voice, 121.5 MHz", "freq": 121.5e6, "rate": 1_024_000, "seconds": 60, "offset": True},
]


class RecordError(Exception):
    """A recording problem, in plain words."""


def translate(text):
    low = text.lower()
    if "usb_claim_interface" in low or "resource busy" in low:
        return ("The dongle is being used by another program (for example GQRX or rtl_433). "
                "Close it and try again.")
    if "no supported devices" in low:
        return "No RTL-SDR dongle was found. Check that it is plugged in."
    if "usb_open error -3" in low or "permission" in low or "access denied" in low:
        return "The system denied permission to use the dongle. The rtl-sdr udev rules may be missing."
    if "pll not locked" in low:
        return "The dongle could not tune to that frequency."
    last = " / ".join(text.strip().splitlines()[-3:])
    return f"Recording failed. rtl_sdr said: {last or 'nothing'}"


def record(freq, rate, seconds, gain, folder, offset_tune=True, program="rtl_sdr", progress=None):
    try:
        freq, rate, seconds = float(freq), int(float(rate)), float(seconds)
        gain = None if str(gain).strip().lower() in ("", "auto") else float(gain)
    except (TypeError, ValueError, OverflowError) as e:
        raise RecordError("Frequency, sample rate, length and gain must be numbers.") from e
    if not (math.isfinite(freq) and 24e6 <= freq <= 1766e6):
        raise RecordError("The frequency must be between 24 and 1766 MHz.")
    if not (225001 <= rate <= 300000 or 900001 <= rate <= 3200000):
        raise RecordError("The dongle supports 225,001 to 300,000 or 900,001 to 3,200,000 samples per second.")
    if not 0.5 <= seconds <= 600:
        raise RecordError("The length must be between 1 and 600 seconds.")
    if gain is not None and not 0 <= gain <= 50:
        raise RecordError("Gain must be 'auto' or between 0 and 50.")
    if not shutil.which(program):
        raise RecordError("The program rtl_sdr is not installed.")
    os.makedirs(folder, exist_ok=True)
    count = int(rate * seconds)
    if shutil.disk_usage(folder).free < 2 * count + 200_000_000:
        raise RecordError("Not enough free disk space for a recording that long.")
    tuned = int(round(freq - rate / 8 if offset_tune else freq))
    stem = os.path.join(folder, f"airscribe_{time.strftime('%Y%m%d_%H%M%S')}_{int(freq)}Hz")
    data = stem + ".sigmf-data"
    command = [program, "-f", str(tuned), "-s", str(rate), "-n", str(count)]
    if gain is not None:
        command += ["-g", f"{gain:g}"]
    command.append(data)
    ok = False
    try:
        with tempfile.TemporaryFile() as err:
            p = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=err)
            start = time.monotonic()
            try:
                while p.poll() is None:
                    if time.monotonic() - start > seconds + 30:
                        raise RecordError("The dongle stopped responding. Unplug it, plug it in again and retry.")
                    if progress:
                        progress(min(0.99, (time.monotonic() - start) / seconds))
                    time.sleep(0.2)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
            err.seek(0)
            said = err.read().decode("utf-8", "replace")
        size = os.path.getsize(data) if os.path.exists(data) else 0
        if size < count:       # less than half of what was asked for
            raise RecordError(translate(said))
        ok = True
    finally:
        if not ok and os.path.exists(data):
            os.remove(data)
    meta = {"global": {"core:datatype": "cu8", "core:sample_rate": rate, "core:version": "1.0.0",
                       "core:hw": "RTL-SDR", "core:recorder": "AirScribe"},
            "captures": [{"core:sample_start": 0, "core:frequency": tuned,
                          "core:datetime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}],
            "annotations": []}
    with open(stem + ".sigmf-meta", "w") as f:
        json.dump(meta, f, indent=1)
    return stem + ".sigmf-meta"
