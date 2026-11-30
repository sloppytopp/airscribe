import contextlib
import io
import json
import os
import shutil
import stat
import tempfile
import time
import unittest
from unittest import mock

from airscribe import demo, synth as signals
from airscribe.__main__ import main, parse_frequency
from tests import synth


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main(argv)
        except SystemExit as e:
            code = e.code
    return code, out.getvalue() + err.getvalue()


def session(folder):
    with open(os.path.join(folder, "results.json"), encoding="utf-8") as f:
        return json.load(f)


class Folder(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name


class DemoTest(Folder):
    def test_demo_gives_reports_with_real_decodes_and_says_it_is_a_demo(self):
        began = time.monotonic()
        code, text = run(["--demo", "--out", self.d + "/demo", "--no-browser"])
        self.assertEqual(code, 0, text)
        self.assertLess(time.monotonic() - began, 40)
        with open(self.d + "/demo/index.html", encoding="utf-8") as f:
            index = f.read()
        self.assertIn("generated", index.lower())
        found = set()
        for name in ("band", "aircraft"):
            self.assertIn(f"{name}/report.html", index)
            s = session(f"{self.d}/demo/{name}")
            self.assertTrue(any("generated" in n.lower() for n in s["recording"]["notes"]), s["recording"]["notes"])
            found |= {r["decoder"] for r in s["results"]}
            self.assertEqual([t for t in s["tried"] if t["state"] == "failed"], [])
        expected = {"audio", "aprs", "adsb"} | ({"sensors"} if shutil.which("rtl_433") else set())
        self.assertLessEqual(expected, found)
        size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(self.d) for f in fs)
        self.assertLess(size, 6_000_000, "the demo should stay small")

    def test_demo_leaves_no_sample_files_behind_and_never_uses_the_dongle(self):
        with mock.patch("airscribe.record.record", side_effect=AssertionError("dongle used")):
            demo.run(self.d + "/demo")
        self.assertEqual([f for _, _, fs in os.walk(self.d) for f in fs if f.endswith((".cu8", ".sigmf-data"))], [])


class ScanTest(Folder):
    def dongle(self, body=None):
        sample = os.path.join(self.d, "air.cu8")
        iq = signals.nexus_sensor(250000)
        iq = synth.np.concatenate((iq, synth.noise(2_000_000 - len(iq), 0.01, 7)))
        synth.write_raw(sample, iq, "cu8")
        path = os.path.join(self.d, "rtl_sdr")
        asked = os.path.join(self.d, "asked")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + (body or f'echo "$@" > "{asked}"; for last; do :; done; cp "{sample}" "$last"') + "\n")
        os.chmod(path, stat.S_IRWXU)
        patch = mock.patch.dict(os.environ, {"PATH": self.d + os.pathsep + os.environ["PATH"]})
        patch.start()
        self.addCleanup(patch.stop)
        return asked

    def test_frequencies_as_people_type_them(self):
        for text, hz in (("433.92M", 433920000), ("433.92MHz", 433920000), ("1090m", 1090000000),
                         ("162475k", 162475000), ("98500000", 98500000), (" 144.39 M ", 144390000),
                         ("433.92", 433920000)):
            self.assertEqual(parse_frequency(text), hz, text)
        for bad in ("", "abc", "12 parsecs", "-5M", "nanM", "1e99M"):
            with self.assertRaises(ValueError, msg=bad):
                parse_frequency(bad)

    def test_one_command_records_and_reports(self):
        asked = self.dongle()
        code, text = run(["scan", "433.92M", "--seconds", "1", "--rate", "250000", "--out", self.d + "/scan"])
        self.assertEqual(code, 0, text)
        self.assertIn("report.html", text)
        s = session(self.d + "/scan")
        self.assertAlmostEqual(s["recording"]["center_freq"], 433.92e6 - 250000 / 8, delta=1)
        if shutil.which("rtl_433"):
            self.assertTrue(any("Nexus" in r["title"] for r in s["results"]), text)
        with open(asked) as f:
            self.assertIn("-s 250000", f.read())

    def test_aircraft_frequency_picks_the_right_settings_itself(self):
        asked = self.dongle(f'echo "$@" > "{self.d}/asked"; echo "No supported devices found." >&2; exit 1')
        code, text = run(["scan", "1090M", "--seconds", "1", "--out", self.d + "/scan"])
        self.assertEqual(code, 1)
        self.assertIn("plugged in", text)
        with open(os.path.join(self.d, "asked")) as f:
            self.assertIn("-f 1090000000 -s 2400000", f.read())

    def test_bad_requests_are_explained(self):
        for argv, expected in ((["scan", "banana"], "frequency"), (["scan", "5M"], "24"),
                               (["scan", "433.92M", "--only", "nope"], "unknown decoder")):
            code, text = run(argv)
            self.assertNotEqual(code, 0)
            self.assertIn(expected, text)
