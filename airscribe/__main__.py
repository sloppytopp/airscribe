"""python3 -m airscribe              open the app
python3 -m airscribe --demo        see a report without a dongle
python3 -m airscribe scan 433.92M  record from the dongle and decode
python3 -m airscribe decode FILE   decode a recording"""
import argparse
import math
import os
import re
import sys
import time
import webbrowser
from pathlib import Path

from . import demo, engine, record
from .analyze import analyze
from .decoders import REGISTRY
from .iqsource import open_recording, RecordingError
from .server import serve


def parse_frequency(text):
    """"433.92M", "162475k", "98500000" or plain "433.92" (megahertz) as hertz."""
    m = re.fullmatch(r"([0-9]*\.?[0-9]+)([gmk]?)(?:hz)?", str(text).replace(" ", "").lower())
    if not m:
        raise ValueError(f"'{text}' is not a frequency. Try 433.92M")
    value = float(m[1]) * {"g": 1e9, "m": 1e6, "k": 1e3, "": 1}[m[2]]
    if not m[2] and value < 1e5:
        value *= 1e6
    if not math.isfinite(value) or not 0 < value <= 1e11:
        raise ValueError(f"'{text}' is not a usable frequency.")
    return round(value)


def summary(session, rec, out):
    if rec.sources.get("sample_rate") == "guess":
        print(f"Sample rate unknown: assumed {rec.sample_rate:.0f}. Use --rate to set it.")
    print(f"{len(session['signals'])} signal(s), {len(session['results'])} result(s)")
    for r in session["results"]:
        print(f"  [{r['status']}] {r['title']}: {r['text']}")
    for t in session["tried"]:
        if t["state"] in ("skipped", "failed"):
            print(f"  {t['label']} {t['state']}: {t['detail']}")
    print(f"Report: {os.path.join(out, 'report.html')}")


def choose(parser, only):
    keys = [x.key for x in REGISTRY]
    enabled = only.split(",") if only else keys
    unknown = sorted(set(enabled) - set(keys))
    if unknown:
        parser.error(f"unknown decoder: {', '.join(unknown)}")
    return enabled


def scan(parser, args):
    try:
        freq = parse_frequency(args.frequency)
    except ValueError as e:
        parser.error(str(e))
    enabled = choose(parser, args.only)
    aircraft = abs(freq - 1090e6) < 5e6      # wide signal: full rate, tuned dead centre
    rate = args.rate or (2_400_000 if aircraft else 1_024_000)
    out = args.out or os.path.expanduser(
        f"~/AirScribe/scans/{time.strftime('%Y%m%d_%H%M%S')}_{freq / 1e6:g}MHz")
    print(f"Recording {freq / 1e6:g} MHz for {args.seconds:g} seconds...", flush=True)
    try:
        path = record.record(freq, rate, args.seconds, args.gain, os.path.join(out, "recording"), not aircraft)
        rec = open_recording(path)
    except (record.RecordError, RecordingError) as e:
        print(e, file=sys.stderr)
        return 1
    print("Decoding...", flush=True)
    summary(engine.run(rec, analyze(rec), out, enabled, {}), rec, out)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="airscribe", description="Decode RTL-SDR recordings.")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--demo", action="store_true", help="make a report from generated signals; no dongle needed")
    parser.add_argument("--out", help="folder for the demo")
    sub = parser.add_subparsers(dest="command")
    s = sub.add_parser("scan", help="record a frequency from the dongle and decode it")
    s.add_argument("frequency", help="for example 433.92M")
    s.add_argument("--seconds", type=float, default=30)
    s.add_argument("--rate", type=int, help="samples per second (chosen for you)")
    s.add_argument("--gain", default="auto")
    s.add_argument("--only", help="comma-separated decoders: " + ", ".join(x.key for x in REGISTRY))
    s.add_argument("--out", help="folder for the results")
    d = sub.add_parser("decode", help="decode one recording and write a report")
    d.add_argument("file")
    d.add_argument("--rate", type=float, help="samples per second")
    d.add_argument("--freq", type=float, help="centre frequency in Hz")
    d.add_argument("--format", choices=["cu8", "cs8", "cs16", "cf32"])
    d.add_argument("--only", help="comma-separated decoders: " + ", ".join(x.key for x in REGISTRY))
    d.add_argument("--out", help="folder for the results")
    args = parser.parse_args(argv)
    if hasattr(os, "nice"):
        os.nice(5)       # leave the desktop responsive while decoding
    if args.demo:
        out = args.out or os.path.expanduser("~/AirScribe/demo")
        page = demo.run(out)
        print(f"Demo report (generated signals): {page}")
        if not args.no_browser:
            webbrowser.open(Path(page).resolve().as_uri())
        return 0
    if args.command == "scan":
        return scan(parser, args)
    if args.command != "decode":
        serve(args.port, not args.no_browser)
        return 0
    enabled = choose(parser, args.only)
    try:
        rec = open_recording(args.file, {"sample_rate": args.rate, "center_freq": args.freq, "fmt": args.format})
    except RecordingError as e:
        print(e, file=sys.stderr)
        return 1
    out = args.out or f"airscribe_{os.path.basename(rec.name)}_{time.strftime('%Y%m%d_%H%M%S')}"
    summary(engine.run(rec, analyze(rec), out, enabled, {}), rec, out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
