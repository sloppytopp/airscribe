"""python3 -m airscribe            open the app
python3 -m airscribe decode FILE   decode from the command line"""
import argparse
import os
import sys
import time

from . import engine
from .analyze import analyze
from .decoders import REGISTRY
from .iqsource import open_recording, RecordingError
from .server import serve


def main(argv=None):
    parser = argparse.ArgumentParser(prog="airscribe", description="Decode RTL-SDR recordings.")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    sub = parser.add_subparsers(dest="command")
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
    if args.command != "decode":
        serve(args.port, not args.no_browser)
        return 0
    keys = [x.key for x in REGISTRY]
    enabled = args.only.split(",") if args.only else keys
    unknown = sorted(set(enabled) - set(keys))
    if unknown:
        parser.error(f"unknown decoder: {', '.join(unknown)}")
    try:
        rec = open_recording(args.file, {"sample_rate": args.rate, "center_freq": args.freq, "fmt": args.format})
    except RecordingError as e:
        print(e, file=sys.stderr)
        return 1
    out = args.out or f"airscribe_{os.path.basename(rec.name)}_{time.strftime('%Y%m%d_%H%M%S')}"
    session = engine.run(rec, analyze(rec), out, enabled, {})
    if rec.sources["sample_rate"] == "guess":
        print(f"Sample rate unknown: assumed {rec.sample_rate:.0f}. Use --rate to set it.")
    print(f"{len(session['signals'])} signal(s), {len(session['results'])} result(s)")
    for r in session["results"]:
        print(f"  [{r['status']}] {r['title']}: {r['text']}")
    for t in session["tried"]:
        if t["state"] in ("skipped", "failed"):
            print(f"  {t['label']} {t['state']}: {t['detail']}")
    print(f"Report: {os.path.join(out, 'report.html')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
